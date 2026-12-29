from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django_service_specs import (
    AdditionalInputRequired,
    DataclassValidator,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.handlers.handle_tasks_update import handle_tasks_update
from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.handle_tools_call_async import handle_tools_call_async
from django_spec_mcp.output import build_error_tool_result
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.types.task_status import TaskStatus
from tests.tasks.conftest import RecordingExecutor, context

TOOL = "cards.draw"
BOUND = ServerArguments(values={"project": 7})

pytestmark = pytest.mark.django_db(transaction=True)


@dataclass
class _Card:
    project: int = 0
    draw: int = 5
    account: str = ""


class TenantGone(Exception):
    pass


def _raises(*, data: _Card) -> None:
    raise TenantGone("gone")


def _asks_then_raises(*, data: _Card) -> None:
    if not data.account:
        raise AdditionalInputRequired("Which account?", schema={"account": {"type": "string"}})
    raise TenantGone("gone")


class _World:
    """A task-only tool whose handler keeps what it was handed."""

    def __init__(self, service: Any = _raises, server_arguments: Any = BOUND) -> None:
        self.told: list[tuple[str, Mapping[str, Any]]] = []
        self.store = InMemoryTaskStore()
        self.server = MCPServer(
            name="t",
            auth_backend=AllowAnyBackend(),
            task_store=self.store,
            task_executor=RecordingExecutor(self.store),
            exception_map={TenantGone: self._gone},
        )
        self.server.register_tool(
            ServiceSpec(
                service=service,
                validator=DataclassValidator(_Card),
                permissions=[Unrestricted()],
                atomic=False,
            ),
            name=TOOL,
            description="d",
            server_arguments=server_arguments,
            task_policy=TaskPolicy.OPTIONAL,
        )

    def _gone(self, exc: Exception, *, tool: str, arguments: Mapping[str, Any]) -> ToolResult:
        self.told.append((tool, dict(arguments)))
        return build_error_tool_result(str(exc), error_type="gone")

    def context(self, *, declares: bool = True) -> Any:
        declared = context(self.server, declares=declares).client_capabilities
        capabilities = {**declared, "elicitation": {}}
        return replace(context(self.server), client_capabilities=capabilities)

    def queue(self, sent: dict[str, Any]) -> str:
        out: Any = handle_tools_call({"name": TOOL, "arguments": sent}, self.context())
        assert out["resultType"] == "task", out
        return str(out["taskId"])


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("sent", [{"draw": 3}, {"project": 99}, {}])
async def test_the_worker_hands_over_what_the_caller_sent(
    is_async: bool, sent: dict[str, Any]
) -> None:
    """The record's own ``arguments`` hold the bound 7, which is what the worker replays."""
    world = _World()
    if is_async:
        params = {"name": TOOL, "arguments": sent}
        out: Any = await handle_tools_call_async(params, world.context())
        task_id = out["taskId"]
    else:
        task_id = await sync_to_async(world.queue)(sent)
    assert world.store.get(task_id).arguments["project"] == 7
    await sync_to_async(world.server.run_task)(task_id)
    assert world.told == [(TOOL, sent)]


def test_a_tool_that_binds_nothing_keeps_one_copy_of_its_arguments() -> None:
    world = _World(server_arguments=None)
    task_id = world.queue({"draw": 3})
    assert world.store.get(task_id).sent_arguments is None
    world.server.run_task(task_id)
    assert world.told == [(TOOL, {"draw": 3})]


def test_a_record_without_what_was_sent_holds_back_the_bound_names() -> None:
    """One queued before the field existed: the bound 7 may not be told from the caller's."""
    world = _World()
    task_id = world.queue({"project": 99, "draw": 3})
    world.store.save(replace(world.store.get(task_id), sent_arguments=None))
    world.server.run_task(task_id)
    assert world.told == [(TOOL, {"draw": 3})]


@pytest.mark.parametrize("server_arguments", [BOUND, None], ids=["bound", "unbound"])
def test_an_answer_that_resumes_the_task_is_one_of_its_arguments(server_arguments: Any) -> None:
    world = _World(_asks_then_raises, server_arguments)
    task_id = world.queue({"draw": 3})
    world.server.run_task(task_id)
    record = world.store.get(task_id)
    assert record.status is TaskStatus.INPUT_REQUIRED, record
    (key,) = record.task.input_requests
    answer = {key: {"action": "accept", "content": {"account": "a-1"}}}
    assert handle_tasks_update({"taskId": task_id, "inputResponses": answer}, world.context()) == {}
    world.server.run_task(task_id)
    assert world.told == [(TOOL, {"draw": 3, "account": "a-1"})]


@pytest.mark.parametrize("server_arguments", [BOUND, None], ids=["bound", "unbound"])
def test_an_answer_that_makes_the_call_a_task_is_one_of_its_arguments(
    server_arguments: Any,
) -> None:
    """Asked inline, answered by a request that declares the tasks extension."""
    world = _World(_asks_then_raises, server_arguments)
    params: dict[str, Any] = {"name": TOOL, "arguments": {"draw": 3}}
    asked: Any = handle_tools_call(params, world.context(declares=False))
    (key,) = asked["inputRequests"]
    again = {
        **params,
        "requestState": asked["requestState"],
        "inputResponses": {key: {"action": "accept", "content": {"account": "a-1"}}},
    }
    out: Any = handle_tools_call(again, world.context())
    assert out["resultType"] == "task", out
    world.server.run_task(out["taskId"])
    assert world.told == [(TOOL, {"draw": 3, "account": "a-1"})]
