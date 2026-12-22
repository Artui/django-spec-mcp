from __future__ import annotations

from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID


def missing_capability_error() -> JsonRpcError:
    """The ``-32021`` a non-declaring client gets from anything task-shaped."""
    return JsonRpcError(
        JsonRpcErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY,
        "Missing required client capability",
        data={"requiredCapabilities": {"extensions": {TASKS_EXTENSION_ID: {}}}},
    )


__all__ = ["missing_capability_error"]
