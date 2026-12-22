from __future__ import annotations

import gc
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest
from django.utils.translation import gettext_lazy, override
from django_service_specs import (
    FieldMarking,
    Output,
    OutputField,
    Parameter,
    Parameters,
    PoolSeeds,
    Presenter,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    ValidationContext,
    Validator,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.schema.output_schema_memo import OutputSchemaMemo
from django_spec_mcp.schema.types.agent_conventions import AgentConventions
from tests.utils import make_server


class _Counted(Presenter):
    """Counts how often its ``output()`` is asked."""

    def __init__(self, *, declares: bool = True) -> None:
        self.asked = 0
        self.declares = declares

    def output(self) -> Output | None:
        self.asked += 1
        if not self.declares:
            return None
        day = OutputField(
            "day",
            type="string",
            label=gettext_lazy("Monday"),
            choices=[("mon", gettext_lazy("Monday")), ("tue", gettext_lazy("Tuesday"))],
        )
        return Output([OutputField("id", type="integer"), day])

    def present(self, value: Any) -> Any:
        return value


def _spec(presenter: Presenter) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: [],
        presenter=presenter,
        permissions=[Unrestricted()],
    )


def _server(presenter: Presenter, *, cached: bool, **extra: Any) -> MCPServer:
    server = make_server(config=build_mcp_config(cache_output_schema=cached), **extra)
    server.register_tool(_spec(presenter), name="days", description="Days.", paginate=True)
    return server


def _listed(server: MCPServer) -> dict[str, Any]:
    """The one tool's ``tools/list`` entry."""
    page = server.list_tools(user=None)
    assert isinstance(page, dict), page
    return page["tools"][0]


def _day(entry: dict[str, Any]) -> dict[str, Any]:
    return entry["outputSchema"]["properties"]["items"]["items"]["properties"]["day"]


def test_the_setting_is_off_by_default_and_a_server_may_differ(settings: Any) -> None:
    assert build_mcp_config().cache_output_schema is False
    assert build_mcp_config(cache_output_schema=True).cache_output_schema is True
    settings.SPEC_MCP = {**settings.SPEC_MCP, "CACHE_OUTPUT_SCHEMA": True}
    assert build_mcp_config().cache_output_schema is True
    assert build_mcp_config(cache_output_schema=False).cache_output_schema is False


def test_off_every_listing_resolves_the_schema() -> None:
    presenter = _Counted()
    server = make_server()
    server.register_tool(_spec(presenter), name="days", description="Days.")
    registered = presenter.asked
    first = _listed(server)
    assert presenter.asked > registered
    each = presenter.asked
    assert _listed(server) == first
    assert presenter.asked == each + 1


def test_on_a_second_listing_asks_no_presenter() -> None:
    presenter = _Counted()
    server = _server(presenter, cached=True)
    first = _listed(server)
    asked = presenter.asked
    assert _listed(server) == first
    assert _day(first)["title"] == "Monday"
    assert presenter.asked == asked


def test_labels_and_titles_follow_the_active_language() -> None:
    server = _server(_Counted(), cached=True)
    seen = {}
    for language in ("en", "de", "en"):
        with override(language):
            seen[language] = _day(_listed(server))
    assert seen["en"]["title"] == "Monday"
    assert [choice["title"] for choice in seen["en"]["oneOf"]] == ["Monday", "Tuesday"]
    assert seen["de"]["title"] == "Montag"
    assert [choice["title"] for choice in seen["de"]["oneOf"]] == ["Montag", "Dienstag"]


def test_each_language_is_kept() -> None:
    presenter = _Counted()
    server = _server(presenter, cached=True)
    for language in ("en", "de"):
        with override(language):
            _listed(server)
    asked = presenter.asked
    for language in ("en", "de"):
        with override(language):
            _listed(server)
    assert presenter.asked == asked


def test_changing_a_listed_entry_leaves_the_next_listing_alone() -> None:
    server = _server(_Counted(), cached=True)
    first = _listed(server)
    _day(first).clear()
    second = _listed(server)
    assert _day(second)["title"] == "Monday"
    _day(second).clear()
    assert _day(_listed(server))["title"] == "Monday"


def test_servers_sharing_a_config_keep_their_own_handle_wording() -> None:
    config = build_mcp_config(cache_output_schema=True)
    plain = make_server(config=config)
    plain.register_tool(_spec(_Handled()), name="days", description="Days.")
    worded = make_server(
        config=config, conventions=AgentConventions(handle_field_description="Never show it.")
    )
    worded.tools.register(plain.tools.get("days"))
    assert _described_id(plain) == AgentConventions().handle_field_description
    assert _described_id(worded) == "Never show it."
    assert _described_id(plain) == AgentConventions().handle_field_description


class _Handled(_Counted):
    """Declares a handle with no wording of its own."""

    def output(self) -> Output | None:
        return Output([OutputField("id", type="integer", marking=FieldMarking.handle())])


def _described_id(server: MCPServer) -> str:
    rows = _listed(server)["outputSchema"]["properties"]["items"]
    return rows["items"]["properties"]["id"]["description"]


def _binding(presenter: Presenter) -> KernelToolBinding:
    return KernelToolBinding(name="days", description="Days.", spec=_spec(presenter), paginate=True)


def _kept(memo: OutputSchemaMemo, binding: KernelToolBinding, *, total: bool = False) -> Any:
    return memo.output_schema(binding, handle_description=None, include_total=total)


def test_a_total_is_kept_apart() -> None:
    memo, binding = OutputSchemaMemo(), _binding(_Counted())
    for _again in range(2):
        assert "total" not in _kept(memo, binding)["properties"]
        assert "total" in _kept(memo, binding, total=True)["properties"]


class _Alike(_Counted):
    """Equal to every other one, whatever each declares."""

    __hash__ = None  # ty: ignore[invalid-assignment]

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Alike)


def test_equal_bindings_are_kept_apart() -> None:
    memo = OutputSchemaMemo()
    described = _binding(_Alike())
    bare = replace(described, spec=replace(described.spec, presenter=_Alike(declares=False)))
    assert described == bare
    for _again in range(2):
        assert _kept(memo, described) is not None
        assert _kept(memo, bare) is None


def test_no_schema_is_an_answer_kept_too() -> None:
    presenter = _Counted(declares=False)
    memo, binding = OutputSchemaMemo(), _binding(presenter)
    assert _kept(memo, binding) is None
    asked = presenter.asked
    assert _kept(memo, binding) is None
    assert presenter.asked == asked


class _FailsOnce(_Counted):
    def output(self) -> Output | None:
        declared = super().output()
        if self.asked == self.failing:
            raise LookupError("not ready")
        return declared

    failing = 0


def test_a_failure_is_not_kept() -> None:
    presenter = _FailsOnce()
    memo, binding = OutputSchemaMemo(), _binding(presenter)
    presenter.failing = presenter.asked + 1
    with pytest.raises(LookupError):
        _kept(memo, binding)
    assert _kept(memo, binding) is not None


def test_a_collected_binding_leaves_nothing_behind() -> None:
    memo, binding, other = OutputSchemaMemo(), _binding(_Counted()), _binding(_Counted())
    _kept(memo, binding)
    _kept(memo, other)
    assert len(memo._kept) == 2
    del binding
    gc.collect()
    assert list(memo._kept) == [id(other)]


class _Granted(Validator):
    """Declares ``number`` only to a call whose context grants it."""

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        granted = bool((call_context or {}).get("granted"))
        return Parameters([Parameter("number", "string")] if granted else [])

    def validate(self, arguments: Mapping[str, Any], context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


def test_the_input_schema_still_follows_the_caller() -> None:
    granted = {"granted": True}
    presenter = _Counted()
    server = make_server(
        config=build_mcp_config(cache_output_schema=True, per_caller_tool_schemas=True),
        call_context_base=lambda *args, **kwargs: dict(granted),
    )
    server.register_tool(
        ServiceSpec(
            service=lambda *, number=None: {},
            validator=_Granted(),
            presenter=presenter,
            permissions=[Unrestricted()],
        ),
        name="days",
        description="Days.",
    )
    first = _listed(server)
    asked = presenter.asked
    granted["granted"] = False
    second = _listed(server)
    assert "number" in first["inputSchema"]["properties"]
    assert "number" not in second["inputSchema"]["properties"]
    assert second["outputSchema"] == first["outputSchema"]
    assert presenter.asked == asked


def test_the_input_schema_still_follows_the_servers_seeds() -> None:
    config = build_mcp_config(cache_output_schema=True)
    presenter = _Counted()
    spec = replace(_spec(presenter), selector=lambda *, tenant: [])
    spec = replace(spec, reads=Parameters([Parameter("tenant", "string", required=True)]))
    asks = make_server(config=config)
    asks.register_tool(spec, name="days", description="Days.")
    seeds = make_server(config=config, pool_seeds=PoolSeeds().extend(tenant=lambda request: "acme"))
    seeds.tools.register(asks.tools.get("days"))
    assert "tenant" in _listed(asks)["inputSchema"]["properties"]
    asked = presenter.asked
    assert "tenant" not in _listed(seeds)["inputSchema"]["properties"]
    assert presenter.asked == asked


def test_what_a_config_has_kept_does_not_make_it_differ_from_another() -> None:
    server = _server(_Counted(), cached=True)
    twin = build_mcp_config(cache_output_schema=True)
    assert server.config == twin

    _listed(server)

    assert server.config == twin
