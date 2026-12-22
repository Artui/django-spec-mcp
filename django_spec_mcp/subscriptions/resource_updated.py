from __future__ import annotations

from typing import Any

from django_spec_mcp.types.jsonrpc_version import JSONRPC_VERSION
from django_spec_mcp.types.resource_updated_method import RESOURCE_UPDATED_METHOD


def resource_updated(uri: str) -> dict[str, Any]:
    """The ``notifications/resources/updated`` frame for one URI."""
    return {
        "jsonrpc": JSONRPC_VERSION,
        "method": RESOURCE_UPDATED_METHOD,
        "params": {"uri": uri},
    }


__all__ = ["resource_updated"]
