from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import pytest
from django_service_specs import DataclassValidator, PermissionCheck, ServiceSpec

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.transport import preflight_in_time
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from tests.tasks.conftest import RecordingExecutor
from tests.utils import make_server, rpc

pytestmark = pytest.mark.django_db(transaction=True)

_ANSWER = {ELICITATION_KEY: {"action": "accept", "content": {"ok": True}}}
_VIEWS = pytest.mark.parametrize("meta", [{"progressToken": "p"}, {}], ids=["streamed", "async"])


@dataclass
class _Input:
    ok: bool = False


class _Slow(PermissionCheck):
    """Admits every caller after ``seconds``."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def has_permission(self, principal: Any, spec: Any) -> bool:
        time.sleep(self.seconds)
        return True


class _World:
    """A server whose one tool is checked and run slowly, and how often it ran."""

    def __init__(
        self, *, limit: float, check: float, service: float = 0, gate: Any = None, **tool: Any
    ) -> None:
        self.ran = 0
        self.seconds = service
        store = InMemoryTaskStore()
        self.server: MCPServer = make_server(
            config=build_mcp_config(dispatch_timeout=limit),
            tool_gate=gate,
            task_store=store,
            task_executor=RecordingExecutor(store),
        )
        self.server.register_tool(
            ServiceSpec(
                service=self.run,
                validator=DataclassValidator(_Input),
                permissions=[_Slow(check)],
                atomic=False,
            ),
            name="slow",
            description="d",
            **tool,
        )

    def run(self, *, data: _Input) -> dict[str, bool]:
        self.ran += 1
        time.sleep(self.seconds)
        return {"ok": data.ok}

    def call(self, meta: dict[str, Any], **sent: Any) -> Any:
        return rpc(
            self.server, True, "tools/call", {"name": "slow", "arguments": {}, **sent}, **meta
        )


def _timed_out(message: Any) -> bool:
    return '"type": "timeout"' in message["result"].get("content", [{"text": ""}])[0]["text"]


@pytest.mark.parametrize("sent", [{}, {"inputResponses": _ANSWER}], ids=["plain", "answered"])
@_VIEWS
def test_a_check_slower_than_the_limit_is_the_timeout_answer(
    meta: dict[str, Any], sent: dict[str, Any]
) -> None:
    world = _World(limit=0.1, check=0.5)

    message = world.call(meta, **sent)

    assert _timed_out(message), message
    assert world.ran == 0


@_VIEWS
def test_the_checks_and_the_service_share_one_limit(meta: dict[str, Any]) -> None:
    world = _World(limit=0.6, check=0.4, service=0.4)

    message = world.call(meta)

    assert _timed_out(message), message
    assert world.ran == 1


@_VIEWS
def test_a_tool_that_turns_the_limit_off_waits_for_its_checks(meta: dict[str, Any]) -> None:
    world = _World(limit=0.1, check=0.3, dispatch_timeout=None)

    message = world.call(meta)

    assert message["result"]["structuredContent"] == {"ok": False}


@_VIEWS
def test_a_tools_own_limit_is_the_one_its_checks_are_held_to(meta: dict[str, Any]) -> None:
    world = _World(limit=20, check=0.5, dispatch_timeout=0.1)

    message = world.call(meta)

    assert _timed_out(message), message
    assert world.ran == 0


def test_the_checks_get_what_a_slow_gate_left_of_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given: list[float] = []
    bounded = preflight_in_time.run_with_deadline

    async def recorded(work: Any, seconds: Any) -> Any:
        given.append(seconds)
        return await bounded(work, seconds)

    def gate(_binding: Any, _call_context: Any) -> bool:
        time.sleep(0.3)
        return True

    monkeypatch.setattr(preflight_in_time, "run_with_deadline", recorded)
    _World(limit=20, check=0, gate=gate).call({"progressToken": "p"})

    assert len(given) == 1
    assert given[0] <= 19.7


@pytest.mark.parametrize("policy", [TaskPolicy.OPTIONAL, TaskPolicy.REQUIRED])
@_VIEWS
def test_a_call_that_becomes_a_task_waits_for_its_checks(
    meta: dict[str, Any], policy: TaskPolicy
) -> None:
    world = _World(limit=0.1, check=0.3, task_policy=policy)

    message = world.call(meta)

    assert message["result"]["resultType"] == "task", message
