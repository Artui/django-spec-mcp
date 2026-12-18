from __future__ import annotations

import json
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import AsyncClient, Client, override_settings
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
    ServiceError,
    ServiceSpec,
    SpecRegistry,
    Unrestricted,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import MODERN, RefusingRateLimit, make_server, rpc

pytestmark = pytest.mark.django_db(transaction=True)

DENIED_GROUP = {"group": 2, "id": 7}


def _setting(on: bool) -> Any:
    return override_settings(SPEC_MCP={**settings.SPEC_MCP, "DENIALS_AS_TOOL_ERRORS": on})


def _scope(*, arguments: Any) -> dict[str, Any]:
    if arguments["group"] == 2:
        raise PermissionDenied("Writes are off")
    return {"view": SimpleNamespace(kwargs=dict(arguments))}


def _row_of(*, view: Any) -> dict[str, Any]:
    return {"row": view.kwargs["id"]}


def _show(*, row: int) -> dict[str, int]:
    return {"row": row}


def _closed() -> None:
    raise NotPermitted("Closed for the day")


def _read_only() -> None:
    raise PermissionDenied("Read only")


def _bare() -> None:
    raise PermissionDenied()


def _closed_ledger() -> None:
    raise ServiceError("The ledger is closed")


class _Counting:
    """An ``MCPRateLimit`` that lets every call through, counting the calls it was asked about."""

    def __init__(self) -> None:
        self.consumed: int = 0

    def consume(self, request: Any, token: Any) -> int | None:
        self.consumed += 1
        return None


class _NotYours(PermissionCheck):
    message = "Not your row"

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return True

    def has_object_permission(self, principal: Any, spec: Any, target: Any) -> bool:
        return False


class _StaffOnly(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        raise PermissionDenied("Staff only")


class _Nobody(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


def _confirmed(*, row: int, confirmed: bool = False) -> dict[str, int]:
    if not confirmed:
        raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
    return {"row": row}


def _scoped(service: Callable[..., Any] = _show, **fields: Any) -> ServiceSpec:
    return ServiceSpec(
        service=service,
        kwargs=_row_of,
        permissions=[Unrestricted()],
        context_arguments=ContextArguments(
            parameters=Parameters.of(
                Parameter("group", "integer", required=True),
                Parameter("id", "integer", required=True),
            ),
            build=_scope,
        ),
        atomic=False,
        **fields,
    )


def _plain(service: Callable[[], None], **fields: Any) -> ServiceSpec:
    return ServiceSpec(service=service, permissions=[Unrestricted()], **fields)


def _server(*, on: bool = True, **knobs: Any) -> MCPServer:
    """Tools refused after the scopes check, built under the setting as a project builds it."""
    store = InMemoryTaskStore()
    with _setting(on):
        server = make_server(task_store=store, task_executor=RecordingExecutor(store))
    server.register_tool(_scoped(), name="show", description="d", **knobs)
    server.register_tool(_scoped(), name="queued", description="d", task_policy=TaskPolicy.REQUIRED)
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=lambda: {"row": 1}, permissions=[_NotYours()]
        ),
        name="target",
        description="d",
    )
    server.register_tool(
        _plain(lambda: None, preconditions=[_closed]), name="precondition", description="d"
    )
    server.register_tool(_plain(_read_only), name="raised", description="d")
    server.register_tool(_plain(_bare), name="bare", description="d")
    server.register_tool(
        ServiceSpec(service=lambda: None, permissions=[_StaffOnly()]), name="check", description="d"
    )
    server.register_tool(_plain(_closed_ledger), name="ledger", description="d")
    return server


async def _read(pending: Any) -> tuple[Any, Any]:
    response = await pending
    if not response.streaming:
        return response, response.json()
    message: Any = None
    async for chunk in response.streaming_content:
        for line in chunk.decode().splitlines():
            if line.startswith("data: "):
                message = json.loads(line[len("data: ") :])
    return response, message


def _exchange(
    server: MCPServer, method: str, params: dict[str, Any], *, is_async: bool, name: str
) -> tuple[Any, Any]:
    """The HTTP response a modern request gets, and the JSON-RPC message it carries."""
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientCapabilities": {
            "extensions": {TASKS_EXTENSION_ID: {}},
            "elicitation": {},
        },
        **params.get("_meta", {}),
    }
    sent = {**params, "_meta": meta}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": sent})
    headers = {"Mcp-Protocol-Version": MODERN, "Mcp-Method": method, "Mcp-Name": name}
    client: Any = AsyncClient() if is_async else Client()
    with override_settings(ROOT_URLCONF=urlconf_for(server, is_async=is_async)):
        pending = client.post("/mcp/", data=body, content_type="application/json", headers=headers)
        if not is_async:
            return pending, pending.json()
        return async_to_sync(_read)(pending)


def _post(
    server: MCPServer, name: str, arguments: dict[str, Any], *, is_async: bool, **sent: Any
) -> tuple[Any, Any]:
    params = {"name": name, "arguments": arguments, "_meta": sent.pop("meta", {}), **sent}
    return _exchange(server, "tools/call", params, is_async=is_async, name=name)


def _sync(server: MCPServer, name: str, arguments: dict[str, Any], **sent: Any) -> Any:
    response, message = _post(server, name, arguments, is_async=False, **sent)
    return _ok(response, message)


def _async(server: MCPServer, name: str, arguments: dict[str, Any], **sent: Any) -> Any:
    response, message = _post(server, name, arguments, is_async=True, **sent)
    return _ok(response, message)


def _streamed(server: MCPServer, name: str, arguments: dict[str, Any], **sent: Any) -> Any:
    meta = {"progressToken": "p"}
    response, message = _post(server, name, arguments, is_async=True, meta=meta, **sent)
    return _ok(response, message)


def _ok(response: Any, message: Any) -> Any:
    assert response.status_code == 200, (response.status_code, message)
    return message.get("result", message.get("error"))


def _in_process(server: MCPServer, name: str, arguments: dict[str, Any]) -> Any:
    return server.call_tool(name, arguments, user=None).to_dict()


def _in_process_async(server: MCPServer, name: str, arguments: dict[str, Any]) -> Any:
    answer: Any = async_to_sync(server.acall_tool)(name, arguments, user=None)
    return answer if isinstance(answer, dict) else answer.to_dict()


Route = Callable[..., Any]
_WIRE: list[Route] = [_sync, _async, _streamed]
_ROUTES = pytest.mark.parametrize(
    "route", [*_WIRE, _in_process, _in_process_async], ids=lambda route: route.__name__.strip("_")
)
_ON_THE_WIRE = pytest.mark.parametrize("route", _WIRE, ids=lambda route: route.__name__.strip("_"))


def _denied_with(answer: Any) -> str:
    assert answer.get("isError") is True, answer
    error = json.loads(answer["content"][0]["text"])["error"]
    assert error["type"] == "permission_denied", error
    assert set(error) == {"type", "message"}, error
    return error["message"]


# ---------- the option on: a denial is the tool's result ----------


@_ROUTES
def test_a_denial_raised_in_build_is_a_tool_error_with_its_message(route: Route) -> None:
    assert _denied_with(route(_server(), "show", DENIED_GROUP)) == "Writes are off"


@_ON_THE_WIRE
def test_a_denial_an_answer_leads_to_is_a_tool_error(route: Route) -> None:
    answer = {ELICITATION_KEY: {"action": "accept", "content": {"group": 2}}}

    result = route(_server(), "show", {"group": 1, "id": 7}, inputResponses=answer)

    assert _denied_with(result) == "Writes are off"


@_ROUTES
@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("target", "Not your row"),
        ("precondition", "Closed for the day"),
        ("raised", "Read only"),
        ("bare", "Insufficient permission"),
        ("check", "Staff only"),
    ],
)
def test_every_denial_after_the_scopes_check_is_a_tool_error(
    route: Route, name: str, message: str
) -> None:
    assert _denied_with(route(_server(), name, {})) == message


@_ROUTES
def test_a_service_error_stays_a_service_error_with_the_option_on(route: Route) -> None:
    result = route(_server(), "ledger", {})

    assert result["isError"] is True, result
    error = json.loads(result["content"][0]["text"])["error"]
    assert error == {"type": "service_error", "message": "The ledger is closed"}


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_task_denied_at_its_admission_is_a_tool_error_and_no_task(is_async: bool) -> None:
    server = _server()

    result = (_async if is_async else _sync)(server, "queued", DENIED_GROUP)

    assert _denied_with(result) == "Writes are off"
    assert "taskId" not in result, result


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_an_answered_task_a_denial_follows_completes_with_the_tool_error(is_async: bool) -> None:
    server = _server()
    server.register_tool(
        _scoped(_confirmed, reads=Parameters.of(Parameter("confirmed", "boolean"))),
        name="asking",
        description="d",
        task_policy=TaskPolicy.REQUIRED,
    )
    task_id = (_async if is_async else _sync)(server, "asking", {"group": 1, "id": 7})["taskId"]
    server.run_task(task_id)
    _, got = _exchange(server, "tasks/get", {"taskId": task_id}, is_async=is_async, name=task_id)
    ((key, _request),) = got["result"]["inputRequests"].items()

    answer = {"action": "accept", "content": {"confirmed": True, "group": 2}}
    updated = rpc(
        server, is_async, "tasks/update", {"taskId": task_id, "inputResponses": {key: answer}}
    )

    assert "error" not in updated, updated
    assert _denied_with(server.task_store.get(task_id).task.result) == "Writes are off"


def test_a_task_its_worker_is_denied_completes_with_the_tool_error() -> None:
    server = _server()
    server.register_tool(
        _plain(_read_only), name="later", description="d", task_policy=TaskPolicy.REQUIRED
    )
    task_id = _sync(server, "later", {})["taskId"]

    server.run_task(task_id)

    assert _denied_with(server.task_store.get(task_id).task.result) == "Read only"


@pytest.mark.parametrize("route", [_sync, _async], ids=["sync", "async"])
def test_a_denial_answered_as_a_tool_error_is_not_charged(route: Route) -> None:
    limit = RefusingRateLimit()

    result = route(_server(rate_limits=[limit]), "show", DENIED_GROUP)

    assert _denied_with(result) == "Writes are off"
    assert limit.consumed == 0


def test_a_target_check_denial_answered_as_a_tool_error_is_charged_once() -> None:
    limit = _Counting()
    server = _server()
    server.register_tool(
        server.tools.get("target").spec, name="counted", description="d", rate_limits=[limit]
    )

    result = _sync(server, "counted", {})

    assert _denied_with(result) == "Not your row"
    assert limit.consumed == 1


# ---------- the setting and the tool's own keyword ----------


@_ROUTES
def test_a_tool_opts_in_on_a_server_that_does_not(route: Route) -> None:
    server = _server(on=False, denials_as_tool_errors=True)

    assert _denied_with(route(server, "show", DENIED_GROUP)) == "Writes are off"


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_tool_opts_out_on_a_server_that_opts_in(is_async: bool) -> None:
    server = _server(denials_as_tool_errors=False)

    response, message = _post(server, "show", DENIED_GROUP, is_async=is_async)

    assert response.status_code == 403, message
    assert message["error"] == {"code": -32006, "message": "Insufficient permission"}
    assert "WWW-Authenticate" not in response


def test_a_tool_registered_from_a_registry_takes_the_keyword_from_its_overrides() -> None:
    with _setting(False):
        server = make_server()
    registry = SpecRegistry()
    registry.register("show", _scoped())

    server.register_tools(registry, overrides={"show": {"denials_as_tool_errors": True}})

    assert _denied_with(_sync(server, "show", DENIED_GROUP)) == "Writes are off"


@_ROUTES
def test_with_the_option_off_a_denial_still_ends_the_attempt(route: Route) -> None:
    server = _server(on=False)

    if route is _in_process:
        with pytest.raises(PermissionDenied):
            route(server, "raised", {})
        with pytest.raises(NotPermitted):
            route(server, "show", DENIED_GROUP)
        return
    if route in _WIRE:
        response, message = _post(
            server, "show", DENIED_GROUP, is_async=route is not _sync, **_meta_of(route)
        )
        assert response.status_code == 403, message
        assert "WWW-Authenticate" not in response
        answer = message["error"]
    else:
        answer = route(server, "show", DENIED_GROUP)
    assert answer == {"code": -32006, "message": "Insufficient permission"}


def test_a_denial_raised_after_the_stream_opens_is_the_403_error_in_the_stream(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR):
        response, message = _post(
            _server(on=False), "raised", {}, is_async=True, meta={"progressToken": "p"}
        )

    assert response.status_code == 200, message
    assert message["error"] == {"code": -32006, "message": "Insufficient permission"}
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


def _meta_of(route: Route) -> dict[str, Any]:
    return {"meta": {"progressToken": "p"}} if route is _streamed else {}


def test_build_mcp_config_carries_the_option_to_the_server() -> None:
    with _setting(False):
        server = make_server(config=build_mcp_config(denials_as_tool_errors=True))
    server.register_tool(_scoped(), name="show", description="d")

    assert _denied_with(_sync(server, "show", DENIED_GROUP)) == "Writes are off"


# ---------- what keeps -32006 with the option on ----------


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("streamed", [False, True], ids=["plain", "streamed"])
def test_a_token_missing_a_declared_scope_is_still_a_403_with_its_challenge(
    is_async: bool, streamed: bool
) -> None:
    server = _server(scopes="invoices:write")
    sent = {"meta": {"progressToken": "p"}} if streamed else {}

    response, message = _post(server, "show", DENIED_GROUP, is_async=is_async, **sent)

    assert response.status_code == 403, message
    assert message["error"]["code"] == -32006
    assert message["error"]["data"] == {"requiredScopes": ["invoices:write"]}
    challenge = response["WWW-Authenticate"]
    assert 'error="insufficient_scope"' in challenge
    assert 'scope="invoices:write"' in challenge


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_resource_read_a_target_check_refuses_is_still_a_403(is_async: bool) -> None:
    server = _server()
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=lambda: {"row": 1}, permissions=[_NotYours()]
        ),
        name="card",
        uri_template="cards://one",
    )

    answer = rpc(server, is_async, "resources/read", {"uri": "cards://one"})

    assert answer["error"] == {"code": -32006, "message": "Insufficient permission"}


def test_a_refused_prompt_is_still_a_403() -> None:
    server = _server()
    server.register_prompt(name="p", render=lambda: "x", permissions=[_Nobody()])

    params = {"name": "p", "arguments": {}}

    response, answer = _exchange(server, "prompts/get", params, is_async=False, name="p")

    assert response.status_code == 403, answer
    assert answer["error"]["code"] == -32006, answer
    assert "WWW-Authenticate" not in response


def test_a_refused_completion_is_still_a_403() -> None:
    server = _server()
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_show,
            reads=Parameters.of(Parameter("row", "integer")),
            permissions=[_Nobody()],
        ),
        name="card",
        uri_template="cards://{row}",
        completions={"row": lambda: ["7"]},
    )
    params = {
        "ref": {"type": "ref/resource", "uri": "cards://{row}"},
        "argument": {"name": "row", "value": ""},
    }

    answer = rpc(server, False, "completion/complete", params)

    assert answer["error"]["code"] == -32006, answer


def test_a_deactivated_principal_is_still_refused() -> None:
    server = _server()
    gone = get_user_model().objects.create_user(username="gone", is_active=False)

    with pytest.raises(PrincipalUnavailable):
        server.call_tool("show", {"group": 1, "id": 7}, user=gone)
    answer: Any = async_to_sync(server.acall_tool)("show", {"group": 1, "id": 7}, user=gone)
    assert answer.to_dict() == {"code": -32006, "message": "Insufficient permission"}
