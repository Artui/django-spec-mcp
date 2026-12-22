from __future__ import annotations

from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    Affordance,
    seeded_pool,
    unmet_operation_affordance,
)

from django_spec_mcp.handlers.asked_specs import asked_specs
from django_spec_mcp.handlers.caller_context import caller_context
from django_spec_mcp.handlers.principal_of import principal_of
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def answer_operation_conditions(
    bindings: list[KernelToolBinding], context: MCPCallContext
) -> tuple[list[tuple[KernelToolBinding, Affordance | None]], bool]:
    """Each binding with the first condition refusing it now, or ``None``."""
    asked = False
    answers: list[tuple[KernelToolBinding, Affordance | None]] = []
    for binding in bindings:
        if not asked_specs(binding):
            answers.append((binding, None))
            continue
        asked = True
        answers.append((binding, _kernel_unmet(binding, context)))
    return answers, asked


def _kernel_unmet(binding: KernelToolBinding, context: MCPCallContext) -> Affordance | None:
    """The first unmet condition; a resolver may read the context a spec's arguments build."""
    tool_context = caller_context(context, binding.name)
    waits = binding.spec.context_arguments is not None
    pool = seeded_pool(
        user=principal_of(context.token.user),
        seeds=DEFAULT_POOL_SEEDS if waits else context.pool_seeds,
        call_context=tool_context,
    )
    return unmet_operation_affordance(
        binding.spec, pool, reserved=context.pool_seeds.reserved, call_context=tool_context
    )


__all__ = ["answer_operation_conditions"]
