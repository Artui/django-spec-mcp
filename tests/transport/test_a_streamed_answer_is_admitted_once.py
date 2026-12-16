from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.test import AsyncClient, Client, override_settings
from django_service_specs import (
    AdditionalInputRequired,
    DataclassValidator,
    PermissionCheck,
    ServerArguments,
    ServiceSpec,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.elicitation.sign_request_state import sign_request_state
from django_spec_mcp.elicitation.types.request_state import RequestState
from django_spec_mcp.handlers.input_dispatch import resolve_prior_input
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from django_spec_mcp.types.request_state_salt import REQUEST_STATE_SALT
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import make_server

pytestmark = pytest.mark.django_db(transaction=True)

_MODERN = "2026-07-28"
_HEADERS = {"Mcp-Protocol-Version": _MODERN, "Mcp-Method": "tools/call", "Mcp-Name": "move"}
_VIEWS = pytest.mark.parametrize("view", ["streamed", "async", "sync"])


@dataclass
class _Move:
    project: str
    ok: bool = False


class _Admits(PermissionCheck):
    """Admits the projects it names, recording the arguments it is asked on."""

    def __init__(self, *projects: str) -> None:
        self.projects = projects
        self.seen: list[dict[str, Any]] = []

    def has_permission(self, principal: Any, spec: Any, *, arguments: Any) -> bool:
        self.seen.append(dict(arguments))
        project = arguments.get("project", "")
        if project == "fault":
            raise RuntimeError("no answer")
        if project == "denied":
            raise PermissionDenied
        return project in self.projects


class _World:
    """A server whose one tool asks before it runs, and what ran."""

    def __init__(self, *admitted: str, bound: str | None = None, **server: Any) -> None:
        self.check = _Admits(*admitted)
        self.ran: list[str] = []
        self.server: MCPServer = make_server(**server)
        self.server.register_tool(
            ServiceSpec(
                service=self.move,
                validator=DataclassValidator(_Move),
                permissions=[self.check],
                atomic=False,
            ),
            name="move",
            description="Move a project.",
            server_arguments=ServerArguments(values={"project": bound}) if bound else None,
        )

    def move(self, *, data: _Move) -> dict[str, str]:
        if not data.ok:
            raise AdditionalInputRequired("Sure?", schema={"ok": {"type": "boolean"}})
        self.ran.append(data.project)
        return {"moved": data.project}

    async def call(
        self,
        sent: Any,
        answer: dict[str, Any] | None = None,
        *,
        action: str = "accept",
        state: str | None = None,
        view: str = "streamed",
    ) -> tuple[int, Any]:
        """The status ``view`` answers with, and its message."""
        params: dict[str, Any] = {
            "name": "move",
            "arguments": {"project": sent} if isinstance(sent, str) else sent,
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": _MODERN,
                "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}},
            },
        }
        if view == "streamed":
            params["_meta"]["progressToken"] = "p"
        if answer is not None:
            params["inputResponses"] = {ELICITATION_KEY: {"action": action, "content": answer}}
        if state is not None:
            params["requestState"] = state
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        with override_settings(ROOT_URLCONF=urlconf_for(self.server, is_async=view != "sync")):
            client: Any = sync_to_async(Client().post) if view == "sync" else AsyncClient().post
            response: Any = await client(
                "/mcp/", data=json.dumps(body), content_type="application/json", headers=_HEADERS
            )
            assert response.streaming == (view == "streamed" and response.status_code == 200)
            if not response.streaming:
                return response.status_code, json.loads(response.content)
            text = b"".join([chunk async for chunk in response]).decode()
        frames = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
        return response.status_code, json.loads(frames[-1])

    async def state(self, project: str, **changes: Any) -> str:
        """The server's own ``requestState`` for a call on ``project``, with ``changes`` made."""
        _, message = await self.call(project)
        payload = signing.loads(message["result"]["requestState"], salt=REQUEST_STATE_SALT)
        self.check.seen.clear()
        state = RequestState.from_payload(payload)
        assert state is not None
        return sign_request_state(replace(state, **changes))


def _answer(message: Any) -> Any:
    """An error's code, a tool error's type, a question, or what the service returned."""
    if "error" in message:
        return message["error"]["code"]
    result = message["result"]
    if result.get("isError"):
        return json.loads(result["content"][0]["text"])["error"]["type"]
    return result.get("structuredContent", result["resultType"])


@pytest.mark.parametrize(
    ("admitted", "sent", "answered", "status", "answer"),
    [
        ("AB", "A", "B", 200, {"moved": "B"}),
        ("B", "A", "B", 200, {"moved": "B"}),
        ("A", "A", "B", 403, -32006),
        ("", "A", "B", 403, -32006),
        ("A", "A", "denied", 403, -32006),
        ("A", "A", "fault", 500, -32603),
    ],
    ids=[
        "admitted",
        "admitted-by-the-answer",
        "refused-by-the-answer",
        "refused",
        "denied",
        "fault",
    ],
)
@_VIEWS
async def test_a_call_carrying_an_answer_is_judged_once_on_the_arguments_it_runs_with(
    view: str, admitted: str, sent: str, answered: str, status: int, answer: Any
) -> None:
    world = _World(*admitted)

    got, message = await world.call(sent, {"ok": True, "project": answered}, view=view)

    assert (got, _answer(message)) == (status, answer), message
    assert world.check.seen == [{"project": answered, "ok": True}]
    assert world.ran == (["B"] if status == 200 else [])


@pytest.mark.parametrize("answer", [None, {"ok": True}], ids=["without", "with"])
@_VIEWS
async def test_a_refused_caller_is_told_the_same_with_and_without_an_answer(
    view: str, answer: dict[str, Any] | None
) -> None:
    world = _World("B")

    status, message = await world.call("A", answer, view=view)

    assert status == 403
    assert message["error"] == {"code": -32006, "message": "Insufficient permission"}
    assert len(world.check.seen) == 1
    assert world.ran == []


@pytest.mark.parametrize("arguments", [[1], 0, False], ids=["list", "zero", "false"])
async def test_no_answer_is_merged_into_arguments_that_are_no_object(arguments: Any) -> None:
    world = _World("B")

    status, message = await world.call(arguments, {"ok": True, "project": "B"})

    assert (status, _answer(message)) == (403, -32006)
    assert world.check.seen == []


@_VIEWS
async def test_an_answer_stands_for_arguments_sent_as_null(view: str) -> None:
    world = _World("B")

    status, message = await world.call(None, {"ok": True, "project": "B"}, view=view)

    assert (status, _answer(message)) == (200, {"moved": "B"})


@pytest.mark.parametrize("refused", [False, True], ids=["admitted", "refused"])
@pytest.mark.parametrize("answered", [None, "Z"], ids=["sent", "answered"])
@_VIEWS
async def test_a_bound_value_the_caller_named_is_logged_once(
    view: str, answered: str | None, refused: bool, caplog: pytest.LogCaptureFixture
) -> None:
    world = _World(*("" if refused else "B"), bound="B")
    sent = {} if answered else {"project": "Z"}

    with caplog.at_level(logging.WARNING, logger="django_spec_mcp"):
        await world.call(sent, {"ok": True, **({"project": "Z"} if answered else {})}, view=view)

    dropped = [r for r in caplog.records if "dropped the caller's value" in r.getMessage()]
    assert len(dropped) == 1
    assert world.check.seen == [{"project": "B", "ok": True}]


@pytest.mark.parametrize("action", ["decline", "cancel"])
@pytest.mark.parametrize("admitted", ["A", "B"], ids=["admitted", "refused"])
@_VIEWS
async def test_an_answer_not_accepted_is_never_shown_to_a_check(
    view: str, admitted: str, action: str
) -> None:
    world = _World(admitted)

    _, message = await world.call("A", {"ok": True, "project": "B"}, action=action, view=view)

    told = {"decline": "input_declined", "cancel": "input_cancelled"}[action]
    assert _answer(message) == (told if admitted == "A" else -32006)
    assert world.check.seen == [{"project": "A"}]
    assert world.ran == []


@pytest.mark.parametrize("case", ["kept", "forged", "another-caller", "expired"])
@_VIEWS
async def test_only_a_state_that_verifies_adds_its_answers_to_what_a_check_sees(
    view: str, case: str
) -> None:
    config = build_mcp_config(input_request_ttl_seconds=-1) if case == "expired" else None
    world = _World("A", **({"config": config} if config else {}))
    changes = {"principal": "someone"} if case == "another-caller" else {}
    state = await world.state("A", answers={"ok": True}, **changes)

    status, message = await world.call("A", state="junk" if case == "forged" else state, view=view)

    kept = case == "kept"
    assert (status, _answer(message)) == (200, {"moved": "A"} if kept else "input_required")
    assert world.check.seen == [{"project": "A", **({"ok": True} if kept else {})}]


async def test_a_state_expiring_after_the_pre_flight_runs_the_call_that_was_admitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer is read once, so the checks and the service see one set of arguments."""
    world = _World("A")
    state = await world.state("A", answers={"ok": True})
    read: list[Any] = []
    real = resolve_prior_input

    def once(params: Any, *args: Any) -> Any:
        read.append(params)
        return real(params if len(read) == 1 else {**params, "requestState": None}, *args)

    monkeypatch.setattr("django_spec_mcp.handlers.resolve_call_input.resolve_prior_input", once)

    _, message = await world.call("A", state=state)

    assert len(read) == 1
    assert _answer(message) == {"moved": "A"}
    assert world.check.seen == [{"project": "A", "ok": True}]
