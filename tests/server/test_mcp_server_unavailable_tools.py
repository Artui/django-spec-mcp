from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.db.models import Q
from django_service_specs import (
    Affordance,
    DataclassPresenter,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    seeded_pool,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from tests.testapp.models import Invoice
from tests.utils import make_server

_POOL = "django_spec_mcp.handlers.answer_operation_conditions.seeded_pool"
"""Where a pass looks ``seeded_pool`` up, so a spy there sees every pool it builds."""

_HOP = "django_spec_mcp.server.mcp_server.sync_to_async"
"""Where the server looks ``sync_to_async`` up, so a spy there sees every hop."""

_CLOSED = Affordance(code="books_closed", reason="The books are closed.", when=lambda: False)
_OPEN = Affordance(code="books_open", reason="The books are open.", when=lambda: True)
_ROW_ONLY = Affordance(code="never", reason="Matches no row.", when=Q(pk__in=[]))


_DENIED = object()
"""A scope no caller holds, so the tool carrying it is hidden from every caller."""


@dataclass
class _Order:
    number: str


def _ran() -> dict[str, str]:
    return {"status": "ran"}


def _service(*affordances: Affordance) -> ServiceSpec:
    return ServiceSpec(
        service=_ran, permissions=[Unrestricted()], affordances=list(affordances) or None
    )


def order_selector_spec(kind: SelectorKind) -> SelectorSpec:
    """A selector rendering one order and projecting ``cancel``, another operation."""
    return SelectorSpec(
        kind=kind,
        selector=lambda: _Order(number="A-1"),
        presenter=DataclassPresenter(_Order),
        permissions=[Unrestricted()],
        affordances={"cancel": _service(_CLOSED)},
    )


def _register(
    server: MCPServer, *, name: str, spec: Any, permissions: list[Any], **knobs: Any
) -> None:
    """``register_tool``, with a scope no caller holds when ``permissions`` is non-empty."""
    if permissions:
        knobs["scopes"] = ("denied",)
    server.register_tool(spec, name=name, description="d", **knobs)


def _server(**config: Any) -> MCPServer:
    return make_server(
        session_store=None,
        config=build_mcp_config(**config) if config else None,
    )


def _listed(server: MCPServer, **kwargs: Any) -> list[str]:
    listing: Any = server.list_tools(user=None, **kwargs)
    return [tool["name"] for tool in listing["tools"]]


def _pool_spy(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record every pool a pass builds, still building it for real."""
    built: list[dict[str, Any]] = []

    def spy(**kwargs: Any) -> dict[str, Any]:
        pool = seeded_pool(**kwargs)
        built.append(pool)
        return pool

    monkeypatch.setattr(_POOL, spy)
    return built


def _hop_spy(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Record every function the server hands to the executor, still handing it."""
    hops: list[Any] = []

    def spy(func: Any, **kwargs: Any) -> Any:
        hops.append(func)
        return sync_to_async(func, **kwargs)

    monkeypatch.setattr(_HOP, spy)
    return hops


def _every_kind(server: MCPServer) -> None:
    """One of each thing a pass can meet, in an order that interleaves the answers."""
    _register(server, name="post_entry", spec=_service(), permissions=[])
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[])
    _register(server, name="open_books", spec=_service(_OPEN), permissions=[])
    _register(
        server, name="reopen_books", spec=_service(_CLOSED), permissions=[], always_listed=True
    )
    _register(server, name="void_invoice", spec=_service(_ROW_ONLY), permissions=[])
    _register(
        server, name="get_order", spec=order_selector_spec(SelectorKind.RETRIEVE), permissions=[]
    )


# ---------- agreement with the listing ----------


def test_each_left_out_tool_is_named_with_the_condition_that_left_it_out() -> None:
    server = _server()
    _every_kind(server)

    unavailable = server.unavailable_tools(user=None)

    assert unavailable == {"close_books": _CLOSED}
    assert (unavailable["close_books"].code, unavailable["close_books"].reason) == (
        "books_closed",
        "The books are closed.",
    )


def test_a_name_is_reported_exactly_when_the_listing_omits_it() -> None:
    """The two come from one pass, so they partition the tools the caller may see."""
    server = _server()
    _every_kind(server)

    everything = _listed(server, include_unavailable=True)
    offered = _listed(server)
    unavailable = server.unavailable_tools(user=None)

    assert set(offered).isdisjoint(unavailable)
    assert sorted([*offered, *unavailable]) == sorted(everything)


def test_always_listed_is_never_reported() -> None:
    """It is never left out, so there is nothing to explain."""
    server = _server()
    _register(
        server, name="reopen_books", spec=_service(_CLOSED), permissions=[], always_listed=True
    )

    assert _listed(server) == ["reopen_books"]
    assert server.unavailable_tools(user=None) == {}


def test_the_answer_is_asked_again_on_every_call() -> None:
    books: dict[str, bool] = {"open": False}
    server = _server()
    _register(
        server,
        name="close_books",
        spec=_service(
            Affordance(code="books_closed", reason="Closed.", when=lambda: books["open"])
        ),
        permissions=[],
    )

    before = set(server.unavailable_tools(user=None))
    books["open"] = True
    after = set(server.unavailable_tools(user=None))

    assert (before, after) == ({"close_books"}, set())


# ---------- what the caller may see ----------


def test_a_tool_hidden_from_the_caller_is_never_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Under ``FILTER_LISTINGS_BY_PERMISSIONS`` a tool this caller may not see is not named."""
    built = _pool_spy(monkeypatch)
    server = _server(filter_listings_by_permissions=True)
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[_DENIED])

    assert server.unavailable_tools(user=None) == {}
    assert built == []


def test_with_the_permission_filter_off_every_tool_is_answered() -> None:
    """The flag is off by default, and then the listing shows the tool to anyone."""
    server = _server()
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[_DENIED])

    assert server.unavailable_tools(user=None) == {"close_books": _CLOSED}


# ---------- include_unavailable ----------


def test_include_unavailable_lists_every_tool_and_asks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing about this caller was asked, so the listing is as public as an open one."""
    built = _pool_spy(monkeypatch)
    server = _server()
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[])
    _register(server, name="open_books", spec=_service(_OPEN), permissions=[])

    listing: Any = server.list_tools(user=None, include_unavailable=True)

    assert [tool["name"] for tool in listing["tools"]] == ["close_books", "open_books"]
    assert listing["cacheScope"] == "public"
    assert built == []


def test_include_unavailable_still_applies_the_permission_filter() -> None:
    server = _server(filter_listings_by_permissions=True)
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[_DENIED])
    _register(server, name="open_books", spec=_service(_OPEN), permissions=[])

    assert _listed(server, include_unavailable=True) == ["open_books"]


def test_the_default_listing_still_leaves_unavailable_tools_out() -> None:
    server = _server()
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[])

    assert _listed(server) == []


async def test_alist_tools_passes_include_unavailable_through() -> None:
    server = _server()
    _register(server, name="close_books", spec=_service(_CLOSED), permissions=[])

    everything: Any = await server.alist_tools(user=None, include_unavailable=True)
    offered: Any = await server.alist_tools(user=None)

    assert [tool["name"] for tool in everything["tools"]] == ["close_books"]
    assert offered["tools"] == []


# ---------- the async twin ----------


async def test_aunavailable_tools_answers_as_the_sync_method_does() -> None:
    server = _server()
    _every_kind(server)

    assert await server.aunavailable_tools(user=None) == server.unavailable_tools(user=None)


async def test_a_server_declaring_nothing_to_ask_answers_without_a_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Consumers ask on every model step, so nothing to ask must cost no thread switch."""
    hops = _hop_spy(monkeypatch)
    server = _server()
    _register(server, name="post_entry", spec=_service(), permissions=[])
    _register(server, name="void_invoice", spec=_service(_ROW_ONLY), permissions=[])
    _register(
        server, name="get_order", spec=order_selector_spec(SelectorKind.RETRIEVE), permissions=[]
    )
    _register(
        server, name="reopen_books", spec=_service(_CLOSED), permissions=[], always_listed=True
    )

    assert await server.aunavailable_tools(user=None) == {}
    assert hops == []


async def test_one_condition_to_ask_takes_the_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    hops = _hop_spy(monkeypatch)
    server = _server()
    _register(server, name="post_entry", spec=_service(), permissions=[])
    _register(server, name="open_books", spec=_service(_OPEN), permissions=[])

    assert await server.aunavailable_tools(user=None) == {}
    assert len(hops) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_condition_that_queries_is_asked_off_the_event_loop() -> None:
    """Asked on the loop, the query would raise ``SynchronousOnlyOperation``."""
    server = _server()
    _register(
        server,
        name="close_books",
        spec=_service(
            Affordance(
                code="no_invoices",
                reason="There is nothing to close.",
                when=lambda: Invoice.objects.exists(),
            )
        ),
        permissions=[],
    )

    unavailable = await server.aunavailable_tools(user=None)

    assert {name: a.code for name, a in unavailable.items()} == {"close_books": "no_invoices"}
