from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from django.http import HttpRequest
from django_service_specs import (
    DataclassPresenter,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers.handle_tools_list import handle_tools_list
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from django_spec_mcp.server.mcp_server import MCPServer
from django_spec_mcp.transport.in_memory_session_store import InMemorySessionStore
from django_spec_mcp.types.ui_meta_key import UI_META_KEY
from django_spec_mcp.types.ui_visibility import UIVisibility
from tests.testapp.services import record_invoice
from tests.utils import make_server

VIEW_URI = "ui://invoices/table.html"
# Spelled out rather than imported: it is the string a host reads off the wire.
FLAT_KEY = "ui/resourceUri"
LINKED_META = {UI_META_KEY: {"resourceUri": VIEW_URI}, FLAT_KEY: VIEW_URI}


def _server(**config: Any) -> MCPServer:
    """A server with the view already registered — links resolve against it."""
    server = make_server(
        name="test",
        description="d",
        session_store=InMemorySessionStore(),
        config=build_mcp_config(**config) if config else None,
    )
    server.register_ui_resource(name="table", uri=VIEW_URI, html="<h1>Invoices</h1>")
    return server


@dataclass
class _Row:
    pk: int


def _selector_spec() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: [],
        presenter=DataclassPresenter(_Row),
        permissions=[Unrestricted()],
    )


def _service_spec() -> ServiceSpec:
    return ServiceSpec(service=record_invoice, permissions=[Unrestricted()])


def _register(server: MCPServer, *, name: str, spec: Any, **knobs: Any) -> Any:
    """``register_tool`` with a description and pagination on, plus the knobs a test asks."""
    return server.register_tool(spec, name=name, description="d", paginate=True, **knobs)


def _link(server: MCPServer, **overrides: Any) -> Any:
    return _register(
        server,
        **{
            "name": "list_invoices",
            "spec": _selector_spec(),
            "ui": UIToolMeta(resource_uri=VIEW_URI),
            **overrides,
        },
    )


def _ctx(server: MCPServer) -> MCPCallContext:
    return MCPCallContext(
        http_request=HttpRequest(),
        token=TokenInfo(user=None),
        tools=server.tools,
        resources=server.resources,
        prompts=server.prompts,
        protocol_version="2025-11-25",
        config=server._config,
    )


class TestTheLink:
    def test_lands_under_the_extension_key(self) -> None:
        assert _link(_server()).meta == LINKED_META

    def test_reaches_tools_list(self) -> None:
        server = _server()
        _link(server)
        out = handle_tools_list(None, _ctx(server))

        assert out["tools"][0]["_meta"] == LINKED_META

    def test_visibility_serialises_as_wire_values(self) -> None:
        binding = _link(
            _server(),
            ui=UIToolMeta(resource_uri=VIEW_URI, visibility=[UIVisibility.APP]),
        )

        assert binding.meta[UI_META_KEY]["visibility"] == ["app"]

    def test_unsaid_visibility_is_omitted(self) -> None:
        """Empty means 'didn't say', which hosts read as the model-callable default."""
        assert "visibility" not in _link(_server()).meta[UI_META_KEY]

    def test_an_unlinked_tool_gains_no_meta(self) -> None:
        server = _server()
        binding = _register(server, name="plain", spec=_selector_spec())

        assert binding.meta == {}
        assert "_meta" not in handle_tools_list(None, _ctx(server))["tools"][0]

    def test_other_extensions_keep_their_keys(self) -> None:
        binding = _link(_server(), meta={"example.com/other": {"k": 1}})
        assert set(binding.meta) == {UI_META_KEY, FLAT_KEY, "example.com/other"}

    def test_a_flat_key_in_meta_beats_the_one_the_link_writes(self) -> None:
        server = _server()
        _link(server, meta={FLAT_KEY: "ui://other.html"})
        out = handle_tools_list(None, _ctx(server))

        assert out["tools"][0]["_meta"] == {
            UI_META_KEY: {"resourceUri": VIEW_URI},
            FLAT_KEY: "ui://other.html",
        }


class TestEveryToolKind:
    def test_a_service_tool_can_link(self) -> None:
        server = _server()
        binding = server.register_tool(
            _service_spec(), name="refund", description="d", ui=UIToolMeta(resource_uri=VIEW_URI)
        )

        assert binding.meta[UI_META_KEY]["resourceUri"] == VIEW_URI


class TestRefusedLinks:
    def test_a_uri_no_view_answers_to(self) -> None:
        """A typo would otherwise reach the host as a dangling reference."""
        with pytest.raises(ValueError, match="not a view registered on this server"):
            _link(_server(), ui=UIToolMeta(resource_uri="ui://typo.html"))

    def test_a_uri_a_data_resources_template_splits_two_ways(self) -> None:
        """``resolve`` walks every binding, so the ambiguous template can be a data resource's."""
        server = _server()
        server.register_resource(
            SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=lambda a, b: _Row(pk=1),
                presenter=DataclassPresenter(_Row),
                reads=Parameters(
                    [
                        Parameter("a", "string", required=True),
                        Parameter("b", "string", required=True),
                    ]
                ),
                permissions=[Unrestricted()],
            ),
            name="thing",
            uri_template="things://{a}-{b}",
        )

        with pytest.raises(ValueError, match="list_invoices") as raised:
            _link(server, ui=UIToolMeta(resource_uri="things://x-y-z"))

        assert "a registered resource's URI template" in str(raised.value)
        assert "view's" not in str(raised.value)
        assert "not supported" not in str(raised.value)
        assert "Name the view by its exact URI" in str(raised.value)
        assert isinstance(raised.value.__cause__, ValueError)

    def test_a_templated_uri_names_no_view(self) -> None:
        """``register_ui_resource`` refuses a ``{var}`` uri."""
        with pytest.raises(ValueError, match="not a view registered on this server"):
            _link(_server(), ui=UIToolMeta(resource_uri="ui://invoices/{pk}.html"))

    def test_a_data_resource_is_not_a_view(self) -> None:
        server = _server()
        server.register_resource(
            SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=lambda: _Row(pk=1),
                presenter=DataclassPresenter(_Row),
                permissions=[Unrestricted()],
            ),
            name="invoice",
            uri_template="invoices://data",
        )

        with pytest.raises(ValueError, match="not a view registered on this server"):
            _link(server, ui=UIToolMeta(resource_uri="invoices://data"))

    def test_a_tool_that_emits_no_structured_content(self) -> None:
        """``structuredContent`` *is* the render payload — the view would come up blank."""
        with pytest.raises(ValueError, match="does not emit structuredContent"):
            _link(_server(), include_structured_content=False)

    def test_the_server_wide_default_being_off_is_caught_too(self) -> None:
        """And the message points at the setting, not the registration."""
        server = _server(include_structured_content=False)

        with pytest.raises(ValueError, match=r"INCLUDE_STRUCTURED_CONTENT"):
            _link(server)

    def test_an_explicit_opt_in_beats_the_server_wide_default(self) -> None:
        server = _server(include_structured_content=False)
        binding = _link(server, include_structured_content=True)

        assert binding.meta[UI_META_KEY]["resourceUri"] == VIEW_URI

    def test_declaring_the_ui_key_twice(self) -> None:
        with pytest.raises(ValueError, match="both ui= and a 'ui' key"):
            _link(_server(), meta={UI_META_KEY: {"resourceUri": "ui://other.html"}})

    def test_a_hand_written_ui_key_alone_is_allowed(self) -> None:
        """The escape hatch stays open — and is unvalidated, by definition."""
        server = _server()
        binding = _register(
            server, name="raw", spec=_selector_spec(), meta={UI_META_KEY: {"future": True}}
        )

        assert binding.meta == {UI_META_KEY: {"future": True}}

    def test_nothing_is_registered_when_a_link_is_refused(self) -> None:
        server = _server()
        with pytest.raises(ValueError):
            _link(server, ui=UIToolMeta(resource_uri="ui://typo.html"))

        assert len(server.tools) == 0
