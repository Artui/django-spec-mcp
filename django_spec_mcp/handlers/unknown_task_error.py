from __future__ import annotations

from typing import Any

from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def unknown_task_error(task_id: Any) -> JsonRpcError:
    """The one answer for "no such task", whatever the real reason."""
    return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, f"Unknown task: {task_id!r}")


__all__ = ["unknown_task_error"]
