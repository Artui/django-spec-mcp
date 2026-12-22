from __future__ import annotations

from typing import Any

from django_service_specs import resolve_callable_kwargs

from django_spec_mcp._compat.acall import acall
from django_spec_mcp._compat.span import span
from django_spec_mcp.handlers.carry_token import carry_token
from django_spec_mcp.handlers.impersonator_of import impersonator_of
from django_spec_mcp.handlers.judge_binding import judge_binding
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    consume_rate_limits,
    forbidden,
    prompt_get_answer,
    rate_limited,
    resolve_prompt_get,
    span_attrs,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


async def handle_prompts_get_async(
    params: dict[str, Any] | None,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """Async sibling of ``handle_prompts_get``."""
    target = resolve_prompt_get(params, context)
    if isinstance(target, JsonRpcError):
        return target
    binding, arguments_raw = target

    with span("mcp.prompts.get", attributes=span_attrs(binding.name, context)):
        allowed, required_scopes = await acall(judge_binding, binding, context.token)
        if not allowed:
            return forbidden(required_scopes)

        retry_after: int | None = await acall(
            consume_rate_limits, binding.rate_limits, context.http_request, context.token
        )
        if retry_after is not None:
            return rate_limited(retry_after)

        request = carry_token(context.http_request, context.token)
        pool: dict[str, Any] = {
            **arguments_raw,
            "request": request,
            "user": request.user,
            "impersonator": impersonator_of(context.token.user),
        }
        kwargs: dict[str, Any] = resolve_callable_kwargs(binding.render, pool)
        raw: Any = await acall(binding.render, **kwargs)

        return prompt_get_answer(binding, raw, context)


__all__ = ["handle_prompts_get_async"]
