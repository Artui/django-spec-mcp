from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIHandler
from django.test import AsyncClient, override_settings
from django_service_specs import (
    AdditionalInputRequired,
    Affordance,
    DataclassValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.protocol.types.prompt_argument import PromptArgument
from django_spec_mcp.subscriptions.in_memory_subscription_broker import InMemorySubscriptionBroker
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.tasks.transition_task import transition_task
from django_spec_mcp.tasks.types.task_record import TaskRecord
from django_spec_mcp.types.task_status import TaskStatus
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import MODERN

pytestmark = pytest.mark.django_db(transaction=True)

_LEGACY = "2025-11-25"
_PAST_THE_DEADLINE = {
    "code": -32000,
    "message": "The request exceeded this server's dispatch deadline and was abandoned.",
}
_NAMED_IN_HEADER = {
    "tools/call": "name",
    "resources/read": "uri",
    "tasks/update": "taskId",
    "prompts/get": "name",
}
_LISTENING = {"notifications": {"resourceSubscriptions": ["row://7"]}}


class _Hook:
    """A hook answering ``answer``: at once, or, while ``holds``, once it is released."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked = 0
        self.returned = 0
        self.holds = False
        self.release = threading.Event()

    def __call__(self, *_: Any) -> Any:
        self.asked += 1
        if self.holds:
            # The cap is what ends the wait, and so fails the test, where no deadline does.
            self.release.wait(2)
        self.returned += 1
        return self.answer


@pytest.fixture
def hook() -> Iterator[Callable[..., _Hook]]:
    """Builds hooks, every one of them released when the test is over."""
    hooks: list[_Hook] = []

    def build(answer: Any, *, holds: bool = True) -> _Hook:
        hooks.append(_Hook(answer))
        hooks[-1].holds = holds
        return hooks[-1]

    yield build
    for each in hooks:
        each.release.set()


class _Check(PermissionCheck):
    """Admits every call, after running ``first``."""

    def __init__(self, first: Callable[[], Any]) -> None:
        self.first = first

    def has_permission(self, principal: Any, spec: Any) -> bool:
        self.first()
        return True


@dataclass
class _Confirmation:
    confirmed: bool = False


def _ask(*, confirmed: bool = False) -> dict[str, bool]:
    if not confirmed:
        raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
    return {"confirmed": confirmed}


@dataclass
class _World:
    """A server of one tool, two resources and a prompt, each asking ``first`` as its check."""

    base: Any = None
    gate: Any = None
    first: Callable[[], Any] = lambda: None
    condition: Callable[[], Any] = lambda: None
    config: dict[str, Any] = field(default_factory=dict)
    charged: int = 0

    def __post_init__(self) -> None:
        self.store = InMemoryTaskStore()
        self.executor = RecordingExecutor(self.store)
        self.broker = InMemorySubscriptionBroker()
        config = {"dispatch_timeout": 0.2, "filter_listings_by_permissions": True, **self.config}
        self.server = server = MCPServer(
            name="t",
            auth_backend=AllowAnyBackend(),
            task_store=self.store,
            task_executor=self.executor,
            subscription_broker=self.broker,
            config=build_mcp_config(sessions_enabled=False, **config),
            call_context_base=self.base,
            tool_gate=self.gate,
        )
        self.register_tool()
        checks = [_Check(self.first)]
        row = SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda *, pk: {"pk": pk},
            reads=Parameters([Parameter("pk", "integer", required=True)]),
            permissions=checks,
        )
        every = SelectorSpec(kind=SelectorKind.RETRIEVE, selector=lambda: {}, permissions=checks)
        server.register_resource(every, name="all", uri_template="rows://all")
        server.register_resource(row, name="one", uri_template="row://{pk}")
        server.register_prompt(
            name="p",
            render=lambda x="": "hi",
            arguments=[PromptArgument(name="x")],
            permissions=checks,
            completions={"x": lambda: []},
        )

    def register_tool(self, **knobs: Any) -> None:
        spec = ServiceSpec(
            service=_ask,
            validator=DataclassValidator(_Confirmation),
            permissions=[_Check(self.first)],
            affordances=[Affordance(code="c", reason="C.", when=lambda: self.condition() or True)],
        )
        knobs = {"task_policy": TaskPolicy.REQUIRED, **knobs}
        self.server.register_tool(spec, name="tool", rate_limits=[self], **knobs)

    def remove_tool(self) -> None:
        del self.server.tools._bindings["tool"]

    def consume(self, request: Any, token: Any) -> int | None:
        self.charged += 1
        return None

    def request(
        self, method: str, params: dict[str, Any], *, era: str = MODERN
    ) -> tuple[dict[str, str], str]:
        """The headers and the JSON body of a call to ``method``."""
        headers = {"Mcp-Protocol-Version": era}
        if era == MODERN:
            capabilities = {"extensions": {TASKS_EXTENSION_ID: {}}, "elicitation": {}}
            meta = {
                "io.modelcontextprotocol/protocolVersion": era,
                "io.modelcontextprotocol/clientCapabilities": capabilities,
            }
            params = {**params, "_meta": meta}
            headers["Mcp-Method"] = method
            if method in _NAMED_IN_HEADER:
                headers["Mcp-Name"] = params[_NAMED_IN_HEADER[method]]
        return headers, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    async def asks(self, method: str, params: dict[str, Any], *, era: str = MODERN) -> _Answer:
        """What ``method`` is answered: a JSON body, or a stream's first frame."""
        headers, body = self.request(method, params, era=era)
        with override_settings(ROOT_URLCONF=urlconf_for(self.server, is_async=True)):
            response = await AsyncClient().post(
                "/mcp/",
                data=body,
                content_type="application/json",
                headers=headers,
            )
        if not response.streaming:
            return _Answer(response.status_code, response.json())
        stream = response.streaming_content
        frame = json.loads((await anext(stream))[len(b"data: ") :])
        return _Answer(response.status_code, frame, stream)

    async def asks_a_question(self) -> TaskRecord:
        """A task of the tool, waiting for its answer."""
        created = await self.asks("tools/call", {"name": "tool", "arguments": {}})
        task_id = created.body["result"]["taskId"]
        await sync_to_async(self.server.run_task)(task_id)
        return self.stored(task_id)

    def stored(self, task_id: str) -> TaskRecord:
        record = self.store.get(task_id)
        assert record is not None
        return record

    async def answers(self, record: TaskRecord, *, key: str | None = None) -> _Answer:
        asked = next(iter(record.task.input_requests or ()))
        answer = {"action": "accept", "content": {"confirmed": True}}
        params = {"taskId": record.task_id, "inputResponses": {key or asked: answer}}
        return await self.asks("tasks/update", params)


@dataclass(frozen=True)
class _Answer:
    status: int
    body: dict[str, Any]
    stream: Any = None


async def _thread_free() -> None:
    """Waits out a hook an earlier request abandoned: one thread serves them all here."""
    await sync_to_async(lambda: None)()


_LISTINGS = {
    "tools/list": "tools",
    "resources/list": "resources",
    "resources/templates/list": "resourceTemplates",
    "prompts/list": "prompts",
}
_ASKED = pytest.mark.parametrize(
    ("method", "late"),
    [
        ("tools/list", "base"),
        ("tools/list", "gate"),
        ("resources/list", "base"),
        ("resources/templates/list", "base"),
        ("subscriptions/listen", "base"),
    ],
)


def _params(method: str) -> dict[str, Any]:
    return _LISTENING if method == "subscriptions/listen" else {}


# ----- a hook past the deadline fails the whole request -----


@_ASKED
async def test_a_hook_past_the_deadline_is_answered_as_a_read_past_it_is(
    method: str, late: str, hook: Any
) -> None:
    held = hook({} if late == "base" else True)
    world = _World(**{late: held})
    answer = await world.asks(method, _params(method))
    assert answer.body.get("error") == _PAST_THE_DEADLINE
    assert (held.asked <= 1, held.returned, answer.stream) == (True, 0, None)
    assert world.broker.active_subscriptions == 0

    held.release.set()
    await _thread_free()
    assert world.broker.active_subscriptions == 0
    assert answer == await _World(hook({})).asks("resources/read", {"uri": "row://7"})


@pytest.mark.parametrize("late", ["base", "gate"])
async def test_a_legacy_listing_past_the_deadline_is_answered_the_same(
    late: str, hook: Any
) -> None:
    held = hook({} if late == "base" else True)
    answer = await _World(**{late: held}).asks("tools/list", {}, era=_LEGACY)
    assert answer.body.get("error") == _PAST_THE_DEADLINE
    assert held.returned == 0


@pytest.mark.parametrize("late", ["base", "gate"])
async def test_an_answer_whose_hook_is_late_writes_nothing_and_can_be_sent_again(
    late: str, hook: Any
) -> None:
    held = hook({} if late == "base" else True, holds=False)
    world = _World(**{late: held})
    waiting = await world.asks_a_question()
    before = (waiting, world.charged, list(world.executor.enqueued))
    held.holds, asked = True, held.asked

    answer = await world.answers(waiting)
    assert answer.body.get("error") == _PAST_THE_DEADLINE
    assert (answer.status, held.asked - asked <= 1) == (200, True)
    held.release.set()
    await _thread_free()
    assert (world.stored(waiting.task_id), world.charged, world.executor.enqueued) == before
    assert waiting.task.status.value == "input_required"

    asked = held.asked
    assert "result" in (await world.answers(waiting)).body
    assert held.asked == asked + 1
    await sync_to_async(world.server.run_task)(waiting.task_id)
    done = world.stored(waiting.task_id).task
    assert (done.status.value, done.result["structuredContent"]) == (
        "completed",
        {"confirmed": True},
    )


async def test_an_answers_hooks_share_one_deadline() -> None:
    takes = [0.0]

    def hook(answer: Any) -> Any:
        return lambda *_: time.sleep(takes[0]) or answer

    world = _World(hook({}), hook(True), config={"dispatch_timeout": 1.0})
    waiting = await world.asks_a_question()
    takes[0] = 0.6
    assert (await world.answers(waiting)).body.get("error") == _PAST_THE_DEADLINE


def _lands_after_the_read(
    world: _World, monkeypatch: pytest.MonkeyPatch, change: Callable[[TaskRecord], None]
) -> None:
    """Runs ``change`` once, right after the first read of a task, before any hook is asked."""
    real, fired = world.store.get, []

    def get(task_id: str) -> TaskRecord | None:
        record = real(task_id)
        if record is not None and not fired:
            fired.append(task_id)
            change(record)
        return record

    monkeypatch.setattr(world.store, "get", get)


@pytest.mark.parametrize("resumes", [False, True])
async def test_a_cancel_between_the_hops_of_an_answer_is_not_overwritten(
    resumes: bool, hook: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = hook({}, holds=False)
    world = _World(base)
    waiting = await world.asks_a_question()
    (asked,) = waiting.task.input_requests or ()
    if not resumes:
        world.store.save(waiting.with_task(input_requests={asked: {"k": 1}, "other": {"k": 1}}))
    enqueued, hooked = list(world.executor.enqueued), base.asked

    def cancel(record: TaskRecord) -> None:
        transition_task(world.store, record.task_id, status=TaskStatus.CANCELLED)

    waiting = world.stored(waiting.task_id)
    _lands_after_the_read(world, monkeypatch, cancel)
    answer = await world.answers(waiting, key=asked)
    assert world.stored(waiting.task_id).task.status is TaskStatus.CANCELLED
    assert (list(world.executor.enqueued), base.asked) == (enqueued, hooked + resumes)
    assert answer.body.get("error", {}).get("code") == -32602


async def test_a_second_answer_between_the_hops_of_an_answer_is_not_overwritten(
    hook: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _World(hook({}, holds=False))
    waiting = await world.asks_a_question()
    (asked,) = waiting.task.input_requests or ()
    both = {asked: {"k": 1}, "other": {"k": 1}}
    world.store.save(waiting.with_task(input_requests=both))

    def second(record: TaskRecord) -> None:
        left = {asked: both[asked]}
        answered = replace(record, input_responses={"other": {}})
        world.store.save(answered.with_task(input_requests=left))

    waiting = world.stored(waiting.task_id)
    _lands_after_the_read(world, monkeypatch, second)
    await world.answers(waiting, key=asked)
    assert set(world.stored(waiting.task_id).input_responses) == {asked, "other"}


_COMPLETING = {"ref": {"type": "ref/prompt", "name": "p"}, "argument": {"name": "x", "value": ""}}
_CALLING = {"name": "tool", "arguments": {"confirmed": True}}
_EXPIRING = [
    ("tools/list", {}, {"base": True}),
    ("tools/list", {}, {"gate": True}),
    ("resources/list", {}, {"base": True}),
    ("resources/templates/list", {}, {"base": True}),
    ("subscriptions/listen", _LISTENING, {"base": True}),
    ("tasks/update", {}, {"base": True}),
    ("tasks/update", {}, {"gate": True}),
    ("resources/read", {"uri": "row://7"}, {"first": True}),
    ("prompts/get", {"name": "p"}, {"first": True}),
    ("completion/complete", _COMPLETING, {"first": True}),
    ("tools/call", _CALLING, {"first": True}),
    ("tools/call", _CALLING, {"base": True}),
    ("tools/call", _CALLING, {"base": True, "gate": False}),
    ("tools/call", {"name": "nobody"}, {"base": True, "gate": False}),
    ("tools/call", _CALLING, {"gate": True}),
]


@pytest.mark.parametrize(("method", "params", "late"), _EXPIRING)
async def test_an_expired_deadline_logs_one_record_naming_the_method(
    method: str,
    params: dict[str, Any],
    late: dict[str, bool],
    hook: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    answers = {"base": {}, "gate": True, "first": None}
    hooks = {name: hook(answers[name], holds=False) for name in late}
    world = _World(
        **{k: v for k, v in hooks.items() if k != "first"},
        first=hooks.get("first") or (lambda: None),
    )
    if method == "tools/call":
        world.remove_tool()
        world.register_tool(task_policy=TaskPolicy.FORBIDDEN)
    waiting = await world.asks_a_question() if method == "tasks/update" else None
    for name, holds in late.items():
        hooks[name].holds = holds
    caplog.set_level(logging.WARNING, logger="django_spec_mcp")
    if waiting is not None:
        answer = await world.answers(waiting)
    else:
        answer = await world.asks(method, params)
    for each in hooks.values():
        each.release.set()
    await _thread_free()

    gated = method == "tools/call" and late == {"gate": True}
    logged = [r for r in caplog.records if r.name.startswith("django_spec_mcp")]
    levels = [(r.levelname, method in r.getMessage()) for r in logged]
    assert levels == [("ERROR", False) if gated else ("WARNING", True)]
    assert ("dispatch deadline" in json.dumps(answer.body)) is not gated
    assert not {"row://7", "nobody"} & set(logged[0].getMessage().split())


@pytest.mark.parametrize("common", [False, True])
async def test_a_late_hooks_answer_is_sent_at_once_unless_middleware_needs_the_thread(
    common: bool, hook: Any
) -> None:
    held = hook({})
    world = _World(held, config={"dispatch_timeout": 0.1})
    headers, body = world.request("tools/list", {})
    wire = [(k.lower().encode(), v.encode()) for k, v in {**headers, "Host": "testserver"}.items()]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp/",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), *wire],
        "server": ("testserver", 80),
    }
    delivered, sent, returned_at_send = asyncio.Event(), asyncio.Event(), []

    async def receive() -> dict[str, Any]:
        if not delivered.is_set():
            delivered.set()
            return {"type": "http.request", "body": body.encode(), "more_body": False}
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def send(event: dict[str, Any]) -> None:
        if event["type"] == "http.response.start":
            returned_at_send.append(held.returned)
            sent.set()

    middleware = ["django.middleware.common.CommonMiddleware"] if common else []
    with override_settings(
        ROOT_URLCONF=urlconf_for(world.server, is_async=True), MIDDLEWARE=middleware
    ):
        app = asyncio.ensure_future(ASGIHandler()(scope, receive, send))
        try:
            await asyncio.wait_for(sent.wait(), 1.0)
            sent_while_held = True
        except asyncio.TimeoutError:  # noqa: UP041
            sent_while_held = False
        held.release.set()
        try:
            await asyncio.wait_for(app, 3.0)
        finally:
            app.cancel()
    assert sent_while_held is not common
    assert returned_at_send == [1 if common else 0]


# ----- and nothing else does -----


async def test_an_open_stream_outlives_the_deadline(hook: Any) -> None:
    world = _World(hook({}, holds=False))
    opened = await world.asks("subscriptions/listen", _LISTENING)
    assert opened.body["params"]["notifications"] == {"resourceSubscriptions": ["row://7"]}
    await asyncio.sleep(0.3)
    await world.server.notify_resource_updated("row://7")
    frame = json.loads((await anext(opened.stream))[len(b"data: ") :])
    assert frame["params"]["uri"] == "row://7"
    await opened.stream.aclose()


@pytest.mark.parametrize(
    ("method", "hooks"),
    [
        ("tools/list", []),
        ("resources/list", []),
        ("resources/list", ["gate"]),
        ("resources/templates/list", []),
        ("resources/templates/list", ["gate"]),
        ("prompts/list", ["base", "gate"]),
    ],
)
async def test_a_slow_check_is_waited_for_where_no_hook_set_is_asked(
    method: str, hooks: list[str], hook: Any
) -> None:
    answers = {"base": {}, "gate": True}
    given = {name: hook(answers[name], holds=False) for name in hooks}
    world = _World(first=lambda: time.sleep(0.3), **given)
    answer = await world.asks(method, {})
    assert len(answer.body["result"][_LISTINGS[method]]) == 1


async def test_a_slow_condition_is_waited_for_with_no_hook_set() -> None:
    world = _World(
        condition=lambda: time.sleep(0.3), config={"filter_listings_by_permissions": False}
    )
    assert len((await world.asks("tools/list", {})).body["result"]["tools"]) == 1


@pytest.mark.parametrize("gated", [False, True])
async def test_a_slow_check_of_a_watch_is_waited_for_with_no_base_set(
    gated: bool, hook: Any
) -> None:
    gate = hook(True, holds=False) if gated else None
    opened = await _World(gate=gate, first=lambda: time.sleep(0.3)).asks(
        "subscriptions/listen", _LISTENING
    )
    assert opened.body["params"]["notifications"] == {"resourceSubscriptions": ["row://7"]}
    await opened.stream.aclose()


@pytest.mark.parametrize("hooked", [False, True])
async def test_a_slow_check_of_an_answer_is_waited_for(hooked: bool, hook: Any) -> None:
    given = {"base": hook({}, holds=False), "gate": hook(True, holds=False)} if hooked else {}
    takes = [0.0]
    world = _World(first=lambda: time.sleep(takes[0]), **given)
    waiting = await world.asks_a_question()
    takes[0] = 0.3
    assert "result" in (await world.answers(waiting)).body
    assert world.stored(waiting.task_id).task.status.value == "working"


@pytest.mark.parametrize(
    ("why", "code"),
    [("another key", None), ("removed", None), ("scoped", -32006), ("answered", -32602)],
)
async def test_an_answer_that_asks_no_hook_waits_for_none(
    why: str, code: int | None, hook: Any
) -> None:
    base = hook({}, holds=False)
    world = _World(base)
    waiting = await world.asks_a_question()
    if why == "answered":
        await world.answers(waiting)
    if why in ("removed", "scoped"):
        world.remove_tool()
    if why == "scoped":
        world.register_tool(scopes="never:granted")
    base.holds, asked = True, base.asked
    answer = await world.answers(waiting, key="other" if why == "another key" else None)
    assert answer.body.get("error", {}).get("code") == code
    assert base.asked == asked


@pytest.mark.parametrize("raised", [TimeoutError, asyncio.TimeoutError])
@pytest.mark.parametrize("method", ["tools/list", "subscriptions/listen"])
async def test_a_timeout_the_project_raises_is_its_own_failure(
    method: str, raised: type[Exception], hook: Any
) -> None:
    def gives_up() -> None:
        raise raised("a query gave up")

    raising = {"condition": gives_up} if method == "tools/list" else {"first": gives_up}
    world = _World(hook({}, holds=False), **raising)
    assert (await world.asks(method, _params(method))).body["error"]["code"] == -32603
