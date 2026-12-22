from __future__ import annotations

from time import monotonic
from typing import Any

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.handlers.runs_inline import runs_inline
from django_spec_mcp.handlers.types.admitted_call import AdmittedCall
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    resolve_bound,
    run_with_deadline,
    time_left,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.transport.preflight_admission import preflight_admission


async def preflight_in_time(
    params: dict[str, Any], context: MCPCallContext
) -> JsonRpcError | dict[str, Any] | AdmittedCall | None:
    """``preflight_admission`` in a thread, an inline call's within the tool's own deadline."""
    binding: Any = context.tools.get(params["name"])
    asked = acall(preflight_admission, "tools/call", params, context)
    if not runs_inline(binding, context):
        return await asked
    deadline = resolve_bound(binding.dispatch_timeout, context.config.dispatch_timeout)
    started = monotonic()
    try:
        return await run_with_deadline(asked, time_left(deadline, context))
    finally:
        context.entries.spent += monotonic() - started


__all__ = ["preflight_in_time"]
