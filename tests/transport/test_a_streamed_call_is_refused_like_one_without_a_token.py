from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import AsyncClient, override_settings
from django_service_specs import (
    ContextArguments,
    Parameter,
    Parameters,
    PermissionCheck,
    ServiceSpec,
)

from django_spec_mcp import TaskPolicy
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import make_server

pytestmark = pytest.mark.django_db(transaction=True)

_MODERN = "2026-07-28"
_ANSWER = {ELICITATION_KEY: {"action": "accept", "content": {"ok": True}}}
_CALLERS = pytest.mark.parametrize(
    ("admits", "scopes", "hidden"),
    [(True, None, False), (False, None, False), (True, "jobs:run", False), (True, None, True)],
    ids=["admitted", "refused", "scopeless", "hidden"],
)


class _World:
    """A server with one tool, and every check, ``build`` and service run it asked."""

    def __init__(
        self,
        *,
        admits: bool = True,
        hidden: bool = False,
        policy: TaskPolicy = TaskPolicy.FORBIDDEN,
        stores: bool = True,
        executes: bool = True,
        scopes: str | None = None,
    ) -> None:
        self.asked: list[str] = []
        store = InMemoryTaskStore()
        world = self

        class Check(PermissionCheck):
            def has_permission(self, principal: Any, spec: Any, *, view: Any) -> bool:
                world.asked.append("check")
                return admits

        def build(*, arguments: Any) -> dict[str, Any]:
            self.asked.append("build")
            return {"view": SimpleNamespace(kwargs=dict(arguments))}

        self.server = make_server(
            task_store=store if stores else None,
            task_executor=RecordingExecutor(store) if executes else None,
            config=build_mcp_config(sessions_enabled=False),
            tool_gate=lambda binding, call_context: not hidden,
        )
        self.server.register_tool(
            ServiceSpec(
                service=self.run,
                permissions=[Check()],
                context_arguments=ContextArguments(
                    parameters=Parameters.of(Parameter("id", "integer")), build=build
                ),
                atomic=False,
            ),
            name="job",
            description="Run a job.",
            task_policy=policy,
            scopes=scopes,
        )

    def run(self) -> str:
        self.asked.append("service")
        return "ran"

    async def call(
        self, *, streamed: bool, tasks: bool = False, era: str = _MODERN, **sent: Any
    ) -> tuple[int, Any, Any]:
        """The status, the type and challenge headers, and the message of one call."""
        self.asked.clear()
        capabilities = {"extensions": {TASKS_EXTENSION_ID: {}}} if tasks else {}
        headers = {"Mcp-Protocol-Version": era}
        meta: dict[str, Any] = {"progressToken": "p"} if streamed else {}
        if era == _MODERN:
            headers |= {"Mcp-Method": "tools/call", "Mcp-Name": "job"}
            meta["io.modelcontextprotocol/protocolVersion"] = era
            meta["io.modelcontextprotocol/clientCapabilities"] = capabilities
        params = {"name": "job", "arguments": {"id": 1}, **sent, "_meta": meta}
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        with override_settings(ROOT_URLCONF=urlconf_for(self.server, is_async=True)):
            response: Any = await AsyncClient().post(
                "/mcp/", data=json.dumps(body), content_type="application/json", headers=headers
            )
            text = (
                b"".join([chunk async for chunk in response]).decode()
                if response.streaming
                else "data: " + response.content.decode()
            )
        frames = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
        sent_as = (response["Content-Type"], response.get("WWW-Authenticate"))
        return response.status_code, sent_as, json.loads(frames[-1])

    async def both(self, **sent: Any) -> tuple[int, Any]:
        """The answer the call gets with a token and without one, with nothing asked for either."""
        streamed, asked = await self.call(streamed=True, **sent), list(self.asked)
        plain = await self.call(streamed=False, **sent)

        assert streamed == plain
        assert asked == self.asked == []
        return plain[0], plain[2]["error"]


@pytest.mark.parametrize("answered", [{}, {"inputResponses": _ANSWER}], ids=["plain", "answered"])
@pytest.mark.parametrize("arguments", [[1], "x", 0, False], ids=["list", "text", "zero", "false"])
@_CALLERS
async def test_arguments_that_are_no_object_are_refused_before_any_check(
    admits: bool, scopes: str | None, hidden: bool, arguments: Any, answered: dict[str, Any]
) -> None:
    world = _World(admits=admits, scopes=scopes, hidden=hidden)

    status, error = await world.both(arguments=arguments, **answered)

    said = "Unknown tool: 'job'" if hidden else "'arguments' must be an object"
    assert (status, error) == (200, {"code": -32602, "message": said})


@_CALLERS
async def test_a_client_without_tasks_is_refused_a_task_only_tool_before_any_check(
    admits: bool, scopes: str | None, hidden: bool
) -> None:
    world = _World(admits=admits, scopes=scopes, hidden=hidden, policy=TaskPolicy.REQUIRED)

    status, error = await world.both()

    assert (status, error["code"]) == ((200, -32602) if hidden else (400, -32021))


@pytest.mark.parametrize(
    ("stores", "executes"),
    [(False, False), (True, False), (False, True)],
    ids=["neither", "store_only", "executor_only"],
)
@pytest.mark.parametrize("tasks", [True, False], ids=["declared", "undeclared"])
@_CALLERS
async def test_a_server_without_tasks_refuses_a_task_only_tool_before_any_check(
    admits: bool, scopes: str | None, hidden: bool, tasks: bool, stores: bool, executes: bool
) -> None:
    world = _World(
        admits=admits,
        scopes=scopes,
        hidden=hidden,
        policy=TaskPolicy.REQUIRED,
        stores=stores,
        executes=executes,
    )

    status, error = await world.both(tasks=tasks)

    assert (status, error["code"]) == (200, -32602 if hidden else -32603)


@pytest.mark.parametrize(
    ("sent", "code"), [({"arguments": [1]}, -32602), ({}, -32021)], ids=["arguments", "tasks"]
)
async def test_a_legacy_client_gets_both_answers_too(sent: dict[str, Any], code: int) -> None:
    world = _World(policy=TaskPolicy.REQUIRED)

    status, error = await world.both(era="2025-11-25", **sent)

    assert (status, error["code"]) == (200, code)


@pytest.mark.parametrize("policy", [TaskPolicy.OPTIONAL, TaskPolicy.REQUIRED])
async def test_a_call_that_can_run_is_still_admitted_before_it_streams(policy: TaskPolicy) -> None:
    world = _World(admits=False, policy=policy)

    status, _, message = await world.call(streamed=True, tasks=True)

    assert (status, message["error"]["code"]) == (403, -32006)
    assert world.asked == ["build", "check"]
