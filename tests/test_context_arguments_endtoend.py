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
    AdditionalInputRequired,
    ContextArguments,
    NotPermitted,
    Parameter,
    Parameters,
    PermissionCheck,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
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
            for name in ("filter_listings_by_permissions",)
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


def _wire(world: _World, arguments: dict[str, Any], *, is_async: bool, **meta: Any) -> Any:
    answer = rpc(
        world.server, is_async, "tools/call", {"name": "show", "arguments": arguments}, **meta
    )
    return answer.get("result", answer.get("error"))


def _sync(world: _World, arguments: dict[str, Any]) -> Any:
    return _wire(world, arguments, is_async=False)


def _async(world: _World, arguments: dict[str, Any]) -> Any:
    return _wire(world, arguments, is_async=True)


def _streamed(world: _World, arguments: dict[str, Any]) -> Any:
    return _wire(world, arguments, is_async=True, progressToken="p")


def _in_process(world: _World, arguments: dict[str, Any]) -> Any:
    try:
        return world.server.call_tool("show", arguments, user=None).to_dict()
    except NotPermitted:
        return {"code": -32006, "message": "Insufficient permission"}


def _in_process_async(world: _World, arguments: dict[str, Any]) -> Any:
    answer: Any = async_to_sync(world.server.acall_tool)("show", arguments, user=None)
    return answer if isinstance(answer, dict) else answer.to_dict()


Route = Callable[[_World, dict[str, Any]], Any]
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


@pytest.mark.parametrize(
    ("check", "denied"),
    [
        (_IndexesArguments(), False),
        (_Faulty(), True),
        (_RaisesOnArguments(NotPermitted()), True),
        (_RaisesOnArguments(PermissionDenied()), True),
        (_RaisesOnArguments(RuntimeError()), False),
    ],
    ids=["cannot_answer", "faulty", "not_permitted", "permission_denied", "other"],
)
def test_only_a_check_waiting_for_the_arguments_leaves_the_caller_unrefused(
    check: PermissionCheck, denied: bool
) -> None:
    world = _World()
    world.tool(check)

    assert _denied(_sync(world, {"group": 1})) is denied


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


@pytest.mark.parametrize("route", _WIRE, ids=["sync", "async", "streamed"])
def test_a_gated_tool_answers_the_same_with_and_without_them(route: Route) -> None:
    world = _World(tool_gate=lambda *, binding, call_context: False)
    world.tool()

    sent, missing = route(world, GROUP_AND_ROW), route(world, {})

    assert sent == missing
    assert sent["code"] == -32602
    assert world.asked == []


# ---------- what is listed ----------


def _listed(world: _World) -> dict[str, Any]:
    tools = rpc(world.server, False, "tools/list", {})["result"]["tools"]
    return {tool["name"]: tool["inputSchema"] for tool in tools}


def test_the_listing_requires_them_and_asks_no_build() -> None:
    world = _World()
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
    # A refusal that is no denial is admitted, then raised again by the run.
    assert len(world.asked) == 2


# ---------- a resource names its scope in the URI ----------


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


@pytest.mark.parametrize(
    ("check", "refused"), [(_OfGroupOne(), True), (Unrestricted(), False)], ids=["view", "open"]
)
def test_a_completion_is_refused_where_a_check_reads_the_built_context(
    check: PermissionCheck, refused: bool
) -> None:
    world = _World()
    world.card(check)
    params = {
        "ref": {"type": "ref/resource", "uri": "cards://{group}/{id}"},
        "argument": {"name": "id", "value": ""},
    }

    answer = rpc(world.server, False, "completion/complete", params)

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


def test_an_inactive_caller_leaving_one_out_is_refused() -> None:
    world = _World()
    world.tool()
    user = get_user_model()(username="gone", is_active=False)

    with pytest.raises(PrincipalUnavailable):
        world.server.call_tool("show", {}, user=user)
