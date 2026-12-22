from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.utils import (
    validation_error_data,
)
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode


def invalid_arguments_error(
    detail: Any, arguments: Mapping[str, Any], config: MCPConfig
) -> JsonRpcError:
    """The ``-32602`` a ``resources/read`` answers for arguments it refuses."""
    return JsonRpcError(
        JsonRpcErrorCode.INVALID_PARAMS,
        "Invalid arguments",
        data=json.loads(
            json.dumps(
                validation_error_data(
                    detail, arguments, include_value=config.include_validation_value
                ),
                default=str,
            )
        ),
    )


__all__ = ["invalid_arguments_error"]
