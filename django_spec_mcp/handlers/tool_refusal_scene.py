from __future__ import annotations

from typing import Any

from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.admitted_arguments import admitted_arguments
from django_spec_mcp.handlers.denies_as_tool_errors import denies_as_tool_errors
from django_spec_mcp.handlers.types.kernel_input_round import KernelInputRound
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def tool_refusal_scene(
    binding: KernelToolBinding,
    arguments: dict[str, Any],
    prior: ResolvedInput,
    context: MCPCallContext,
    otel_span: Any,
    dispatch_context: dict[str, Any],
) -> KernelRefusalScene:
    """The scene a ``tools/call`` refusal is answered in, on either transport."""
    return KernelRefusalScene(
        arguments=arguments,
        config=context.config,
        conventions=context.conventions,
        input_round=None
        if binding.is_selector
        else KernelInputRound(
            prior, context, admitted_arguments(binding, context.pool_seeds, dispatch_context)
        ),
        span=otel_span,
        denials_as_tool_errors=denies_as_tool_errors(binding, context.config),
    )


__all__ = ["tool_refusal_scene"]
