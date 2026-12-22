from __future__ import annotations

from typing import Any

from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def resolve_task_id(params: dict[str, Any] | None) -> str | JsonRpcError:
    if not isinstance(params, dict):
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "params must be an object")
    task_id: Any = params.get("taskId")
    if not isinstance(task_id, str) or not task_id:
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS, "'taskId' is required and must be a string"
        )
    return task_id


__all__ = ["resolve_task_id"]
