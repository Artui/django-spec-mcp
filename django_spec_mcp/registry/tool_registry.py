from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    PAGING_ARGUMENTS,
    RAW_VALUES_ARGUMENT,
    PoolSeeds,
    SelectorSpec,
    ServiceSpec,
    SpecSource,
    build_call_context,
    check_server_arguments,
    check_sources,
    kernel_spec,
)

from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.types.mcp_transport import MCP_TRANSPORT


class ToolRegistry:
    """Name to tool binding lookup.

    Holds service and selector tools in one namespace, rejecting
    duplicates loudly so a misconfigured project surfaces the conflict at
    registration rather than silently shadowing a tool.

    ``pool_seeds`` are the owning server's, which ``MCPServer`` passes: a
    binding's ``server_arguments`` are checked against them, since dispatch
    refuses a parameter a registered seed occupies.
    """

    def __init__(self, *, pool_seeds: PoolSeeds = DEFAULT_POOL_SEEDS) -> None:
        self._bindings: dict[str, KernelToolBinding] = {}
        self._pool_seeds: PoolSeeds = pool_seeds

    def register(self, binding: KernelToolBinding) -> None:
        """Add ``binding``, refusing a duplicate name or an argument with two sources.

        The checks are made here rather than in the
        registrars alone, because a binding built by hand and handed straight to
        ``server.tools.register`` would otherwise reach every ``tools/call``
        unchecked, and fail each one with ``ImproperlyConfigured`` where it
        should have failed the server's startup
        (``test_a_binding_built_by_hand_is_checked_when_it_is_registered``).
        The registrars reach it as their last step, after the spec has compiled.
        """
        if binding.name in self._bindings:
            raise ValueError(f"Duplicate MCP tool name: {binding.name!r}")
        _refuse_two_sources(binding, self._pool_seeds)
        self._bindings[binding.name] = binding

    def get(self, name: str) -> KernelToolBinding | None:
        return self._bindings.get(name)

    def all(self) -> list[KernelToolBinding]:
        """Every binding, in **registration order**.

        ``tools/list`` has to be deterministic so clients can cache the catalog
        and cursor pagination stays stable, which dict insertion order already
        gives. Deliberately not sorted by name: registration order is authored
        order, which is a better first page for a model than an alphabetical
        one.
        """
        return list(self._bindings.values())

    def binding_of(self, spec: ServiceSpec | SelectorSpec | SpecSource) -> KernelToolBinding | None:
        """The tool holding ``spec`` or one it displaced, by identity; two raise ``ValueError``."""
        wanted = kernel_spec(spec)
        found = [
            binding
            for binding in self._bindings.values()
            if any(held is wanted for held in (binding.spec, *binding.displaced))
        ]
        if len(found) > 1:
            raise ValueError(
                f"The spec is registered as the tools {[binding.name for binding in found]}; a "
                "link to it has no one tool name. Register each operation once, or link to the "
                "variant a tool holds."
            )
        return found[0] if found else None

    def __len__(self) -> int:
        return len(self._bindings)

    def __contains__(self, name: object) -> bool:
        return name in self._bindings


def _refuse_two_sources(binding: KernelToolBinding, pool_seeds: PoolSeeds) -> None:
    """Refuse, naming the tool, an argument the server or the tool's own options also answer."""
    server = binding.server_arguments
    if server.names():
        _check_sources(
            binding,
            "They are named in server_arguments: leave them out.",
            server_owned=server.names(),
        )
    if binding.paginate:
        _check_sources(
            binding, "paginate=True takes `page` and `limit`.", reserved=PAGING_ARGUMENTS
        )
    if binding.audience_projection.offers_raw_values():
        for described_under in (
            None,
            build_call_context(MCP_TRANSPORT, request=None, action=binding.name),
        ):
            _check_sources(
                binding,
                f"A formatter declaring raw_on_request takes `{RAW_VALUES_ARGUMENT}`.",
                reserved={RAW_VALUES_ARGUMENT},
                call_context=described_under,
            )
    try:
        check_server_arguments(binding.spec, server, pool_seeds=pool_seeds)
    except ImproperlyConfigured as exc:
        raise ImproperlyConfigured(f"MCP tool {binding.name!r}: {exc}") from exc


def _check_sources(
    binding: KernelToolBinding,
    why: str,
    *,
    server_owned: Iterable[str] = (),
    reserved: Iterable[str] = (),
    call_context: dict[str, Any] | None = None,
) -> None:
    """``check_sources`` naming the tool, and ``why`` for a clash but not a spec's own fault."""
    clash = ""
    try:
        binding.spec.parameters(call_context=call_context)
        clash = f" {why}"
        check_sources(
            binding.spec,
            server_owned=server_owned,
            reserved=reserved,
            call_context=call_context,
        )
    except ImproperlyConfigured as exc:
        raise ImproperlyConfigured(f"MCP tool {binding.name!r}: {exc}{clash}") from exc


__all__ = ["ToolRegistry"]
