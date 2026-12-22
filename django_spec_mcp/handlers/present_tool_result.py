from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from django_service_specs import (
    AudienceProjection,
    DispatchResult,
    OutputPage,
    build_call_context,
    paginate_output,
    present,
    project_payload,
    spec_output_schema,
)

from django_spec_mcp.handlers.admits_tool import admits_tool
from django_spec_mcp.handlers.cut_result import cut_result
from django_spec_mcp.handlers.ran_under import ran_under
from django_spec_mcp.handlers.types.caller_hooks import CallerHooks
from django_spec_mcp.handlers.types.kernel_page_request import KernelPageRequest
from django_spec_mcp.handlers.with_tool_links import with_tool_links
from django_spec_mcp.registry.tool_registry import ToolRegistry
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.types.mcp_transport import MCP_TRANSPORT


def present_tool_result(
    binding: KernelToolBinding,
    result: DispatchResult,
    page: KernelPageRequest | None,
    tools: ToolRegistry,
    *,
    projection: AudienceProjection,
    caller_hooks: CallerHooks,
    call_context: Mapping[str, Any],
    show_uncut: Callable[[Any], None] | None = None,
) -> Any:
    """``result`` presented for an agent, as one page when the tool paginates."""
    if page is None:
        presented = _present_for_agent(
            binding, result, tools, projection, caller_hooks, call_context, show_uncut
        )
        if presented is None and _presents_a_list(binding):
            return []
        return presented
    output: OutputPage = paginate_output(
        result.value,
        page=page.page,
        limit=page.limit,
        max_page_size=page.max_page_size,
        include_total=page.include_total,
    )
    rows = _present_for_agent(
        binding, replace(result, value=output.items), tools, projection, caller_hooks, call_context
    )
    return output.envelope(rows)


def _present_for_agent(
    binding: KernelToolBinding,
    result: DispatchResult,
    tools: ToolRegistry,
    projection: AudienceProjection,
    caller_hooks: CallerHooks,
    call_context: Mapping[str, Any],
    show_uncut: Callable[[Any], None] | None = None,
) -> Any:
    """``present_for_audience`` with tool links, cut; ``show_uncut`` is handed it whole after."""

    def shown(target: KernelToolBinding) -> bool:
        under = build_call_context(MCP_TRANSPORT, base=call_context, action=target.name)
        return admits_tool(caller_hooks.tool_gate, target, under)

    presented = with_tool_links(binding.spec, present(binding.spec, result), tools, shown)
    projected = project_payload(presented, projection)
    left = cut_result(caller_hooks.result_cut, binding, projected, ran_under(result))
    if show_uncut is not None:
        show_uncut(projected)
    return left


def _presents_a_list(binding: KernelToolBinding) -> bool:
    """Whether the kernel describes what ``binding`` presents as a list or nothing."""
    schema = spec_output_schema(binding.spec)
    return schema is not None and schema.get("type") == ["array", "null"]


__all__ = ["present_tool_result"]
