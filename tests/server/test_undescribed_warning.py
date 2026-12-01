from __future__ import annotations

import warnings
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    RegisteredSpec,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SpecRegistry,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.server.utils import UndescribedToolWarning
from tests.testapp.services import list_invoices, record_invoice
from tests.utils import make_server


def _service(service: Any = record_invoice) -> ServiceSpec:
    return ServiceSpec(service=service, permissions=[Unrestricted()])


def _selector() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST, selector=list_invoices, permissions=[Unrestricted()]
    )


def _undescribed(register: Any) -> list[warnings.WarningMessage]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        register()
    return [w for w in caught if w.category is UndescribedToolWarning]


def test_undescribed_service_tool_warns() -> None:
    server = make_server()
    with pytest.warns(UndescribedToolWarning, match="'x' is registered with no description"):
        server.register_tool(_service(), name="x")


def test_undescribed_selector_tool_warns() -> None:
    server = make_server()
    assert _undescribed(lambda: server.register_tool(_selector(), name="x", paginate=True))


def test_an_undescribed_registry_entry_warns() -> None:
    registry = SpecRegistry([RegisteredSpec(name="x", spec=_service())])
    server = make_server()
    (warning,) = _undescribed(lambda: server.register_tools(registry))
    assert "'x'" in str(warning.message)


def test_a_description_silences_the_warning() -> None:
    server = make_server()
    assert not _undescribed(
        lambda: server.register_tool(
            _service(), name="x", description="Archive a widget so it stops appearing."
        )
    )


def test_a_register_tools_override_description_silences_it_too() -> None:
    registry = SpecRegistry([RegisteredSpec(name="x", spec=_service())])
    server = make_server()
    assert not _undescribed(
        lambda: server.register_tools(registry, overrides={"x": {"description": "Archive it."}})
    )


def test_whitespace_is_not_a_description() -> None:
    """Otherwise ``description=" "`` silences the check while ``tools/list`` stays blank."""
    server = make_server()
    with pytest.warns(UndescribedToolWarning):
        server.register_tool(_service(), name="x", description="   \n ")


def test_a_docstring_on_the_service_does_not_count() -> None:
    """No silent fallback: a docstring is written for the next developer, not a model."""

    def documented_service() -> dict[str, Any]:
        """Internal helper. Assumes the caller already checked tenancy."""
        return {}

    server = make_server()
    with pytest.warns(UndescribedToolWarning):
        server.register_tool(_service(documented_service), name="x")
    assert server.tools.get("x").description is None


def test_require_tool_descriptions_refuses_registration(settings: Any) -> None:
    settings.SPEC_MCP = {"REQUIRE_TOOL_DESCRIPTIONS": True}
    server = make_server()
    with pytest.raises(ImproperlyConfigured, match="no description"):
        server.register_tool(_service(), name="x")
    assert server.tools.get("x") is None


def test_warning_can_be_filtered_by_category() -> None:
    """The dedicated category exists so consumers can target it precisely."""
    server = make_server()
    with warnings.catch_warnings():
        warnings.simplefilter("error", UndescribedToolWarning)
        with pytest.raises(UndescribedToolWarning):
            server.register_tool(_service(), name="x")


def test_the_warning_points_at_the_registering_line_not_this_package() -> None:
    """A warning blames the caller's file, through both registrars."""
    registry = SpecRegistry([RegisteredSpec(name="y", spec=_service())])
    (direct,) = _undescribed(lambda: make_server().register_tool(_service(), name="x"))
    (batch,) = _undescribed(lambda: make_server().register_tools(registry))
    assert direct.filename == __file__
    assert batch.filename == __file__


def _documented_service() -> dict[str, Any]:
    """Archive a widget so it stops appearing."""
    return {}


def _on_by_setting(settings: Any) -> MCPServer:
    settings.SPEC_MCP = {"DOCSTRING_DESCRIPTIONS": True}
    return make_server()


def _on_by_kwarg(settings: Any) -> MCPServer:
    return make_server(config=build_mcp_config(docstring_descriptions=True))


@pytest.mark.parametrize("server", [_on_by_setting, _on_by_kwarg], ids=["setting", "kwarg"])
def test_docstring_descriptions_describes_an_undescribed_tool_by_its_docstring(
    settings: Any, server: Any
) -> None:
    built = server(settings)
    assert not _undescribed(lambda: built.register_tool(_service(_documented_service), name="x"))
    assert built.tools.get("x").description == "Archive a widget so it stops appearing."


def test_docstring_descriptions_keeps_an_explicit_description() -> None:
    server = make_server(config=build_mcp_config(docstring_descriptions=True))
    server.register_tool(_service(_documented_service), name="x", description="Archive it.")
    assert server.tools.get("x").description == "Archive it."


def test_docstring_descriptions_still_warns_without_a_docstring() -> None:
    def bare() -> dict[str, Any]:
        return {}

    server = make_server(config=build_mcp_config(docstring_descriptions=True))
    assert _undescribed(lambda: server.register_tool(_service(bare), name="x"))
    assert server.tools.get("x").description is None


def test_docstring_descriptions_is_off_by_default() -> None:
    assert build_mcp_config().docstring_descriptions is False


def test_docstring_descriptions_reads_the_docstring_past_a_blank_description() -> None:
    server = make_server(config=build_mcp_config(docstring_descriptions=True))
    assert not _undescribed(
        lambda: server.register_tool(_service(_documented_service), name="x", description="  ")
    )
    assert server.tools.get("x").description == "Archive a widget so it stops appearing."
