from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import Http404
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    AdditionalInputRequired,
    Affordance,
    ContextArguments,
    NotPermitted,
    Parameter,
    Parameters,
    PermissionCheck,
    PresentationContext,
    Presenter,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceNotFound,
    ServiceSpec,
    SpecRegistry,
    Unrestricted,
)
from typing_extensions import TypedDict

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.subscriptions.in_memory_subscription_broker import InMemorySubscriptionBroker
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from tests.tasks.conftest import RecordingExecutor
from tests.utils import make_server, rpc

pytestmark = pytest.mark.django_db(transaction=True)

GROUP_AND_ROW = {"group": 1, "id": 7}


class _OfGroupOne(PermissionCheck):
    """Reads the built view, as a check written for HTTP does."""

    def has_permission(self, principal: Any, spec: Any, *, view: Any) -> bool:
        return view.kwargs["group"] == 1


class _NoOne(PermissionCheck):
    """Refuses everyone, reading nothing of the call."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


class _Faulty(PermissionCheck):
    """Fails for everyone, reading nothing of the call."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        raise RuntimeError("no answer")


class _IndexesArguments(PermissionCheck):
    """Cannot answer a call handed no arguments."""

    def has_permission(self, principal: Any, spec: Any, *, arguments: Any) -> bool:
        return "title" not in arguments


class _RaisesOnArguments(PermissionCheck):
    """Takes the arguments, and answers with the exception it was built with."""

    def __init__(self, raised: Exception) -> None:
        self.raised = raised

    def has_permission(self, principal: Any, spec: Any, *, arguments: Any) -> bool:
        raise self.raised


class _OfScopeOne(PermissionCheck):
    """Names a seed whose resolver reads the built view."""

    def has_permission(self, principal: Any, spec: Any, *, scope: Any) -> bool:
        return scope == 1


class _Row(TypedDict):
    row: int


def _row_of(*, view: Any) -> _Row:
    return {"row": view.kwargs["id"]}


def _show(*, row: int) -> dict[str, int]:
    return {"row": row}


class _World:
    """A server of tools whose specs read ``view.kwargs``, and what ``build`` was asked."""

    def __init__(self, *, raises: Exception | None = None, **overrides: Any) -> None:
        self.asked: list[dict[str, Any]] = []
        self.raises = raises
        config = {
            name: overrides.pop(name)
            for name in (
                "filter_listings_by_permissions",
                "per_caller_tool_schemas",
                "require_tool_permissions",
            )
            if name in overrides
        }
        store = InMemoryTaskStore()
        self.server: MCPServer = make_server(
            task_store=store,
            task_executor=RecordingExecutor(store),
            subscription_broker=InMemorySubscriptionBroker(),
            config=build_mcp_config(**config),
            **overrides,
        )

    def view(self, *, arguments: Any) -> dict[str, Any]:
        self.asked.append(dict(arguments))
        if self.raises is not None:
            raise self.raises
        return {"view": SimpleNamespace(kwargs=dict(arguments))}

    @property
    def context_arguments(self) -> ContextArguments:
        return ContextArguments(
            parameters=Parameters.of(
                Parameter("group", "integer", required=True),
                Parameter("id", "integer", required=True),
            ),
            build=self.view,
        )

    def spec(self, *checks: PermissionCheck, service: Any = _show, **fields: Any) -> ServiceSpec:
        return ServiceSpec(
            service=service,
            kwargs=_row_of,
            permissions=checks or (_OfGroupOne(),),
            context_arguments=self.context_arguments,
            atomic=False,
            **fields,
        )

    def tool(self, *checks: PermissionCheck, name: str = "show", **knobs: Any) -> None:
        self.server.register_tool(self.spec(*checks), name=name, description="d", **knobs)

    def card(self, *checks: PermissionCheck) -> None:
        """A resource whose URI names the scope ``build`` reads."""
        self.server.register_resource(
            SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=_show,
                kwargs=_row_of,
                permissions=checks or (_OfGroupOne(),),
                context_arguments=self.context_arguments,
            ),
            name="card",
            uri_template="cards://{group}/{id}",
            completions={"id": lambda: ["7"]},
        )


def _wire(
    world: _World,
    arguments: dict[str, Any],
    sent: dict[str, Any] | None = None,
    *,
    is_async: bool,
    **meta: Any,
) -> Any:
    params = {"name": "show", "arguments": arguments, **(sent or {})}
    answer = rpc(world.server, is_async, "tools/call", params, **meta)
    return answer.get("result", answer.get("error"))


def _sync(world: _World, arguments: dict[str, Any], **sent: Any) -> Any:
    return _wire(world, arguments, sent, is_async=False)


def _async(world: _World, arguments: dict[str, Any], **sent: Any) -> Any:
    return _wire(world, arguments, sent, is_async=True)


def _streamed(world: _World, arguments: dict[str, Any], **sent: Any) -> Any:
    return _wire(world, arguments, sent, is_async=True, progressToken="p")


def _in_process(world: _World, arguments: dict[str, Any]) -> Any:
    try:
        return world.server.call_tool("show", arguments, user=None).to_dict()
    except NotPermitted:
        return {"code": -32006, "message": "Insufficient permission"}


def _in_process_async(world: _World, arguments: dict[str, Any]) -> Any:
    answer: Any = async_to_sync(world.server.acall_tool)("show", arguments, user=None)
    return answer if isinstance(answer, dict) else answer.to_dict()


Route = Callable[..., Any]
_WIRE: list[Route] = [_sync, _async, _streamed]
_ROUTES = pytest.mark.parametrize(
    "route", [*_WIRE, _in_process, _in_process_async], ids=lambda route: route.__name__.strip("_")
)


def _denied(answer: Any) -> bool:
    return answer.get("code") == -32006


# ---------- the caller's value reaches the spec ----------


@_ROUTES
def test_the_provider_reads_the_callers_value_and_build_is_asked_once(route: Route) -> None:
    world = _World()
    world.tool()

    result = route(world, GROUP_AND_ROW)

    assert result["structuredContent"] == {"row": 7}, result
    assert world.asked == [GROUP_AND_ROW]


@pytest.mark.parametrize("route", _WIRE, ids=lambda route: route.__name__.strip("_"))
def test_build_is_asked_once_on_the_scope_an_answer_names(route: Route) -> None:
    world = _World()
    world.tool()
    answer = {ELICITATION_KEY: {"action": "accept", "content": {"id": 8}}}

    result = route(world, GROUP_AND_ROW, inputResponses=answer)

    assert result["structuredContent"] == {"row": 8}, result
    assert world.asked == [{"group": 1, "id": 8}]


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_task_reads_the_callers_value_and_its_worker_asks_build_again(is_async: bool) -> None:
    world = _World()
    world.tool(task_policy=TaskPolicy.REQUIRED)

    handle = _wire(world, GROUP_AND_ROW, is_async=is_async)

    assert handle["resultType"] == "task", handle
    assert world.asked == [GROUP_AND_ROW]
    world.server.run_task(handle["taskId"])
    record = world.server.task_store.get(handle["taskId"])
    assert record.task.result["structuredContent"] == {"row": 7}, record
    assert world.asked == [GROUP_AND_ROW] * 2


def _confirmed(*, row: int, confirmed: bool = False) -> dict[str, int]:
    if not confirmed:
        raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
    return {"row": row}


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_an_answered_task_is_judged_under_the_callers_scope(is_async: bool) -> None:
    world = _World()
    reads = Parameters.of(Parameter("confirmed", "boolean"))
    world.server.register_tool(
        world.spec(service=_confirmed, reads=reads),
        name="show",
        description="d",
        task_policy=TaskPolicy.REQUIRED,
    )
    task_id = _wire(world, GROUP_AND_ROW, is_async=is_async)["taskId"]
    world.server.run_task(task_id)
    asked = rpc(world.server, is_async, "tasks/get", {"taskId": task_id})["result"]
    ((key, _request),) = asked["inputRequests"].items()
    world.asked.clear()

    answer = {"action": "accept", "content": {"confirmed": True}}
    params = {"taskId": task_id, "inputResponses": {key: answer}}
    updated = rpc(world.server, is_async, "tasks/update", params)

    assert "error" not in updated, updated
    assert world.asked == [GROUP_AND_ROW]
    world.server.run_task(task_id)
    result = world.server.task_store.get(task_id).task.result
    assert result["structuredContent"] == {"row": 7}, result


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_an_answered_task_whose_row_build_cannot_find_completes_not_found(is_async: bool) -> None:
    world = _World()
    reads = Parameters.of(Parameter("confirmed", "boolean"))
    world.server.register_tool(
        world.spec(service=_confirmed, reads=reads),
        name="show",
        description="d",
        task_policy=TaskPolicy.REQUIRED,
    )
    task_id = _wire(world, GROUP_AND_ROW, is_async=is_async)["taskId"]
    world.server.run_task(task_id)
    asked = rpc(world.server, is_async, "tasks/get", {"taskId": task_id})["result"]
    ((key, _request),) = asked["inputRequests"].items()
    world.raises = Http404()

    answer = {"action": "accept", "content": {"confirmed": True}}
    params = {"taskId": task_id, "inputResponses": {key: answer}}
    updated = rpc(world.server, is_async, "tasks/update", params)

    assert "error" not in updated, updated
    result = world.server.task_store.get(task_id).task.result
    assert result["isError"] is True, result
    assert '"not_found"' in result["content"][0]["text"], result


# ---------- a call missing one ----------


@_ROUTES
def test_a_permitted_caller_leaving_one_out_is_told_so(route: Route) -> None:
    world = _World()
    world.tool()

    result = route(world, {"group": 1})

    assert result.get("isError") is True, result
    assert "id" in result["content"][0]["text"], result
    assert "required" in result["content"][0]["text"], result
    assert world.asked == []


@_ROUTES
@pytest.mark.parametrize("arguments", [GROUP_AND_ROW, {"group": 1}], ids=["sent", "missing"])
def test_a_check_that_needs_no_context_refuses_whatever_was_sent(
    route: Route, arguments: dict[str, Any]
) -> None:
    world = _World()
    world.tool(_OfGroupOne(), _NoOne())

    assert _denied(route(world, arguments))
    # Asked before the checks, which read what it built.
    assert world.asked == ([arguments] if arguments == GROUP_AND_ROW else [])


class _Spent:
    """A rate limit nobody is left any of."""

    def consume(self, request: Any, token: Any) -> int:
        return 9


def test_build_is_asked_before_the_rate_limit() -> None:
    world = _World()
    world.tool(rate_limits=[_Spent()])

    assert _sync(world, GROUP_AND_ROW)["code"] == -32005
    assert world.asked == [GROUP_AND_ROW]


@pytest.mark.parametrize(
    ("check", "denied"),
    [
        (_IndexesArguments(), False),
        (_Faulty(), True),
        (_RaisesOnArguments(NotPermitted()), True),
        (_RaisesOnArguments(PermissionDenied()), True),
        (_RaisesOnArguments(PrincipalUnavailable()), True),
        (_RaisesOnArguments(RuntimeError()), False),
    ],
    ids=["cannot_answer", "faulty", "not_permitted", "permission_denied", "unavailable", "other"],
)
def test_only_a_check_waiting_for_the_arguments_leaves_the_caller_unrefused(
    check: PermissionCheck, denied: bool
) -> None:
    world = _World()
    world.tool(check)

    assert _denied(_sync(world, {"group": 1})) is denied


def test_a_check_admitting_the_caller_beside_one_that_waits_leaves_them_unrefused() -> None:
    world = _World()
    world.tool(_OfGroupOne(), Unrestricted())

    missing = _sync(world, {"group": 1})

    assert "required" in missing["content"][0]["text"], missing


class _ReadsRequest(PermissionCheck):
    """Names only the request."""

    def __init__(self, allows: bool) -> None:
        self.allows = allows

    def has_permission(self, principal: Any, spec: Any, *, request: Any) -> bool:
        return self.allows


class _ReadsCallContext(_ReadsRequest):
    """Names only the call context."""

    def has_permission(self, principal: Any, spec: Any, *, call_context: Any) -> bool:
        return self.allows


class _ReadsSeed(_ReadsRequest):
    """Names only a registered seed."""

    def has_permission(self, principal: Any, spec: Any, *, scope: Any) -> bool:
        return self.allows


_WAITING = pytest.mark.parametrize(
    "check", [_ReadsRequest, _ReadsCallContext, _ReadsSeed], ids=["request", "context", "seed"]
)
_SCOPE_SEEDS = DEFAULT_POOL_SEEDS.extend(scope=lambda *, view: view.kwargs["group"])


@_WAITING
def test_a_check_naming_any_keyword_but_arguments_hides_a_tool_from_a_permitted_caller(
    check: type[_ReadsRequest],
) -> None:
    world = _World(pool_seeds=_SCOPE_SEEDS, filter_listings_by_permissions=True)
    world.tool(check(True))
    world.tool(check(True), name="kept", always_listed=True)

    assert sorted(_listed(world)) == ["kept"]


@_WAITING
@_ROUTES
def test_a_check_naming_any_keyword_but_arguments_waits_for_the_scope(
    route: Route, check: type[_ReadsRequest]
) -> None:
    world = _World(pool_seeds=_SCOPE_SEEDS)
    world.tool(check(True), name="show")

    missing = route(world, {"group": 1})

    assert "required" in missing["content"][0]["text"], missing
    assert route(world, GROUP_AND_ROW)["structuredContent"] == {"row": 7}


@_WAITING
@_ROUTES
def test_a_check_naming_any_keyword_but_arguments_refuses_once_the_scope_is_sent(
    route: Route, check: type[_ReadsRequest]
) -> None:
    world = _World(pool_seeds=_SCOPE_SEEDS)
    world.tool(check(False), name="show")

    assert _denied(route(world, GROUP_AND_ROW))


def test_an_unguarded_tool_tells_its_caller_what_is_missing() -> None:
    world = _World(require_tool_permissions=False)
    spec = world.spec().derive(permissions=None)
    with pytest.warns(UserWarning):
        world.server.register_tool(spec, name="show", description="d")

    missing = _sync(world, {"group": 1})

    assert "required" in missing["content"][0]["text"], missing


def test_a_check_the_server_configured_wrongly_is_not_a_refusal() -> None:
    world = _World()
    world.tool(_RaisesOnArguments(ImproperlyConfigured("no")))

    assert _sync(world, {"group": 1})["code"] == -32603


def test_a_spec_without_context_arguments_still_denies_a_check_that_cannot_answer() -> None:
    world = _World()
    world.server.register_tool(
        ServiceSpec(
            service=_show,
            reads=Parameters.of(Parameter("row", "integer", required=True)),
            permissions=[_IndexesArguments()],
            atomic=False,
        ),
        name="show",
        description="d",
    )

    assert _denied(_sync(world, {}))


@pytest.mark.parametrize(
    "route", [*_WIRE, _in_process_async], ids=["sync", "async", "streamed", "in_process"]
)
def test_a_gated_tool_answers_the_same_with_and_without_them(route: Route) -> None:
    world = _World(tool_gate=lambda binding, call_context: False)
    world.tool()

    sent, missing = route(world, GROUP_AND_ROW), route(world, {})

    assert sent == missing
    assert sent["code"] == -32602
    assert world.asked == []


def test_a_gated_tool_is_an_unknown_name_to_call_tool_with_and_without_them() -> None:
    world = _World(tool_gate=lambda binding, call_context: False)
    world.tool()

    for arguments in (GROUP_AND_ROW, {}):
        with pytest.raises(KeyError, match="No tool registered under 'show'"):
            _in_process(world, arguments)
    assert world.asked == []


@_ROUTES
def test_a_tool_hidden_by_a_check_answers_the_same_with_and_without_them(route: Route) -> None:
    world = _World(filter_listings_by_permissions=True)
    world.tool(_NoOne())

    sent, missing = route(world, GROUP_AND_ROW), route(world, {})

    assert _listed(world) == {}
    assert _denied(sent)
    assert sent == missing


# ---------- what is listed ----------


def _listed(world: _World) -> dict[str, Any]:
    tools = rpc(world.server, False, "tools/list", {})["result"]["tools"]
    return {tool["name"]: tool["inputSchema"] for tool in tools}


@pytest.mark.parametrize("per_caller", [False, True], ids=["shared", "per_caller"])
def test_the_listing_requires_them_and_asks_no_build(per_caller: bool) -> None:
    world = _World(per_caller_tool_schemas=per_caller)
    world.tool()

    schema = _listed(world)["show"]

    assert sorted(schema["properties"]) == ["group", "id"]
    assert sorted(schema["required"]) == ["group", "id"]
    assert world.asked == []


def test_a_filtered_listing_hides_a_tool_whose_check_reads_the_built_context() -> None:
    world = _World(filter_listings_by_permissions=True)
    world.tool()
    world.tool(name="kept", always_listed=True)
    world.tool(Unrestricted(), name="open")

    assert sorted(_listed(world)) == ["kept", "open"]


# ---------- what ``build`` refuses ----------


@_ROUTES
@pytest.mark.parametrize("raised", [NotPermitted(), PermissionDenied()], ids=["spec", "django"])
def test_a_denial_raised_in_build_is_the_specs_own(route: Route, raised: Exception) -> None:
    world = _World(raises=raised)
    world.tool()

    assert _denied(route(world, GROUP_AND_ROW))


@_ROUTES
def test_a_row_build_cannot_find_is_the_tools_not_found(route: Route) -> None:
    world = _World(raises=Http404())
    world.tool()

    result = route(world, GROUP_AND_ROW)

    assert result["isError"] is True, result
    assert '"not_found"' in result["content"][0]["text"], result
    assert len(world.asked) == 1


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_task_whose_build_finds_no_row_is_answered_at_its_admission(is_async: bool) -> None:
    world = _World(raises=Http404())
    world.tool(task_policy=TaskPolicy.REQUIRED)

    result = _wire(world, GROUP_AND_ROW, is_async=is_async)

    assert result["isError"] is True, result
    assert '"not_found"' in result["content"][0]["text"], result
    assert "taskId" not in result, result
    assert len(world.asked) == 1


@pytest.mark.parametrize(
    ("raised", "said"),
    [(NotPermitted(), "Insufficient permission"), (Http404(), "not_found")],
    ids=["denied", "missing"],
)
def test_a_scope_lost_before_the_worker_runs_is_refused_there(raised: Exception, said: str) -> None:
    world = _World()
    world.tool(task_policy=TaskPolicy.REQUIRED)
    task_id = _sync(world, GROUP_AND_ROW)["taskId"]

    world.raises = raised
    world.server.run_task(task_id)

    task = world.server.task_store.get(task_id).task
    assert said in f"{task.result}{task.error}", task


# ---------- a resource names its scope in the URI ----------


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_resource_whose_build_finds_no_row_asks_it_once(is_async: bool) -> None:
    world = _World(raises=Http404())
    world.card()

    answer = rpc(world.server, is_async, "resources/read", {"uri": "cards://1/7"})

    assert answer["error"] == {
        "code": -32602,
        "message": "Resource not found: 'cards://1/7'",
        "data": {"uri": "cards://1/7"},
    }
    assert len(world.asked) == 1


def _watched(world: _World) -> Any:
    params = {"notifications": {"resourceSubscriptions": ["cards://1/7"]}}
    return rpc(world.server, True, "subscriptions/listen", params)


def test_a_resource_read_and_its_watch_read_the_uris_scope() -> None:
    world = _World()
    world.card()

    read = rpc(world.server, False, "resources/read", {"uri": "cards://1/7"})["result"]

    assert json.loads(read["contents"][0]["text"]) == {"row": 7}, read
    assert world.asked == [GROUP_AND_ROW]
    assert "cards://1/7" in str(_watched(world))


@pytest.mark.parametrize(
    "raised", [NotPermitted(), PermissionDenied(), Http404()], ids=["spec", "django", "missing"]
)
def test_a_watch_build_refuses_is_not_granted(raised: Exception) -> None:
    world = _World(raises=raised)
    world.card()

    opened = _watched(world)

    assert "error" not in opened, opened
    assert "cards://1/7" not in str(opened)


class _FindsNoRow(PermissionCheck):
    """Raises the kernel's not-found for everyone."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        raise ServiceNotFound("No such card.")


def test_a_watch_whose_check_finds_no_row_is_not_granted() -> None:
    world = _World()
    world.server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_show,
            reads=Parameters.of(Parameter("row", "integer", required=True)),
            permissions=[_FindsNoRow()],
        ),
        name="plain",
        uri_template="cards://1/{row}",
    )

    opened = _watched(world)

    assert "error" not in opened, opened
    assert "cards://1/7" not in str(opened)


def _completed(world: _World) -> dict[str, Any]:
    params = {
        "ref": {"type": "ref/resource", "uri": "cards://{group}/{id}"},
        "argument": {"name": "id", "value": ""},
    }
    return rpc(world.server, False, "completion/complete", params)


@pytest.mark.parametrize(
    ("check", "refused"), [(_OfGroupOne(), True), (Unrestricted(), False)], ids=["view", "open"]
)
def test_a_completion_is_refused_where_a_check_reads_the_built_context(
    check: PermissionCheck, refused: bool
) -> None:
    world = _World()
    world.card(check)

    answer = _completed(world)

    assert ("error" in answer) is refused, answer
    assert world.asked == []


# ---------- names refused at registration ----------


def _listing_of(name: str) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: [],
        permissions=[Unrestricted()],
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter(name, "integer")), build=lambda: {}
        ),
    )


@pytest.mark.parametrize("name", ["page", "limit"])
def test_a_paging_name_is_refused_on_a_paged_tool_alone(name: str) -> None:
    server = make_server()

    with pytest.raises(ImproperlyConfigured, match=f"'rows'.*{name}"):
        server.register_tool(_listing_of(name), name="rows", description="d", paginate=True)
    server.register_tool(_listing_of(name), name="rows", description="d", paginate=False)


@pytest.mark.parametrize("name", ["page", "limit"])
def test_a_paging_name_is_refused_on_a_paged_binding_built_by_hand(name: str) -> None:
    server = make_server()

    with pytest.raises(ImproperlyConfigured, match=rf"'rows'.*\['{name}'\].*paginate=True"):
        server.tools.register(
            KernelToolBinding(name="rows", description="d", spec=_listing_of(name), paginate=True)
        )
    assert len(server.tools) == 0


def test_a_registered_seeds_name_is_refused() -> None:
    server = make_server(pool_seeds=DEFAULT_POOL_SEEDS.extend(tenant=lambda: 1))

    with pytest.raises(ImproperlyConfigured, match="'rows'.*tenant"):
        server.register_tool(_listing_of("tenant"), name="rows", description="d", paginate=True)


@pytest.mark.parametrize(
    "bound",
    [ServerArguments(values={"group": 1}), ServerArguments(withheld={"group"})],
    ids=["bound", "withheld"],
)
def test_a_name_the_server_answers_is_refused(bound: ServerArguments) -> None:
    world = _World()
    registry = SpecRegistry()
    registry.register("show", world.spec())

    with pytest.raises(ImproperlyConfigured, match="'show'.*context argument.*group"):
        world.tool(server_arguments=bound)
    with pytest.raises(ImproperlyConfigured, match="'show'.*context argument.*group"):
        world.server.register_tools(registry, overrides={"show": {"server_arguments": bound}})
    with pytest.raises(ImproperlyConfigured, match="'show'.*context argument.*group"):
        world.server.tools.register(
            KernelToolBinding(
                name="show", description="d", spec=world.spec(), server_arguments=bound
            )
        )
    assert len(world.server.tools) == 0


def test_a_name_the_server_answers_is_refused_saying_where_it_is_named() -> None:
    world = _World()

    with pytest.raises(ImproperlyConfigured, match="named in server_arguments: leave them out"):
        world.tool(server_arguments=ServerArguments(values={"group": 1}))


class _Group(TypedDict):
    group: int


def _always_group_two() -> _Group:
    return {"group": 2}


def _the_view(*, view: Any) -> Any:
    return view.kwargs


def test_a_context_argument_a_provider_also_names_stays_the_readers() -> None:
    server = make_server()
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_the_view,
            kwargs=_always_group_two,
            permissions=[Unrestricted()],
            context_arguments=ContextArguments(
                parameters=Parameters.of(Parameter("group", "integer", required=True)),
                build=lambda *, arguments: {"view": SimpleNamespace(kwargs=dict(arguments))},
            ),
        ),
        name="groups",
        uri_template="groups://{group}",
    )

    answer = rpc(server, False, "resources/read", {"uri": "groups://1"})

    assert json.loads(answer["result"]["contents"][0]["text"]) == {"group": 1}


def test_an_inactive_caller_leaving_one_out_is_refused() -> None:
    world = _World()
    world.tool()
    user = get_user_model()(username="gone", is_active=False)

    with pytest.raises(PrincipalUnavailable):
        world.server.call_tool("show", {}, user=user)


# ---------- a seed whose resolver reads the built view ----------


def _scope_of(*, view: Any) -> Any:
    return view.kwargs["group"]


def _stand_in(_request: Any, _token: Any) -> dict[str, Any]:
    return {"view": SimpleNamespace(kwargs={})}


_SEEDED = pytest.mark.parametrize(
    "base", [None, _stand_in], ids=["no_view", "a_view_from_the_servers_base"]
)
_ANSWERED = Affordance(code="closed", reason="Closed.", when=lambda *, user: user is not None)
_OF_THE_SEED = Affordance(code="scope", reason="Not yours.", when=lambda *, scope: scope == 1)


def _seeded_world(base: Any, **overrides: Any) -> _World:
    seeds = DEFAULT_POOL_SEEDS.extend(scope=_scope_of)
    return _World(pool_seeds=seeds, call_context_base=base, **overrides)


@_SEEDED
@pytest.mark.parametrize("filtered", [False, True], ids=["unfiltered", "filtered"])
@pytest.mark.parametrize("per_caller", [False, True], ids=["shared", "per_caller"])
def test_a_seed_reading_the_built_view_fails_no_listing(
    base: Any, filtered: bool, per_caller: bool
) -> None:
    world = _seeded_world(
        base, filter_listings_by_permissions=filtered, per_caller_tool_schemas=per_caller
    )
    for name, checks in (("show", [_OfScopeOne()]), ("open", [Unrestricted()])):
        spec = world.spec(*checks, affordances=[_ANSWERED, _OF_THE_SEED])
        world.server.register_tool(spec, name=name, description="d")
    world.tool(_OfScopeOne(), name="kept", always_listed=True)
    world.server.register_tool(
        ServiceSpec(service=lambda: None, permissions=[Unrestricted()], atomic=False),
        name="plain",
        description="d",
    )

    hidden = {"show"} if filtered else set()

    assert set(_listed(world)) == {"show", "open", "kept", "plain"} - hidden
    assert world.server.unavailable_tools(user=None) == {}
    assert world.asked == []


class _CatchAll:
    """A condition object taking the rest of the pool by keyword."""

    def __call__(self, **pool: Any) -> bool:
        return pool["tenant"] == 1


def _by_subscript(**pool: Any) -> bool:
    return pool["tenant"] == 1


def _by_get(**pool: Any) -> bool:
    return pool.get("tenant") == 1


_TENANT_SEEDS = DEFAULT_POOL_SEEDS.extend(tenant=_scope_of)
_CATCH_ALLS = pytest.mark.parametrize(
    "when", [_by_subscript, _by_get, _CatchAll()], ids=["subscript", "get", "object"]
)


def _catch_all_world(when: Any, *beside: Affordance, **overrides: Any) -> _World:
    world = _World(pool_seeds=_TENANT_SEEDS, **overrides)
    gated = Affordance(code="tenant", reason="Not yours.", when=when)
    world.server.register_tool(
        world.spec(Unrestricted(), affordances=[gated, *beside]), name="show", description="d"
    )
    world.server.register_tool(
        ServiceSpec(service=lambda: None, permissions=[Unrestricted()], atomic=False),
        name="plain",
        description="d",
    )
    return world


@_CATCH_ALLS
@pytest.mark.parametrize("filtered", [False, True], ids=["unfiltered", "filtered"])
@pytest.mark.parametrize("per_caller", [False, True], ids=["shared", "per_caller"])
def test_a_catch_all_condition_fails_no_listing_and_hides_no_tool(
    when: Any, filtered: bool, per_caller: bool
) -> None:
    world = _catch_all_world(
        when, filter_listings_by_permissions=filtered, per_caller_tool_schemas=per_caller
    )
    in_process = world.server.list_tools(user=None)["tools"]
    in_process_async = async_to_sync(world.server.alist_tools)(user=None)["tools"]

    assert set(_listed(world)) == {"show", "plain"}
    assert {tool["name"] for tool in in_process} == {"show", "plain"}
    assert {tool["name"] for tool in in_process_async} == {"show", "plain"}
    assert world.server.unavailable_tools(user=None) == {}
    assert world.asked == []


@_CATCH_ALLS
@_ROUTES
def test_a_catch_all_condition_is_enforced_at_the_call(route: Route, when: Any) -> None:
    world = _catch_all_world(when)

    met = route(world, GROUP_AND_ROW)
    unmet = route(world, {"group": 2, "id": 7})

    assert met["structuredContent"] == {"row": 7}, met
    assert "Not yours." in json.dumps(unmet), unmet
    assert "structuredContent" not in unmet, unmet


@_CATCH_ALLS
def test_a_condition_beside_a_catch_all_still_hides_the_tool(when: Any) -> None:
    closed = Affordance(code="closed", reason="Closed.", when=lambda *, user: False)
    world = _catch_all_world(when, closed)

    assert set(_listed(world)) == {"plain"}
    assert world.server.unavailable_tools(user=None) == {"show": closed}
    assert world.asked == []


def _tenant_two() -> int:
    return 2


@_CATCH_ALLS
def test_a_catch_all_condition_is_still_asked_of_a_spec_without_context_arguments(
    when: Any,
) -> None:
    world = _World(pool_seeds=DEFAULT_POOL_SEEDS.extend(tenant=_tenant_two))
    gated = Affordance(code="tenant", reason="Not yours.", when=when)
    spec = ServiceSpec(service=lambda: None, permissions=[Unrestricted()], affordances=[gated])
    world.server.register_tool(spec, name="show", description="d")

    assert _listed(world) == {}
    assert world.server.unavailable_tools(user=None) == {"show": gated}


def test_a_condition_on_the_user_alone_still_hides_a_tool_with_context_arguments() -> None:
    world = _World()
    never = Affordance(code="closed", reason="Closed.", when=lambda *, user: False)
    world.server.register_tool(world.spec(affordances=[never]), name="show", description="d")

    assert _listed(world) == {}


@_SEEDED
@_ROUTES
def test_a_seed_reading_the_built_view_is_resolved_for_a_call_that_names_the_scope(
    route: Route, base: Any
) -> None:
    world = _seeded_world(base)
    spec = world.spec(_OfScopeOne(), affordances=[_OF_THE_SEED])
    world.server.register_tool(spec, name="show", description="d")

    assert route(world, GROUP_AND_ROW)["structuredContent"] == {"row": 7}
    assert _denied(route(world, {"group": 2, "id": 7}))
    missing = route(world, {"group": 1})
    assert "required" in missing["content"][0]["text"], missing


@_SEEDED
@pytest.mark.parametrize(
    ("check", "code"), [(_OfScopeOne(), -32006), (Unrestricted(), None)], ids=["seed", "open"]
)
def test_a_seed_reading_the_built_view_faults_no_completion(
    base: Any, check: PermissionCheck, code: int | None
) -> None:
    world = _seeded_world(base)
    world.card(check)

    assert _completed(world).get("error", {}).get("code") == code


# ---------- what reads the context after the run ----------


class _NamesTheGroup(Presenter):
    """Presents the group of the view the call ran under."""

    def present(self, value: Any) -> Any:
        raise NotImplementedError

    def output(self) -> Any:
        return None

    def presented(self, value: Any, context: PresentationContext | None) -> Any:
        assert context is not None
        return {**value, "group": context.call_context["view"].kwargs["group"]}


def _cut_to_group_one(binding: Any, payload: Any, call_context: Any) -> Any:
    """Keeps the row for a call whose own scope is group one."""
    view = call_context.get("view")
    kept = view is not None and view.kwargs.get("group") == 1
    return payload if kept else {**payload, "row": None}


@_SEEDED
@_ROUTES
@pytest.mark.parametrize(("group", "row"), [(1, 7), (2, None)], ids=["kept", "cut"])
def test_the_presenter_and_the_cut_read_the_callers_scope(
    route: Route, base: Any, group: int, row: int | None
) -> None:
    world = _World(call_context_base=base, result_cut=_cut_to_group_one)
    spec = world.spec(Unrestricted(), presenter=_NamesTheGroup())
    world.server.register_tool(spec, name="show", description="d")

    result = route(world, {"group": group, "id": 7})

    assert result["structuredContent"] == {"row": row, "group": group}, result


def test_a_tasks_cut_reads_the_callers_scope() -> None:
    world = _World(result_cut=_cut_to_group_one)
    world.tool(task_policy=TaskPolicy.REQUIRED)

    task_id = _sync(world, GROUP_AND_ROW)["taskId"]
    world.server.run_task(task_id)

    result = world.server.task_store.get(task_id).task.result
    assert result["structuredContent"] == {"row": 7}, result


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_resources_cut_reads_the_uris_scope(is_async: bool) -> None:
    world = _World(result_cut=_cut_to_group_one)
    world.card()

    read = rpc(world.server, is_async, "resources/read", {"uri": "cards://1/7"})["result"]

    assert json.loads(read["contents"][0]["text"]) == {"row": 7}, read
