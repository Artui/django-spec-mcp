from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

import django_filters
import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest
from django.test import AsyncClient, Client, override_settings
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    AdditionalInputRequired,
    Affordance,
    DataclassPresenter,
    DataclassValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
    ValidationContext,
    Validator,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.output import build_error_tool_result
from django_spec_mcp.registry.types.resource_binding import ResourceBinding
from django_spec_mcp.subscriptions.in_memory_subscription_broker import InMemorySubscriptionBroker
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.test_tool_schemas import DUMP, _listing
from tests.testapp.kernel_shapes import InvoiceOutput
from tests.testapp.models import Invoice
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import MODERN, TypedByTheCall

pytestmark = pytest.mark.django_db(transaction=True)

_VIEWS = pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
_GRANTED = {"grants": ("number",)}
_NAMED_IN_HEADER = {
    "tools/call": "name",
    "resources/read": "uri",
    "tasks/get": "taskId",
    "tasks/update": "taskId",
}


class _GrantsFilterSet(django_filters.FilterSet):
    """Declares ``number`` only to a call whose ``grants`` entry names it."""

    class Meta:
        model = Invoice
        fields = ["sent", "number"]

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
        return ["sent", *(call_context.get("grants") or ())]


class _HasGrants(PermissionCheck):
    """Admits a call whose ``grants`` entry is there, keeping every context it was asked under."""

    def __init__(self) -> None:
        self.contexts: list[dict[str, Any]] = []

    def has_permission(self, principal: Any, spec: Any, *, call_context: Any) -> bool:
        self.contexts.append(call_context)
        return bool(call_context.get("grants"))


class _Records(_HasGrants):
    """Admits every call."""

    def has_permission(self, principal: Any, spec: Any, *, call_context: Any) -> bool:
        super().has_permission(principal, spec, call_context=call_context)
        return True


class _Hook:
    """A ``call_context_base`` answering ``answer``, or what it returns, and counting its asks."""

    def __init__(self, answer: Any = None) -> None:
        self.answer = _GRANTED if answer is None else answer
        self.asked: list[tuple[HttpRequest, TokenInfo]] = []

    def __call__(self, request: HttpRequest, token: TokenInfo) -> Any:
        self.asked.append((request, token))
        return self.answer(request, token) if callable(self.answer) else self.answer


class _RawBackend(AllowAnyBackend):
    """Resolves the test's user, with a ``raw`` the way a real backend leaves one."""

    def authenticate(self, request: HttpRequest) -> TokenInfo:
        user = get_user_model().objects.get(username="ann")
        return TokenInfo(user=user, scopes=(), raw={"workspace": "north"})


@dataclass
class _Confirmation:
    confirmed: bool = False


def _ask_first(*, confirmed: bool = False) -> dict[str, bool]:
    if not confirmed:
        raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
    return {"confirmed": confirmed}


def _invoices() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: Invoice.objects.all(),
        filter_set=_GrantsFilterSet,
        presenter=DataclassPresenter(InvoiceOutput),
        permissions=[Unrestricted()],
    )


def _row(**reads: Any) -> dict[str, Any]:
    return {"row": reads}


def _server(
    hook: Any = None,
    *,
    check: PermissionCheck | None = None,
    auth_backend: Any = None,
    exception_map: Any = None,
    **config: Any,
) -> MCPServer:
    """A server with one tool or resource per thing that reads the call's context."""
    gate = check or _HasGrants()
    store = InMemoryTaskStore()
    server = MCPServer(
        name="t",
        auth_backend=auth_backend or AllowAnyBackend(),
        task_store=store,
        task_executor=RecordingExecutor(store),
        subscription_broker=InMemorySubscriptionBroker(),
        pool_seeds=DEFAULT_POOL_SEEDS.extend(
            grants=lambda *, call_context: call_context.get("grants")
        ),
        config=build_mcp_config(**config),
        exception_map=exception_map,
        call_context_base=hook,
    )
    gated = ServiceSpec(
        service=_ask_first, validator=DataclassValidator(_Confirmation), permissions=[gate]
    )
    condition = Affordance(
        code="no_grants", reason="No grants.", when=lambda *, call_context: "grants" in call_context
    )
    server.register_tool(_invoices(), name="invoices", paginate=True)
    server.register_tool(
        _invoices(), name="invoices.task", paginate=True, task_policy=TaskPolicy.REQUIRED
    )
    server.register_tool(gated, name="gated", task_policy=TaskPolicy.REQUIRED)
    server.register_tool(
        ServiceSpec(service=lambda: {}, permissions=[Unrestricted()], affordances=[condition]),
        name="conditioned",
    )
    server.register_resource(
        SelectorSpec(kind=SelectorKind.RETRIEVE, selector=_row, permissions=[gate]),
        name="all",
        uri_template="rows://all",
    )
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda *, pk: {"pk": pk},
            reads=Parameters([Parameter("pk", "integer", required=True)]),
            permissions=[gate],
        ),
        name="one",
        uri_template="row://{pk}",
        completions={"pk": lambda: ["1"]},
    )
    server.resources.register(
        ResourceBinding(
            name="view",
            uri_template="view://grants",
            description=None,
            selector=lambda *, grants: {"grants": grants},
        )
    )
    return server


async def _last_frame(response: Any, *, first: bool) -> Any:
    """The JSON-RPC message an async answer carries: a stream's last, or its first."""
    response = await response
    if not response.streaming:
        return response.json()
    message: Any = None
    async for chunk in response.streaming_content:
        for line in chunk.decode().splitlines():
            if line.startswith("data: "):
                message = json.loads(line[len("data: ") :])
        if first and message is not None:
            break
    await response.streaming_content.aclose()
    return message


def _rpc(
    server: MCPServer, is_async: bool, method: str, params: dict[str, Any], **meta: Any
) -> dict[str, Any]:
    """The JSON-RPC message ``method`` is answered with by the mounted endpoint."""
    capabilities = {"extensions": {TASKS_EXTENSION_ID: {}}, "elicitation": {}}
    body = {
        **params,
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientCapabilities": capabilities,
            **meta,
        },
    }
    headers = {"Mcp-Protocol-Version": MODERN, "Mcp-Method": method}
    if method in _NAMED_IN_HEADER:
        headers["Mcp-Name"] = params[_NAMED_IN_HEADER[method]]
    client: Any = AsyncClient() if is_async else Client()
    with override_settings(ROOT_URLCONF=urlconf_for(server, is_async=is_async)):
        response = client.post(
            "/mcp/",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": body}),
            content_type="application/json",
            headers=headers,
        )
        if not is_async:
            return response.json()
        return async_to_sync(_last_frame)(response, first=method == "subscriptions/listen")


def _call(server: MCPServer, is_async: bool, name: str, **arguments: Any) -> dict[str, Any]:
    return _rpc(server, is_async, "tools/call", {"name": name, "arguments": arguments})


def _refused(answer: dict[str, Any]) -> bool:
    """Whether a caller without the entry was told so; any other failure is the test's."""
    if "error" in answer:
        assert answer["error"]["code"] == -32006, answer
        return True
    return False


def _filtered(result: dict[str, Any]) -> bool:
    """Whether the ``number`` filter was admitted and ran, or was refused as unknown."""
    if result.get("isError"):
        assert "Unknown argument" in str(result), result
        return False
    assert [row["number"] for row in result["structuredContent"]["items"]] == ["A-1"]
    return True


def _names(answer: dict[str, Any], key: str) -> set[str]:
    return {entry["name"] for entry in answer["result"][key]}


# ----- one row per place that builds a context: whether the caller's entry reached it -----


def _tools_call(server: MCPServer, is_async: bool) -> bool:
    return _filtered(_call(server, is_async, "invoices", number="A-1")["result"])


def _streamed_tools_call(server: MCPServer, is_async: bool) -> bool:
    params = {"name": "invoices", "arguments": {"number": "A-1"}}
    return _filtered(_rpc(server, is_async, "tools/call", params, progressToken="p")["result"])


def _task_creation(server: MCPServer, is_async: bool) -> bool:
    answer = _call(server, is_async, "gated")
    return not _refused(answer) and answer["result"]["resultType"] == "task"


def _task_worker(server: MCPServer, is_async: bool) -> bool:
    task_id = _call(server, is_async, "invoices.task", number="A-1")["result"]["taskId"]
    server.run_task(task_id)
    return _filtered(server.task_store.get(task_id).task.result)


def _listing_permission(server: MCPServer, is_async: bool) -> bool:
    return "gated" in _names(_rpc(server, is_async, "tools/list", {}), "tools")


def _listing_condition(server: MCPServer, is_async: bool) -> bool:
    return "conditioned" in _names(_rpc(server, is_async, "tools/list", {}), "tools")


def _resources_list(server: MCPServer, is_async: bool) -> bool:
    return "all" in _names(_rpc(server, is_async, "resources/list", {}), "resources")


def _templates_list(server: MCPServer, is_async: bool) -> bool:
    answer = _rpc(server, is_async, "resources/templates/list", {})
    return "one" in _names(answer, "resourceTemplates")


def _spec_read(server: MCPServer, is_async: bool) -> bool:
    return not _refused(_rpc(server, is_async, "resources/read", {"uri": "row://7"}))


def _view_read(server: MCPServer, is_async: bool) -> bool:
    answer = _rpc(server, is_async, "resources/read", {"uri": "view://grants"})
    return json.loads(answer["result"]["contents"][0]["text"]) == {"grants": ["number"]}


def _completion(server: MCPServer, is_async: bool) -> bool:
    params = {
        "ref": {"type": "ref/resource", "uri": "row://{pk}"},
        "argument": {"name": "pk", "value": ""},
    }
    return not _refused(_rpc(server, is_async, "completion/complete", params))


def _subscription(server: MCPServer, is_async: bool) -> bool:
    params = {"notifications": {"resourceSubscriptions": ["row://7"]}}
    frame = _rpc(server, is_async, "subscriptions/listen", params)
    return bool(frame["params"]["notifications"].get("resourceSubscriptions"))


def _call_tool(server: MCPServer, is_async: bool) -> bool:
    if is_async:
        answer: Any = async_to_sync(server.acall_tool)("invoices", {"number": "A-1"}, user=None)
        return _filtered(answer)
    return _filtered(server.call_tool("invoices", {"number": "A-1"}, user=None).to_dict())


def _list_tools(server: MCPServer, is_async: bool) -> bool:
    page: Any = (
        async_to_sync(server.alist_tools)(user=None) if is_async else server.list_tools(user=None)
    )
    return {tool["name"] for tool in page["tools"]} >= {"gated", "conditioned"}


def _unavailable_tools(server: MCPServer, is_async: bool) -> bool:
    unavailable = (
        async_to_sync(server.aunavailable_tools)(user=None)
        if is_async
        else server.unavailable_tools(user=None)
    )
    return "conditioned" not in unavailable


def _aread_resource(server: MCPServer, is_async: bool) -> bool:
    return "contents" in str(async_to_sync(server.aread_resource)("row://7", user=None))


_EVERYWHERE: list[Callable[[MCPServer, bool], bool]] = [
    _tools_call,
    _task_creation,
    _task_worker,
    _listing_permission,
    _listing_condition,
    _resources_list,
    _templates_list,
    _spec_read,
    _view_read,
    _completion,
    _call_tool,
    _list_tools,
    _unavailable_tools,
]
_PLACES = pytest.mark.parametrize(
    ("place", "is_async"),
    [
        pytest.param(place, is_async, id=f"{place.__name__[1:]}-{'async' if is_async else 'sync'}")
        for place in _EVERYWHERE
        for is_async in (False, True)
    ]
    + [
        pytest.param(place, True, id=f"{place.__name__[1:]}-async")
        for place in (_streamed_tools_call, _subscription, _aread_resource)
    ],
)


@pytest.fixture(autouse=True)
def _rows() -> None:
    Invoice.objects.create(number="A-1")
    Invoice.objects.create(number="A-2")


@_PLACES
def test_an_entry_the_hook_returned_reaches_every_place_a_caller_is_asked_about(
    place: Callable[[MCPServer, bool], bool], is_async: bool
) -> None:
    hook = _Hook()
    assert place(_server(hook, filter_listings_by_permissions=True), is_async)
    # One ask per request; the worker's run is a request of its own.
    assert len(hook.asked) == (2 if place is _task_worker else 1)


@_PLACES
def test_the_same_place_stays_narrow_without_the_entry(
    place: Callable[[MCPServer, bool], bool], is_async: bool
) -> None:
    assert not place(_server(_Hook({"other": 1}), filter_listings_by_permissions=True), is_async)
    assert not place(_server(filter_listings_by_permissions=True), is_async)


@_VIEWS
def test_an_answer_to_a_task_is_asked_about_under_the_answerers_entries(is_async: bool) -> None:
    hook = _Hook()
    server = _server(hook)
    task_id = _call(server, is_async, "gated")["result"]["taskId"]
    server.run_task(task_id)
    (key,) = server.task_store.get(task_id).task.input_requests
    answer = {"action": "accept", "content": {"confirmed": True}}
    params = {"taskId": task_id, "inputResponses": {key: answer}}

    hook.answer = {}
    assert _refused(_rpc(server, is_async, "tasks/update", params))
    hook.answer = _GRANTED
    hook.asked.clear()
    assert "error" not in _rpc(server, is_async, "tasks/update", params)
    assert len(hook.asked) == 1


@_VIEWS
def test_a_validators_parameters_are_asked_under_the_entries(is_async: bool) -> None:
    validator = TypedByTheCall("typed")
    server = _server(_Hook())
    server.register_tool(
        ServiceSpec(
            service=lambda *, project: {"project": project},
            validator=validator,
            permissions=[Unrestricted()],
        ),
        name="typed",
        server_arguments=ServerArguments(values={"project": 7}),
    )
    in_process: Any = async_to_sync(server.acall_tool) if is_async else server.call_tool
    for call in (lambda: _call(server, is_async, "typed"), lambda: in_process("typed", user=None)):
        validator.handed.clear()
        call()
        assert validator.handed
        assert all(asked["grants"] == ("number",) for asked in validator.distinct())


@pytest.mark.parametrize("per_caller", [False, True], ids=["shared", "per-caller"])
def test_an_entry_read_by_subscript_fails_at_registration(per_caller: bool) -> None:
    class Subscripts(_GrantsFilterSet):
        @classmethod
        def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
            return ["sent", *call_context["grants"]]

    spec = replace(_invoices(), filter_set=Subscripts)
    with pytest.raises(KeyError, match="grants"):
        _server(_Hook(), per_caller_tool_schemas=per_caller).register_tool(
            spec, name="strict", paginate=True
        )


def test_two_callers_of_one_server_get_their_own_entries() -> None:
    server = _server(_Hook(lambda request, token: {"grants": token.scopes}))
    call: Any = async_to_sync(server.acall_tool)
    assert _filtered(call("invoices", {"number": "A-1"}, user=None, scopes=["number"]))
    assert not _filtered(call("invoices", {"number": "A-1"}, user=None))


def test_a_listing_nothing_asks_about_the_caller_asks_the_hook_nothing() -> None:
    hook = _Hook()
    server = MCPServer(name="t", auth_backend=AllowAnyBackend(), call_context_base=hook)
    server.register_tool(_invoices(), name="invoices", paginate=True)
    page: Any = server.list_tools(user=None)
    assert "number" not in page["tools"][0]["inputSchema"]["properties"]
    assert page["cacheScope"] == "public"
    assert hook.asked == []


# ----- what the server keeps for itself -----


@_VIEWS
def test_the_hook_cannot_stand_in_for_the_request_the_name_or_the_transport(is_async: bool) -> None:
    check = _Records()
    forged = {"request": "forged", "action": "forged", "transport": "forged", "grants": 1}
    _spec_read(_server(_Hook(forged), check=check), is_async)
    assert check.contexts
    for asked in check.contexts:
        assert isinstance(asked.pop("request"), HttpRequest)
        assert asked == {
            "action": "one",
            "transport": "mcp",
            "view": None,
            "format": None,
            "grants": 1,
        }


@_PLACES
def test_with_no_hook_a_context_holds_the_standard_entries_alone(
    place: Callable[[MCPServer, bool], bool], is_async: bool
) -> None:
    check = _Records()
    server = _server(check=check, filter_listings_by_permissions=True)
    place(server, is_async)
    for asked in check.contexts:
        assert isinstance(asked.pop("request"), HttpRequest)
        action = asked.pop("action")
        assert action in ("gated", "all", "one")
        assert asked == {"transport": "mcp", "view": None, "format": None}
    reads_no_permission = (_tools_call, _streamed_tools_call, _task_worker, _view_read, _call_tool)
    assert bool(check.contexts) is (place not in reads_no_permission)


# ----- what the hook is handed -----


def test_a_worker_asks_again_with_a_token_whose_raw_is_gone() -> None:
    ann = get_user_model().objects.create(username="ann")
    hook = _Hook(lambda request, token: _GRANTED if token.raw else {})
    server = _server(hook, auth_backend=_RawBackend())
    task_id = _call(server, False, "invoices.task", number="A-1")["result"]["taskId"]
    server.run_task(task_id)

    (_, sent), (request, replayed) = hook.asked
    assert sent.raw == {"workspace": "north"}
    assert (replayed.user, replayed.raw) == (ann, None)
    assert request.mcp_token is replayed
    assert not _filtered(server.task_store.get(task_id).task.result)


@pytest.mark.parametrize("handed", [False, True], ids=["synthesised", "handed"])
def test_in_process_the_hook_is_handed_the_calls_user_and_no_raw(handed: bool) -> None:
    ann = get_user_model().objects.create(username="ann")
    original = HttpRequest()
    original.mcp_token = TokenInfo(user=None, raw={"workspace": "north"})
    hook = _Hook()
    request = original if handed else None
    _server(hook).call_tool("invoices", {"number": "A-1"}, user=ann, request=request)

    ((seen, token),) = hook.asked
    assert (token.user, token.scopes, token.raw) == (ann, (), None)
    assert isinstance(seen, HttpRequest) and seen is not original
    assert seen.user == ann
    assert not hasattr(seen, "mcp_token")


@pytest.mark.parametrize("place", [_tools_call, _streamed_tools_call, _view_read, _call_tool])
def test_a_hook_that_queries_works_under_an_event_loop(place: Any) -> None:
    def queries(request: HttpRequest, token: TokenInfo) -> dict[str, Any]:
        return {"grants": ("number",) * Invoice.objects.filter(number="A-1").count()}

    assert place(_server(_Hook(queries)), True)


# ----- a failing hook is a fault -----


def _raises(request: HttpRequest, token: TokenInfo) -> Any:
    raise ValueError("secret")


def _denies(request: HttpRequest, token: TokenInfo) -> Any:
    raise PermissionDenied("secret")


async def _awaits(request: HttpRequest, token: TokenInfo) -> Any:
    return _GRANTED  # pragma: no cover


_FAULTS = pytest.mark.parametrize(
    "broken",
    [
        _raises,
        _denies,
        _awaits,
        lambda request, token: None,
        lambda request, token: [("grants", ("number",))],
    ],
    ids=["raises", "denies", "awaitable", "none", "pairs"],
)


def _answers_everything(exc: Exception) -> Any:
    return build_error_tool_result("mapped", error_type="mapped")


@_FAULTS
@_VIEWS
@pytest.mark.parametrize(
    ("method", "params", "meta"),
    [
        ("tools/call", {"name": "invoices", "arguments": {}}, {}),
        ("tools/call", {"name": "invoices", "arguments": {}}, {"progressToken": "p"}),
        ("tools/list", {}, {}),
        ("resources/read", {"uri": "row://7"}, {}),
        ("resources/read", {"uri": "view://grants"}, {}),
    ],
    ids=["call", "streamed", "list", "spec", "view"],
)
def test_a_failing_hook_is_an_internal_error_no_map_answers(
    method: str, params: Any, meta: Any, is_async: bool, broken: Any
) -> None:
    server = _server(
        broken, exception_map={Exception: _answers_everything}, filter_listings_by_permissions=True
    )
    answer = _rpc(server, is_async, method, params, **meta)
    assert answer["error"]["code"] == -32603, answer
    assert "secret" not in str(answer)


@_FAULTS
@_VIEWS
def test_a_failing_hook_raises_in_process(is_async: bool, broken: Any) -> None:
    server = _server(broken, exception_map={Exception: _answers_everything})
    with pytest.raises(ImproperlyConfigured, match="call_context_base") as raised:
        _call_tool(server, is_async)
    assert "secret" not in str(raised.value)
    assert raised.value.__cause__ is not None
    assert ("returned an awaitable" in str(raised.value.__cause__)) is (broken is _awaits)


def test_a_hook_failing_in_the_worker_fails_the_task_and_says_nothing_of_why() -> None:
    get_user_model().objects.create(username="ann")
    hook = _Hook(lambda request, token: {"grants": token.raw["workspace"] and ("number",)})
    server = _server(hook, auth_backend=_RawBackend())
    task_id = _call(server, False, "invoices.task", number="A-1")["result"]["taskId"]
    with pytest.raises(ImproperlyConfigured, match="call_context_base"):
        server.run_task(task_id)

    task = server.task_store.get(task_id).task
    assert task.status.value == "failed"
    assert "call_context_base" in task.status_message
    assert "NoneType" not in task.status_message


# ----- PER_CALLER_TOOL_SCHEMAS: each schema described to the caller asking -----

_ROUTES = pytest.mark.parametrize("in_process", [False, True], ids=["wire", "in-process"])


class _GrantsValidator(Validator):
    """Declares each name ``grants`` holds, keeping every context it was asked under."""

    def __init__(self) -> None:
        self.handed: list[Any] = []

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        self.handed.append(call_context)
        granted = (call_context or {}).get("grants") or ()
        return Parameters([Parameter(name, "string", required=True) for name in granted])

    def validate(self, arguments: Mapping[str, Any], context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


@pytest.fixture
def per_caller(settings: Any) -> None:
    # The setting and not the keyword, so a tree that has neither fails on its listing.
    settings.SPEC_MCP = {
        **getattr(settings, "SPEC_MCP", {}),
        "PER_CALLER_TOOL_SCHEMAS": True,
    }


def _described(hook: Any = None, *, validator: Validator | None = None, **extra: Any) -> MCPServer:
    """A server whose two tools declare ``number`` only to a caller granted it."""
    server = MCPServer(name="t", auth_backend=AllowAnyBackend(), call_context_base=hook, **extra)
    server.register_tool(_invoices(), name="filtered", paginate=True)
    server.register_tool(
        ServiceSpec(
            service=lambda *, number=None: {"number": number},
            validator=validator or _GrantsValidator(),
            permissions=[Unrestricted()],
        ),
        name="validated",
    )
    return server


def _page(server: MCPServer, is_async: bool, in_process: bool, **options: Any) -> dict[str, Any]:
    """A ``tools/list`` page that was answered, over the wire or in process."""
    if not in_process:
        answer = _rpc(server, is_async, "tools/list", {})
        assert "result" in answer, answer
        return answer["result"]
    listing: Any = async_to_sync(server.alist_tools) if is_async else server.list_tools
    return listing(user=None, **options)


def _schemas(page: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool["inputSchema"] for tool in page["tools"]}


def _takes_number(server: MCPServer, is_async: bool, in_process: bool, name: str) -> bool:
    """Whether a call of ``name`` admits ``number``, or refuses it as an unknown argument."""
    if not in_process:
        result: Any = _call(server, is_async, name, number="A-1")["result"]
    elif is_async:
        result = async_to_sync(server.acall_tool)(name, {"number": "A-1"}, user=None)
    else:
        result = server.call_tool(name, {"number": "A-1"}, user=None).to_dict()
    assert bool(result.get("isError")) is ("Unknown argument" in str(result)), result
    return not result.get("isError")


@_ROUTES
@_VIEWS
def test_each_caller_is_listed_the_arguments_its_own_call_admits(
    per_caller: None, is_async: bool, in_process: bool
) -> None:
    hook = _Hook()
    server = _described(hook)
    for entries, granted in ((_GRANTED, True), ({}, False)):
        hook.answer = entries
        hook.asked.clear()
        page = _page(server, is_async, in_process)
        asked = len(hook.asked)
        for name, schema in _schemas(page).items():
            assert ("number" in schema["properties"]) is granted, name
            assert schema["additionalProperties"] is False
            assert _takes_number(server, is_async, in_process, name) is granted, name
        assert _schemas(page)["validated"].get("required", []) == (["number"] if granted else [])
        assert page["cacheScope"] == "private"
        assert asked == 1


@_VIEWS
def test_two_callers_listing_in_process_are_told_apart_by_their_token(
    per_caller: None, is_async: bool
) -> None:
    server = _described(_Hook(lambda request, token: {"grants": token.scopes}))
    told = _schemas(_page(server, is_async, True, scopes=["number"]))["filtered"]["properties"]
    other = _schemas(_page(server, is_async, True))["filtered"]["properties"]
    assert told.keys() - other.keys() == {"number"}


@_ROUTES
@_VIEWS
def test_a_tool_is_described_under_the_context_its_call_runs_under(
    per_caller: None, is_async: bool, in_process: bool
) -> None:
    validator = _GrantsValidator()
    server = _described(_Hook(), validator=validator)
    seen = []
    for ask in (
        lambda: _page(server, is_async, in_process),
        lambda: _takes_number(server, is_async, in_process, "validated"),
    ):
        validator.handed.clear()
        ask()
        assert validator.handed
        for handed in validator.handed:
            assert isinstance(handed["request"], HttpRequest)
            seen.append({**handed, "request": handed["request"].method})
    assert seen[0]["action"] == "validated"
    assert seen[0]["grants"] == ("number",)
    assert all(each == seen[0] for each in seen)


@_ROUTES
@_VIEWS
def test_a_per_caller_listing_is_private_whatever_it_holds(
    per_caller: None, is_async: bool, in_process: bool
) -> None:
    page = _page(_described(), is_async, in_process)
    assert page["cacheScope"] == "private"
    assert all("number" not in schema["properties"] for schema in _schemas(page).values())
    empty = _page(MCPServer(name="t", auth_backend=AllowAnyBackend()), is_async, in_process)
    assert (empty["tools"], empty["cacheScope"]) == ([], "private")


def test_a_definition_built_once_is_private_to_the_caller_it_was_built_for(
    per_caller: None,
) -> None:
    page: Any = _described(_Hook()).list_tools(user=None, include_unavailable=True)
    assert "number" in _schemas(page)["filtered"]["properties"]
    assert page["cacheScope"] == "private"


def test_a_callers_schema_keeps_what_the_server_pages_and_answers(per_caller: None) -> None:
    server = _described(_Hook())
    server.register_tool(
        replace(
            _invoices(),
            selector=lambda *, workspace: Invoice.objects.all(),
            reads=Parameters([Parameter("workspace", "string", required=True)]),
        ),
        name="answered",
        paginate=True,
        max_page_size=7,
        server_arguments=ServerArguments(values={"workspace": "north"}),
    )
    schema = _schemas(server.list_tools(user=None))["answered"]
    assert schema["properties"].keys() == {"sent", "number", "page", "limit"}
    assert schema["properties"]["limit"]["maximum"] == 7
    assert "required" not in schema


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
def test_with_nothing_that_varies_the_per_caller_entries_are_the_shared_ones(
    per_caller: None,
) -> None:
    assert _listing() == json.loads(DUMP.read_text(encoding="utf-8"))


def test_the_setting_is_off_by_default_and_a_server_may_differ(per_caller: None) -> None:
    assert build_mcp_config().per_caller_tool_schemas is True
    assert build_mcp_config(per_caller_tool_schemas=False).per_caller_tool_schemas is False
    with override_settings(SPEC_MCP={}):
        assert build_mcp_config().per_caller_tool_schemas is False
        assert build_mcp_config(per_caller_tool_schemas=True).per_caller_tool_schemas is True


def _failing_for(entry: str, error: Exception) -> SelectorSpec:
    """The invoices, behind a FilterSet that raises for a caller holding ``entry``."""

    class Fails(_GrantsFilterSet):
        @classmethod
        def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
            if entry in call_context:
                raise error
            return ["sent"]

    return replace(_invoices(), filter_set=Fails)


@_VIEWS
@pytest.mark.parametrize(
    ("error", "code"),
    [(ValueError("secret"), -32603), (PermissionDenied("secret"), -32006)],
    ids=["fault", "denial"],
)
def test_a_description_that_raises_fails_that_callers_listing_as_it_fails_the_call(
    per_caller: None, is_async: bool, error: Exception, code: int
) -> None:
    hook = _Hook({"broken": True})
    server = _described(hook)
    server.register_tool(_failing_for("broken", error), name="broken", paginate=True)
    for answer in (
        _rpc(server, is_async, "tools/list", {}),
        _call(server, is_async, "broken"),
    ):
        assert answer["error"]["code"] == code, answer
        assert "secret" not in str(answer)
    with pytest.raises(type(error), match="secret"):
        _page(server, is_async, True)

    hook.answer = {}
    assert "broken" in _schemas(_page(server, is_async, False))


def test_only_a_tool_the_listing_holds_is_described(per_caller: None) -> None:
    spec = _failing_for("broken", ValueError("asked"))
    refused = replace(spec, permissions=[_HasGrants()])
    hook = _Hook({"broken": True})
    # With the listing unfiltered, a tool this caller may not call is described to it.
    unfiltered = _described(hook)
    unfiltered.register_tool(refused, name="broken", paginate=True)
    with pytest.raises(ValueError, match="asked"):
        unfiltered.list_tools(user=None)

    gated = _described(hook, tool_gate=lambda binding, call_context: binding.name != "broken")
    gated.register_tool(refused, name="broken", paginate=True)
    filtered = _described(hook, config=build_mcp_config(filter_listings_by_permissions=True))
    filtered.register_tool(refused, name="broken", paginate=True)
    for server in (gated, filtered):
        assert _schemas(server.list_tools(user=None)).keys() == {"filtered", "validated"}


@_VIEWS
def test_a_failing_hook_fails_a_per_caller_listing(per_caller: None, is_async: bool) -> None:
    assert _rpc(_described(_raises), is_async, "tools/list", {})["error"]["code"] == -32603
    with pytest.raises(ImproperlyConfigured, match="call_context_base"):
        _page(_described(_raises), is_async, True)


@_ROUTES
@_VIEWS
def test_with_no_hook_a_declaration_may_still_ask_the_callers_request_and_query(
    per_caller: None, is_async: bool, in_process: bool
) -> None:
    class ReadsTheRequest(_GrantsFilterSet):
        @classmethod
        def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
            asked = isinstance(call_context["request"], HttpRequest)
            return ["number"] if asked and Invoice.objects.filter(number="A-1").exists() else []

    server = _described()
    spec = replace(_invoices(), filter_set=ReadsTheRequest)
    server.register_tool(spec, name="reads", paginate=True)
    page = _page(server, is_async, in_process)
    assert "number" in _schemas(page)["reads"]["properties"]
    assert _takes_number(server, is_async, in_process, "reads")
