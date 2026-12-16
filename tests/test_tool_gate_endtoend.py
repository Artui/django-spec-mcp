from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import AsyncClient, Client, override_settings
from django_service_specs import (
    AdditionalInputRequired,
    Affordance,
    DataclassPresenter,
    DataclassValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers import handle_tools_call_async as async_call
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.testapp.kernel_shapes import InvoiceOutput
from tests.testapp.models import Invoice
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import MODERN

pytestmark = pytest.mark.django_db(transaction=True)

_VIEWS = pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
_NAMED_IN_HEADER = {"tools/call": "name", "tasks/get": "taskId", "tasks/update": "taskId"}


class _Gate:
    """A ``tool_gate`` refusing the names in ``hides`` and keeping every ask."""

    def __init__(self, *hides: str) -> None:
        self.hides = set(hides)
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, binding: Any, call_context: Any) -> bool:
        self.asked.append((binding.name, dict(call_context)))
        return binding.name not in self.hides

    def names(self) -> list[str]:
        return [name for name, _ in self.asked]


class _Denies(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


class _Faults(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        raise ImproperlyConfigured("a check that cannot be asked")


@dataclass
class _Confirmation:
    confirmed: bool = False


@dataclass
class _World:
    """One server, and what a call of its tool ``hidden`` did."""

    server: MCPServer = field(init=False)
    ran: list[str] = field(default_factory=list)
    charged: list[str] = field(default_factory=list)
    takes: float = 0.0

    def consume(self, request: Any, token: Any) -> int | None:
        self.charged.append("hidden")
        return None

    def run(self) -> dict[str, str]:
        self.ran.append("hidden")
        time.sleep(self.takes)
        return {"ran": "hidden"}

    def ask(self, *, confirmed: bool = False) -> dict[str, bool]:
        self.ran.append("hidden")
        if not confirmed:
            raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
        return {"confirmed": confirmed}

    @property
    def enqueued(self) -> list[str]:
        return self.server.task_executor.enqueued


_UNMET = Affordance(code="closed", reason="Closed.", when=lambda: False)


def _hidden(world: _World, flavour: str) -> tuple[ServiceSpec, dict[str, Any]]:
    """The tool the gate hides, each flavour answering a call in its own way."""
    knobs: dict[str, Any] = {"rate_limits": [world]}
    if flavour == "asks":
        spec = ServiceSpec(
            service=world.ask,
            validator=DataclassValidator(_Confirmation),
            permissions=[Unrestricted()],
        )
        return spec, {**knobs, "task_policy": TaskPolicy.OPTIONAL}
    checks = {"denies": _Denies(), "faults": _Faults()}
    spec = ServiceSpec(
        service=world.run,
        permissions=[checks.get(flavour, Unrestricted())],
        affordances=[_UNMET] if flavour == "unavailable" else [],
    )
    extra = {
        "always_listed": {"always_listed": True},
        "scoped": {"scopes": "never:granted"},
        "task": {"task_policy": TaskPolicy.REQUIRED},
        "brisk": {"dispatch_timeout": 0.2},
        "brisk_task": {"dispatch_timeout": 0.2, "task_policy": TaskPolicy.REQUIRED},
        "patient": {"dispatch_timeout": 30.0},
        "unbounded": {"dispatch_timeout": None},
    }
    return spec, {**knobs, **extra.get(flavour, {})}


_FLAVOURS = [
    "open",
    "always_listed",
    "denies",
    "faults",
    "scoped",
    "task",
    "asks",
    "unavailable",
]


def _world(
    gate: Any,
    flavour: str | None = "open",
    *,
    base: Any = None,
    **config: Any,
) -> _World:
    """A server with the tools ``shown`` and ``linking``, and ``hidden`` unless ``flavour=None``."""
    world = _World()
    store = InMemoryTaskStore()
    world.server = server = MCPServer(
        name="t",
        auth_backend=AllowAnyBackend(),
        task_store=store,
        task_executor=RecordingExecutor(store),
        config=build_mcp_config(**config),
        call_context_base=base,
        tool_gate=gate,
    )
    if flavour is not None:
        spec, knobs = _hidden(world, flavour)
        server.register_tool(spec, name="hidden", **knobs)
    server.register_tool(
        ServiceSpec(service=lambda: {"ran": "shown"}, permissions=[Unrestricted()]), name="shown"
    )
    target = ServiceSpec(
        service=lambda **_: None,
        permissions=[Unrestricted()],
        reads=Parameters((Parameter("number", "string", required=True),)),
        affordances=[Affordance(code="closed", reason="Closed.", when=lambda: True)],
    )
    server.register_tool(target, name="target")
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: Invoice.objects.order_by("number"),
            presenter=DataclassPresenter(InvoiceOutput),
            permissions=[Unrestricted()],
            affordances={"cancel": target},
        ),
        name="linking",
        paginate=True,
    )
    return world


async def _drained(response: Any) -> Any:
    response = await response
    streamed = b""
    if response.streaming:
        async for chunk in response.streaming_content:
            streamed += chunk
    return response, streamed


@dataclass(frozen=True)
class _Answer:
    """Everything a client can read off one HTTP answer."""

    status: int
    headers: dict[str, str]
    streaming: bool
    body: bytes

    @property
    def message(self) -> dict[str, Any]:
        frames = [line for line in self.body.decode().splitlines() if line.startswith("data: ")]
        return json.loads(frames[-1][len("data: ") :] if self.streaming else self.body)


def _request(method: str, params: dict[str, Any], **meta: Any) -> dict[str, Any]:
    """What a client is handed to post ``method``."""
    body = {
        **params,
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientCapabilities": {
                "extensions": {TASKS_EXTENSION_ID: {}},
                "elicitation": {},
            },
            **meta,
        },
    }
    headers = {"Mcp-Protocol-Version": MODERN, "Mcp-Method": method}
    if method in _NAMED_IN_HEADER:
        headers["Mcp-Name"] = params[_NAMED_IN_HEADER[method]]
    return {
        "data": json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": body}),
        "content_type": "application/json",
        "headers": headers,
    }


def _post(
    world: _World, is_async: bool, method: str, params: dict[str, Any], **meta: Any
) -> _Answer:
    client: Any = AsyncClient() if is_async else Client()
    with override_settings(ROOT_URLCONF=urlconf_for(world.server, is_async=is_async)):
        response = client.post("/mcp/", **_request(method, params, **meta))
        streamed = b""
        if is_async:
            response, streamed = async_to_sync(_drained)(response)
    content = streamed if response.streaming else response.content
    return _Answer(response.status_code, dict(response.headers), response.streaming, content)


# ----- the routes a tool is named on: each answers everything its caller can see -----


def _call(world: _World, is_async: bool, name: str = "hidden") -> Any:
    return _post(world, is_async, "tools/call", {"name": name, "arguments": {}})


def _malformed_call(world: _World, is_async: bool, name: str = "hidden") -> Any:
    return _post(world, is_async, "tools/call", {"name": name, "arguments": 3})


def _streamed_call(world: _World, is_async: bool, name: str = "hidden") -> Any:
    params = {"name": name, "arguments": {}}
    return _post(world, is_async, "tools/call", params, progressToken="p")


def _retried_call(world: _World, is_async: bool, name: str = "hidden") -> Any:
    answers = {"elicitation": {"action": "accept", "content": {"confirmed": True}}}
    params = {"name": name, "arguments": {}, "inputResponses": answers, "requestState": "x"}
    return _post(world, is_async, "tools/call", params)


def _in_process_call(world: _World, is_async: bool, name: str = "hidden") -> Any:
    if is_async:
        return async_to_sync(world.server.acall_tool)(name, {}, user=None)
    try:
        return world.server.call_tool(name, {}, user=None).to_dict()
    except KeyError as exc:
        return exc.args, exc.__cause__, exc.__context__


def _listed(world: _World, is_async: bool) -> Any:
    return _post(world, is_async, "tools/list", {})


def _listed_in_process(world: _World, is_async: bool, **knobs: Any) -> Any:
    server = world.server
    if is_async:
        return async_to_sync(server.alist_tools)(user=None, **knobs)
    return server.list_tools(user=None, **knobs)


def _all_listed_in_process(world: _World, is_async: bool) -> Any:
    return _listed_in_process(world, is_async, include_unavailable=True)


def _unavailable(world: _World, is_async: bool) -> Any:
    server = world.server
    if is_async:
        return async_to_sync(server.aunavailable_tools)(user=None)
    return server.unavailable_tools(user=None)


_CALLS = [_call, _malformed_call, _streamed_call, _retried_call, _in_process_call]
_LISTINGS = [_listed, _listed_in_process, _all_listed_in_process, _unavailable]


def _named(routes: list[Callable[..., Any]]) -> Any:
    return pytest.mark.parametrize("route", routes, ids=[route.__name__[1:] for route in routes])


@pytest.fixture(autouse=True)
def _rows() -> None:
    Invoice.objects.create(number="A-1")


# ----- a hidden tool is an unknown name -----


@_named([*_CALLS, *_LISTINGS])
@_VIEWS
@pytest.mark.parametrize("flavour", _FLAVOURS)
def test_a_hidden_tool_answers_as_a_name_nothing_is_registered_under(
    flavour: str, is_async: bool, route: Any
) -> None:
    hidden = _world(_Gate("hidden"), flavour, page_size=2)
    unknown = _world(_Gate("hidden"), None, page_size=2)

    assert route(hidden, is_async) == route(unknown, is_async)
    assert (hidden.ran, hidden.charged, hidden.enqueued) == ([], [], [])


@_named([*_CALLS, *_LISTINGS])
@_VIEWS
def test_the_permission_filter_tells_no_more(is_async: bool, route: Any) -> None:
    # ``faults`` fails a listing that asks its check, so the gate has to be asked first.
    gate = _Gate("hidden")
    hidden = _world(gate, "faults", filter_listings_by_permissions=True)
    unknown = _world(gate, None, filter_listings_by_permissions=True)
    assert route(hidden, is_async) == route(unknown, is_async)


@_VIEWS
def test_the_answer_is_the_unknown_tool_refusal(is_async: bool) -> None:
    for route in (_call, _streamed_call):
        answer = route(_world(_Gate("hidden")), is_async)
        assert not answer.streaming
        assert answer.message["error"] == {"code": -32602, "message": "Unknown tool: 'hidden'"}
    with pytest.raises(KeyError, match="No tool registered under 'hidden'"):
        _world(_Gate("hidden")).server.call_tool("hidden", {}, user=None)


@_named([_call, _streamed_call, _in_process_call])
@_VIEWS
def test_a_tool_the_gate_admits_runs(is_async: bool, route: Any) -> None:
    world = _world(_Gate("shown"))
    answer = route(world, is_async)
    result = answer if isinstance(answer, dict) else answer.message["result"]
    assert result["structuredContent"] == {"ran": "hidden"}
    assert world.ran == ["hidden"]


@_VIEWS
def test_always_listed_does_not_outrank_the_gate(is_async: bool) -> None:
    world = _world(_Gate("hidden"), "always_listed", filter_listings_by_permissions=True)
    for page in (
        _listed(world, is_async).message["result"],
        _listed_in_process(world, is_async),
        _all_listed_in_process(world, is_async),
    ):
        assert [tool["name"] for tool in page["tools"]] == ["shown", "target", "linking"]


# ----- a task whose tool was hidden after it was created -----


def _created(flavour: str, is_async: bool) -> tuple[_World, _Gate, str]:
    gate = _Gate()
    world = _world(gate, flavour)
    return world, gate, _call(world, is_async).message["result"]["taskId"]


def _removed(world: _World) -> None:
    del world.server.tools._bindings["hidden"]


def _outcome(world: _World, task_id: str) -> tuple[Any, ...]:
    task = world.server.task_store.get(task_id).task
    return task.status.value, task.status_message, task.error, task.result


@_VIEWS
def test_a_tool_hidden_after_its_task_was_created_fails_the_task(is_async: bool) -> None:
    hidden, gate, task_id = _created("task", is_async)
    gate.hides.add("hidden")
    hidden.server.run_task(task_id)

    unknown, _, other_id = _created("task", is_async)
    _removed(unknown)
    unknown.server.run_task(other_id)

    assert _outcome(hidden, task_id) == _outcome(unknown, other_id)
    status, message, _, _ = _outcome(hidden, task_id)
    assert (status, message) == ("failed", "Unknown tool: 'hidden'")
    assert hidden.ran == []


@_VIEWS
def test_a_result_stored_before_its_tool_was_hidden_is_still_served(is_async: bool) -> None:
    world, gate, task_id = _created("task", is_async)
    world.server.run_task(task_id)
    gate.hides.add("hidden")
    answer = _post(world, is_async, "tasks/get", {"taskId": task_id}).message["result"]
    assert answer["result"]["structuredContent"] == {"ran": "hidden"}


def _answered(world: _World, is_async: bool, task_id: str) -> _Answer:
    (key,) = world.server.task_store.get(task_id).task.input_requests
    answer = {"action": "accept", "content": {"confirmed": True}}
    params = {"taskId": task_id, "inputResponses": {key: answer}}
    return _post(world, is_async, "tasks/update", params)


@_VIEWS
def test_an_answer_to_a_task_whose_tool_is_hidden_is_an_answer_to_an_unknown_one(
    is_async: bool,
) -> None:
    seen = []
    for hide in (lambda world, gate: gate.hides.add("hidden"), lambda world, gate: _removed(world)):
        world, gate, task_id = _created("asks", is_async)
        world.server.run_task(task_id)
        charged = len(world.charged)
        hide(world, gate)
        answer = _answered(world, is_async, task_id)
        resumed = world.server.task_store.get(task_id)
        world.server.run_task(task_id)
        seen.append(
            (
                answer,
                resumed.arguments,
                resumed.enqueued,
                len(world.enqueued),
                len(world.charged) - charged,
                world.ran,
                _outcome(world, task_id),
            )
        )
    assert seen[0] == seen[1]
    _, arguments, enqueued, _, charges, ran, outcome = seen[0]
    assert (arguments, enqueued, charges, ran) == ({}, True, 0, ["hidden"])
    assert outcome[:2] == ("failed", "Unknown tool: 'hidden'")


@_VIEWS
def test_an_answer_to_a_task_whose_tool_is_shown_runs_it(is_async: bool) -> None:
    world, _, task_id = _created("asks", is_async)
    world.server.run_task(task_id)
    assert _answered(world, is_async, task_id).message["result"]["resultType"] == "complete"
    world.server.run_task(task_id)
    assert _outcome(world, task_id)[0] == "completed"


# ----- a link to a hidden tool -----


def _links(world: _World, is_async: bool) -> list[dict[str, Any]]:
    over_the_wire = _call(world, is_async, "linking").message["result"]
    streamed = _streamed_call(world, is_async, "linking").message["result"]
    in_process = _in_process_call(world, is_async, "linking")
    return [
        row["affordances"]["cancel"]
        for answer in (over_the_wire, streamed, in_process)
        for row in answer["structuredContent"]["items"]
    ]


@_VIEWS
def test_a_link_to_a_hidden_tool_names_no_tool(is_async: bool) -> None:
    named = {"available": True, "tool": "target", "arguments": {"number": "A-1"}}
    assert _links(_world(_Gate()), is_async) == [named] * 3
    assert _links(_world(_Gate("target")), is_async) == [{"available": True}] * 3


@_VIEWS
def test_a_links_target_is_judged_under_its_own_name_and_the_callers_entries(
    is_async: bool,
) -> None:
    gate = _Gate()
    _links(_world(gate, base=lambda request, token: {"role": "clerk", "action": "x"}), is_async)
    assert gate.names() == ["linking", "target"] * 3
    for name, asked in gate.asked:
        assert asked["request"] is not None
        assert (asked["action"], asked["role"], asked["transport"]) == (name, "clerk", "mcp")


# ----- what the gate is handed, and how often -----


@_VIEWS
def test_a_listing_asks_once_per_tool_under_its_own_name_and_entries(is_async: bool) -> None:
    gate = _Gate()
    bases: list[Any] = []

    def base(request: Any, token: Any) -> dict[str, str]:
        bases.append(token)
        return {"role": "clerk"}

    _listed(_world(gate, base=base), is_async)
    assert gate.names() == ["hidden", "shown", "target", "linking"]
    assert {(name, asked["action"], asked["role"]) for name, asked in gate.asked} == {
        (name, name, "clerk") for name in gate.names()
    }
    assert len(bases) == 1


def test_in_process_the_gate_judges_by_what_the_token_there_holds() -> None:
    def gate(binding: Any, call_context: Any) -> bool:
        return call_context["manages"]

    def world() -> _World:
        return _world(gate, base=lambda request, token: {"manages": token.has_scope("manage")})

    with pytest.raises(KeyError):
        world().server.call_tool("hidden", {}, user=None)
    answer = async_to_sync(world().server.acall_tool)("hidden", {}, user=None, scopes=["manage"])
    assert answer["structuredContent"] == {"ran": "hidden"}


def test_one_request_gets_one_verdict_however_often_the_tool_is_looked_up() -> None:
    verdicts = iter([True, False, False])
    world = _world(lambda binding, call_context: next(verdicts))
    assert "error" not in _streamed_call(world, True).message
    assert next(verdicts) is False


@_named([_call, _in_process_call])
@_VIEWS
def test_a_gate_writing_to_its_context_writes_to_no_call(is_async: bool, route: Any) -> None:
    seen: list[Any] = []

    class _Reads(_Denies):
        def has_permission(self, principal: Any, spec: Any, *, call_context: Any) -> bool:
            seen.append(call_context.get("smuggled"))
            return True

    def gate(binding: Any, call_context: Any) -> bool:
        call_context["smuggled"] = True
        return True

    world = _world(gate, None, base=lambda request, token: {})
    world.server.register_tool(
        ServiceSpec(service=lambda: {}, permissions=[_Reads()]), name="reads"
    )
    route(world, is_async, "reads")
    assert seen and set(seen) == {None}


def _queries(binding: Any, call_context: Any) -> bool:
    return Invoice.objects.filter(number=binding.name).exists()


def test_a_gate_that_queries_works_on_every_async_route() -> None:
    Invoice.objects.create(number="hidden")
    for route in (_call, _streamed_call, _in_process_call):
        world = _world(_queries)
        route(world, True)
        assert world.ran == ["hidden"], route
    assert [tool["name"] for tool in _listed_in_process(_world(_queries), True)["tools"]] == [
        "hidden"
    ]
    world = _world(_queries, "asks")
    task_id = _call(world, True).message["result"]["taskId"]
    world.server.run_task(task_id)
    assert "error" not in _answered(world, True, task_id).message
    Invoice.objects.create(number="linking")
    Invoice.objects.create(number="target")
    assert all(link["tool"] == "target" for link in _links(_world(_queries), True))


async def test_a_gate_that_queries_from_a_sync_call_on_an_event_loop_hides_every_tool() -> None:
    world = _world(_queries)
    assert world.server.list_tools(user=None)["tools"] == []
    with pytest.raises(KeyError, match="No tool registered under 'hidden'"):
        world.server.call_tool("hidden", {}, user=None)


# ----- failures -----


def _raises(binding: Any, call_context: Any) -> Any:
    raise ValueError("secret")


def _denies(binding: Any, call_context: Any) -> Any:
    raise PermissionDenied("secret")


def _misconfigured(binding: Any, call_context: Any) -> Any:
    raise ImproperlyConfigured("secret")


async def _awaits(binding: Any, call_context: Any) -> Any:
    return True  # pragma: no cover


@pytest.mark.parametrize(
    "broken",
    [_raises, _denies, _misconfigured, _awaits, lambda *_: 1, lambda *_: None, lambda *_: "yes"],
    ids=["raises", "denies", "misconfigured", "awaitable", "one", "none", "string"],
)
@_named([_call, _streamed_call, _in_process_call, _listed, _listed_in_process])
@_VIEWS
def test_a_gate_that_fails_hides_the_tool_and_logs(
    is_async: bool, route: Any, broken: Any, caplog: pytest.LogCaptureFixture
) -> None:
    def gate(binding: Any, call_context: Any) -> Any:
        return broken(binding, call_context) if binding.name == "hidden" else True

    hidden = _world(gate)
    assert route(hidden, is_async) == route(_world(gate, None), is_async)
    assert hidden.ran == []
    (record,) = [record for record in caplog.records if "tool_gate" in record.getMessage()]
    assert "'hidden'" in record.getMessage()
    assert record.exc_info is not None


def test_a_gate_that_answers_no_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    _listed(_world(_Gate("hidden")), False)
    _call(_world(_Gate("hidden")), False)
    assert not [record for record in caplog.records if "tool_gate" in record.getMessage()]


def _no_base(request: Any, token: Any) -> Any:
    raise ValueError("secret")


@_named([_call, _streamed_call])
@_VIEWS
def test_a_failing_base_answers_alike_for_a_hidden_and_an_unknown_name(
    is_async: bool, route: Any
) -> None:
    hidden = route(_world(_Gate("hidden"), base=_no_base), is_async)
    assert hidden == route(_world(_Gate("hidden"), None, base=_no_base), is_async)
    assert hidden.message["error"]["code"] == -32603


@pytest.mark.parametrize("flavour", ["open", None], ids=["hidden", "unknown"])
@_VIEWS
def test_a_failing_base_fails_an_in_process_call_and_a_listing(
    is_async: bool, flavour: str | None
) -> None:
    world = _world(_Gate("hidden"), flavour, base=_no_base)
    for route in (_in_process_call, _listed_in_process):
        with pytest.raises(ImproperlyConfigured, match="call_context_base"):
            route(world, is_async)
    assert _listed(world, is_async).message["error"]["code"] == -32603


@pytest.mark.parametrize("registered", [True, False], ids=["hidden", "unknown"])
@_VIEWS
def test_a_hidden_tools_condition_does_not_decide_whether_the_base_is_asked(
    is_async: bool, registered: bool
) -> None:
    world = _World()
    world.server = MCPServer(
        name="t",
        auth_backend=AllowAnyBackend(),
        call_context_base=_no_base,
        tool_gate=_Gate("hidden"),
    )
    plain = ServiceSpec(service=lambda: {}, permissions=[Unrestricted()])
    world.server.register_tool(plain, name="plain")
    if registered:
        spec, _ = _hidden(world, "unavailable")
        world.server.register_tool(spec, name="hidden")
    with pytest.raises(ImproperlyConfigured, match="call_context_base"):
        _unavailable(world, is_async)


@_VIEWS
def test_the_tools_capability_stays_when_every_tool_is_hidden(is_async: bool) -> None:
    world = _world(_Gate("hidden", "shown", "target", "linking"))
    answer = _post(world, is_async, "server/discover", {})
    assert "tools" in answer.message["result"]["capabilities"]


# ----- caching, and a server with no gate -----


@_VIEWS
def test_every_page_of_a_gated_listing_is_private(is_async: bool) -> None:
    # It hides nothing here: what makes the page private is that it could.
    world = _world(_Gate(), page_size=1)
    params: dict[str, Any] = {}
    scopes = []
    while True:
        page = _post(world, is_async, "tools/list", params).message["result"]
        scopes.append(page["cacheScope"])
        if "nextCursor" not in page:
            break
        params = {"cursor": page["nextCursor"]}
    assert scopes == ["private"] * 4
    assert _all_listed_in_process(world, is_async)["cacheScope"] == "private"
    everything_hidden = _world(_Gate("hidden", "shown", "target", "linking"))
    empty = _listed(everything_hidden, is_async).message["result"]
    assert (empty["tools"], empty["cacheScope"]) == ([], "private")


@_VIEWS
def test_with_no_gate_a_listing_is_public_and_an_unknown_name_asks_no_base(is_async: bool) -> None:
    world = _world(None, base=_no_base)
    assert _all_listed_in_process(world, is_async)["cacheScope"] == "public"
    for route in (_call, _streamed_call):
        assert route(world, is_async, "nothing").message["error"]["code"] == -32602
    assert "nothing" in str(_in_process_call(world, is_async, "nothing"))


# ----- the dispatch deadline: awaited, so a hook abandoned in its thread holds up nothing -----


class _Held:
    """A hook that blocks until it is released, then answers ``answer``.

    A deadline spent before its thread starts leaves ``asked`` 0, so a test bounds it by 1."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked = 0
        self.waited = 0
        self.release = threading.Event()

    def __call__(self, *asked_with: Any) -> Any:
        # The cap is what ends the wait, and so fails the test, where no deadline does.
        if getattr(asked_with[0], "name", "hidden") == "hidden":
            self.asked += 1
            self.release.wait(2)
            self.waited += 1
        return self.answer


@pytest.fixture
def held() -> Iterator[Callable[[Any], _Held]]:
    """Builds held hooks, every one of them released when the test is over."""
    hooks: list[_Held] = []

    def build(answer: Any) -> _Held:
        hooks.append(_Held(answer))
        return hooks[-1]

    yield build
    for hook in hooks:
        hook.release.set()


def _takes(seconds: float, answer: Any) -> Any:
    def hook(*_: Any) -> Any:
        time.sleep(seconds)
        return answer

    return hook


async def _acall(world: _World, params: dict[str, Any], **meta: Any) -> _Answer:
    params = {"name": "hidden", "arguments": {}, **params}
    with override_settings(ROOT_URLCONF=urlconf_for(world.server, is_async=True)):
        posted = AsyncClient().post("/mcp/", **_request("tools/call", params, **meta))
        response, streamed = await _drained(posted)
    content = streamed if response.streaming else response.content
    return _Answer(response.status_code, dict(response.headers), response.streaming, content)


async def _called(world: _World) -> Any:
    return await _acall(world, {})


async def _called_malformed(world: _World) -> Any:
    return await _acall(world, {"arguments": 3})


async def _called_streamed(world: _World) -> Any:
    return await _acall(world, {}, progressToken="p")


async def _thread_free() -> None:
    """Waits out a hook an earlier call abandoned: one thread serves them all here."""
    await sync_to_async(lambda: None)()


async def _called_in_process(world: _World) -> Any:
    await _thread_free()
    return await world.server.acall_tool("hidden", {}, user=None)


def _result(answer: Any) -> Any:
    return answer.message.get("result") if isinstance(answer, _Answer) else answer


def _error_type(answer: Any) -> str | None:
    """What a failed tool result says went wrong, ``None`` for any other answer."""
    result = _result(answer)
    if not isinstance(result, dict) or not result.get("isError"):
        return None
    return json.loads(result["content"][0]["text"])["error"]["type"]


_RUNS = [_called, _called_streamed, _called_in_process]


@_named([*_RUNS, _called_malformed])
async def test_a_base_past_the_deadline_times_out_alike_whatever_the_name_is(
    route: Any, held: Any
) -> None:
    answers = []
    for gate, flavour in [
        (_Gate(), "open"),
        (_Gate(), "brisk"),
        (_Gate(), "unbounded"),
        (_Gate(), "task"),
        (_Gate(), "denies"),
        (_Gate("hidden"), "open"),
        (_Gate(), None),
    ]:
        base = held({})
        world = _world(gate, flavour, base=base, dispatch_timeout=0.2)
        answers.append(await route(world))
        assert base.waited == 0, "the answer waited for the hook"
        base.release.set()
        assert (world.ran, world.charged, world.enqueued) == ([], [], [])
        assert (base.asked <= 1, gate.asked) == (True, [])
    slow_service = _world(None, "brisk")
    slow_service.takes = 0.4
    timed_out = await _called_in_process(slow_service)
    assert _error_type(timed_out) == "timeout"
    assert _result(answers[0])["content"] == timed_out["content"]
    assert answers == [answers[0]] * len(answers)


@_named(_RUNS)
@pytest.mark.parametrize("flavour", ["open", "task", "patient"])
async def test_with_no_gate_a_base_past_the_deadline_times_the_call_out(
    flavour: str, route: Any, held: Any
) -> None:
    base = held({})
    world = _world(None, flavour, base=base, dispatch_timeout=0.2)
    assert _error_type(await route(world)) == "timeout"
    assert (world.ran, world.enqueued, base.asked <= 1) == ([], [], True)


@_named([*_RUNS, _called_malformed])
@pytest.mark.parametrize("flavour", ["open", "task", "patient", "brisk"])
async def test_a_gate_past_the_deadline_hides_the_tool_and_logs(
    flavour: str, route: Any, held: Any, caplog: pytest.LogCaptureFixture
) -> None:
    gate = held(True)
    world = _world(gate, flavour, dispatch_timeout=0.2)
    hidden = await route(world)
    assert gate.waited == 0, "the answer waited for the hook"
    assert (world.ran, world.charged, world.enqueued, gate.asked <= 1) == ([], [], [], True)
    records = [record for record in caplog.records if "tool_gate" in record.getMessage()]
    assert len(records) == 1
    record = records[0]
    assert "deadline" in record.getMessage()
    assert "'hidden'" in record.getMessage()
    assert (record.levelname, record.exc_info is not None) == ("ERROR", True)
    gate.release.set()
    assert hidden == await route(_world(_Gate(), None))


@_named(_RUNS)
async def test_the_base_and_the_gate_share_one_deadline(route: Any) -> None:
    world = _world(_takes(0.6, True), base=_takes(0.6, {}), dispatch_timeout=1.0)
    assert await route(world) == await route(_world(_Gate(), None))
    assert world.ran == []


@_named(_RUNS)
@pytest.mark.parametrize(
    "hooks",
    [{"gate": None, "base": _takes(0.6, {})}, {"gate": _takes(0.6, True)}],
    ids=["base", "gate"],
)
async def test_a_dispatch_gets_what_the_hooks_left(hooks: dict[str, Any], route: Any) -> None:
    world = _world(**hooks, dispatch_timeout=1.0)
    world.takes = 0.6
    assert _error_type(await route(world)) == "timeout"


@_named(_RUNS)
async def test_a_tools_own_deadline_used_up_by_the_hooks_starts_no_service(route: Any) -> None:
    world = _world(_takes(0.4, True), "brisk", dispatch_timeout=30.0)
    assert _error_type(await route(world)) == "timeout"
    assert (world.ran, world.charged) == ([], [])


@_named(_RUNS)
async def test_a_hidden_tools_own_deadline_changes_no_answer(route: Any) -> None:
    hidden = _world(_takes(0.4, False), "brisk", dispatch_timeout=30.0)
    assert await route(hidden) == await route(_world(_Gate(), None))


async def test_a_tools_own_deadline_used_up_still_makes_its_task() -> None:
    world = _world(_takes(0.4, True), "brisk_task", dispatch_timeout=30.0)
    assert _result(await _called(world))["resultType"] == "task"
    assert len(world.enqueued) == 1


@_named(_RUNS)
@pytest.mark.parametrize(
    ("flavour", "server_wide"), [("patient", 1.0), ("unbounded", 1.0), ("open", None)]
)
async def test_a_longer_deadline_or_none_is_the_one_the_dispatch_gets(
    flavour: str, server_wide: float | None, route: Any
) -> None:
    world = _world(_takes(0.3, True), flavour, base=_takes(0.3, {}), dispatch_timeout=server_wide)
    world.takes = 0.6
    assert _result(await route(world))["structuredContent"] == {"ran": "hidden"}


@pytest.mark.parametrize("raised", [TimeoutError, asyncio.TimeoutError])
@_named([_called, _called_streamed])
async def test_a_timeout_a_hook_raises_is_that_hooks_failure(
    route: Any, raised: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    def hook(*_: Any) -> Any:
        raise raised("a query gave up")

    failed = await route(_world(None, base=hook))
    assert failed.message["error"]["code"] == -32603
    assert await route(_world(hook)) == await route(_world(_Gate(), None))
    assert "tool_gate failed, so tool 'hidden' is hidden" in caplog.text


@pytest.mark.parametrize("late", ["base", "gate"])
async def test_a_hook_that_answers_late_changes_no_answer(late: str, held: Any) -> None:
    # One context asked twice is a streamed call: before its stream opens, then in its handler.
    hook = held({} if late == "base" else True)
    hooks = {"gate": _Gate(), "base": hook} if late == "base" else {"gate": hook}
    world = _world(**hooks, flavour="unbounded", dispatch_timeout=0.2)
    context = world.server._call_context(user=None, request=None, scopes=None)
    params = {"name": "hidden", "arguments": {}}

    await _thread_free()
    first = await async_call.handle_tools_call_async(params, context)
    hook.release.set()
    await _thread_free()

    assert await async_call.handle_tools_call_async(params, context) == first
    assert (world.ran, hook.asked <= 1) == ([], True)


@pytest.mark.parametrize("name", [None, 7, ["hidden"]])
async def test_a_name_that_is_no_string_asks_no_hook(name: Any, held: Any) -> None:
    gate, base = _Gate(), held({})
    world = _world(gate, base=base)
    context = world.server._call_context(user=None, request=None, scopes=None)
    refused = await async_call.handle_tools_call_async({"name": name}, context)
    assert "'name' is required" in refused.message
    assert (gate.asked, base.asked) == ([], 0)


async def test_a_client_that_leaves_while_a_hook_runs_cancels_the_call(held: Any) -> None:
    gate = held(True)
    world = _world(gate)
    call = asyncio.ensure_future(_called_in_process(world))
    while not gate.asked:
        await asyncio.sleep(0.01)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert world.ran == []


@_named(_RUNS)
async def test_with_no_hooks_a_dispatch_gets_the_whole_deadline(
    route: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[float | None] = []
    bounded = async_call.run_with_deadline

    async def recorded(work: Any, seconds: float | None) -> Any:
        given.append(seconds)
        return await bounded(work, seconds)

    monkeypatch.setattr(async_call, "run_with_deadline", recorded)
    for flavour in ("open", "patient", "unbounded"):
        await route(_world(None, flavour, dispatch_timeout=20.0))
    # A streamed call's checks come off it first.
    assert given == pytest.approx([20.0, 30.0, None], abs=1)


async def test_only_a_tool_call_asks_the_gate_before_it_might_stream() -> None:
    gate = _Gate()
    world = _world(gate)
    with override_settings(ROOT_URLCONF=urlconf_for(world.server, is_async=True)):
        request = _request("completion/complete", {"name": "hidden"}, progressToken="p")
        await AsyncClient().post("/mcp/", **request)
    assert gate.asked == []
