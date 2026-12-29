from __future__ import annotations

import functools
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django_service_specs import (
    AdditionalInputRequired,
    DataclassValidator,
    InvalidArguments,
    Parameter,
    Parameters,
    PermissionCheck,
    Presenter,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.handle_tools_call_async import handle_tools_call_async
from django_spec_mcp.output import build_error_tool_result
from django_spec_mcp.protocol.types.tool_result import ToolResult
from tests.utils import call_context, make_server, tool_error

pytestmark = pytest.mark.django_db(transaction=True)

TOOL = "cards.list"
ROUTES = ["wire-sync", "wire-async", "call_tool", "acall_tool"]


@dataclass
class _Account:
    account: str = ""


class TenantGone(Exception):
    pass


class _Told:
    """A handler that keeps what it was handed."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    def __call__(self, exc: Exception, *, tool: str, arguments: Mapping[str, Any]) -> ToolResult:
        self.calls.append((tool, arguments))
        return build_error_tool_result(str(exc), error_type="tenant_gone")


class _RaisingCheck(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        raise TenantGone("check")


class _RaisingPresenter(Presenter):
    def output(self) -> Any:
        return None

    def present(self, value: Any, **kwargs: Any) -> Any:
        raise TenantGone("presenter")


def _raises(*, project: int, draw: int = 5) -> list[Any]:
    raise TenantGone("selector")


def _raises_late(*, project: int, draw: int = 5) -> Iterator[int]:
    yield project
    raise TenantGone("rows")


def _answers(*, project: int, draw: int = 5) -> list[Any]:
    return [project]


STAGES: dict[str, dict[str, Any]] = {
    "check": {"selector": _answers, "permissions": [_RaisingCheck()]},
    "selector": {"selector": _raises},
    "rows": {"selector": _raises_late},
    "presenter": {"selector": _answers, "presenter": _RaisingPresenter()},
}


def _server(handler: Any, *, raised: type[Exception] = TenantGone, **spec: Any) -> Any:
    """``TOOL``, with ``project`` bound to 7 and ``draw`` left to the caller."""
    server = make_server(exception_map={raised: handler})
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            reads=Parameters(
                [
                    Parameter("project", "integer", required=True),
                    Parameter("draw", "integer", required=False),
                ]
            ),
            **{"permissions": [Unrestricted()], **spec},
        ),
        name=TOOL,
        paginate=False,
        server_arguments=ServerArguments(values={"project": 7}),
    )
    return server


async def _call(route: str, server: Any, arguments: dict[str, Any]) -> Any:
    params = {"name": TOOL, "arguments": arguments}
    if route == "wire-sync":
        return await sync_to_async(handle_tools_call)(params, call_context(server))
    if route == "wire-async":
        return await handle_tools_call_async(params, call_context(server))
    if route == "acall_tool":
        return await server.acall_tool(TOOL, arguments, user=None)
    return (await sync_to_async(server.call_tool)(TOOL, arguments, user=None)).to_dict()


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(
    "sent", [{"draw": 3}, {"project": 99}, {}], ids=["its-own", "a-bound-name", "nothing"]
)
async def test_a_handler_is_handed_the_tool_and_what_the_caller_sent(
    route: str, stage: str, sent: dict[str, Any]
) -> None:
    """Wherever the call fails. The bound 7 and the default 5 are never in it."""
    told = _Told()
    out = await _call(route, _server(told, **STAGES[stage]), sent)
    assert tool_error(out) == {"type": "tenant_gone", "message": stage}
    assert told.calls == [(TOOL, sent)]


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
@pytest.mark.parametrize("route", ROUTES)
async def test_an_argument_the_call_refuses_is_still_there(route: str) -> None:
    told = _Told()
    server = _server(told, raised=InvalidArguments, selector=_answers)
    await _call(route, server, {"nobody": 1})
    assert told.calls == [(TOOL, {"nobody": 1})]


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
@pytest.mark.parametrize("route", ROUTES)
async def test_the_arguments_are_read_only(route: str) -> None:
    told = _Told()
    await _call(route, _server(told, selector=_raises), {"draw": 3})
    arguments: Any = told.calls[0][1]
    with pytest.raises(TypeError):
        arguments["draw"] = 4


def _logged(fn: Any) -> Any:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    return wrapper


class _DecoratedTold(_Told):
    __call__ = _logged(_Told.__call__)


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
@pytest.mark.parametrize("route", ROUTES)
async def test_an_instance_whose_call_is_decorated_is_handed_both(route: str) -> None:
    told = _DecoratedTold()
    await _call(route, _server(told, selector=_raises), {"draw": 3})
    assert told.calls == [(TOOL, {"draw": 3})]


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
def test_the_arguments_are_a_copy_of_the_in_process_caller_s() -> None:
    told = _Told()
    sent = {"draw": 3}
    _server(told, selector=_raises).call_tool(TOOL, sent, user=None)
    sent.clear()
    assert told.calls == [(TOOL, {"draw": 3})]


def _one_argument(exc: Exception) -> ToolResult:
    return build_error_tool_result(str(exc), error_type="one")


@functools.wraps(_Told.__call__)
def _wrapper_taking_one(exc: Exception) -> ToolResult:
    return _one_argument(exc)


def _catch_all(exc: Exception, **kwargs: Any) -> ToolResult:
    assert kwargs == {}
    return _one_argument(exc)


@pytest.mark.filterwarnings("ignore::django_spec_mcp.server.utils.UnboundedListWarning")
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("handler", [_one_argument, _wrapper_taking_one, _catch_all])
async def test_a_handler_that_declares_neither_is_handed_the_exception_alone(
    route: str, handler: Any
) -> None:
    out = await _call(route, _server(handler, selector=_raises), {"draw": 3})
    assert tool_error(out)["type"] == "one"


async def test_an_answer_the_caller_gave_is_one_of_its_arguments() -> None:
    """The second round of a call: what was asked for is what the caller sent too."""

    def place(*, data: _Account) -> None:
        if not data.account:
            raise AdditionalInputRequired("Which account?", schema={"account": {"type": "string"}})
        raise TenantGone(data.account)

    told = _Told()
    server = make_server(exception_map={TenantGone: told})
    server.register_tool(
        ServiceSpec(
            service=place, validator=DataclassValidator(_Account), permissions=[Unrestricted()]
        ),
        name=TOOL,
    )
    context = call_context(server, client_capabilities={"elicitation": {}})
    params: dict[str, Any] = {"name": TOOL, "arguments": {}}
    asked: Any = await handle_tools_call_async(params, context)
    (key,) = asked["inputRequests"]
    again = {
        **params,
        "requestState": asked["requestState"],
        "inputResponses": {key: {"action": "accept", "content": {"account": "a-1"}}},
    }
    await handle_tools_call_async(again, context)
    assert told.calls == [(TOOL, {"account": "a-1"})]
