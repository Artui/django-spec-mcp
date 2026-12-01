from __future__ import annotations

from types import SimpleNamespace
from typing import Any, TypedDict

import pytest
from django.test import override_settings
from django_service_specs import DEFAULT_POOL_SEEDS, SelectorKind, SelectorSpec, Unrestricted

from django_spec_mcp import MCPServer
from django_spec_mcp.transport.in_memory_session_store import InMemorySessionStore
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import LEGACY, MODERN, make_server, post_in_era


class _Club(TypedDict):
    club_id: str


def _stand_in_view(*, request: Any) -> SimpleNamespace:
    return SimpleNamespace(kwargs={"club_id": "7"}, action=None)


def _club_of(*, view: Any) -> _Club:
    return {"club_id": view.kwargs["club_id"]}


def _club(*, club_id: str, call_context: Any) -> dict[str, Any]:
    return {"club": club_id, "context_view": call_context["view"]}


def _server() -> MCPServer:
    server = make_server(
        session_store=InMemorySessionStore(),
        pool_seeds=DEFAULT_POOL_SEEDS.extend(view=_stand_in_view),
    )
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_club,
            kwargs=_club_of,
            permissions=[Unrestricted()],
        ),
        name="club",
        description="Read the club.",
    )
    return server


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("era", [LEGACY, MODERN], ids=["legacy", "modern"])
@pytest.mark.django_db(transaction=True)
def test_a_view_seed_reaches_a_view_reading_provider(era: str, is_async: bool) -> None:
    server = _server()
    with override_settings(ROOT_URLCONF=urlconf_for(server, is_async=is_async)):
        out: Any = post_in_era(era, is_async, "tools/call", {"name": "club", "arguments": {}})

    assert not out.get("isError"), out
    assert out["structuredContent"] == {"club": "7", "context_view": None}


@pytest.mark.django_db
def test_call_tool_hands_the_view_seed_to_the_provider_too() -> None:
    out = _server().call_tool("club", {}, user=None).to_dict()
    assert out["structuredContent"] == {"club": "7", "context_view": None}
