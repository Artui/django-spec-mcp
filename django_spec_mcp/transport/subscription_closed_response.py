from __future__ import annotations

from typing import Any

from django_spec_mcp.protocol.types.json_rpc_response import JsonRpcResponse
from django_spec_mcp.types.subscription_id_meta_key import SUBSCRIPTION_ID_META_KEY


def subscription_closed_response(request_id: Any) -> dict[str, Any]:
    """The result that ends a subscription the *server* tore down."""
    return JsonRpcResponse(
        id=request_id,
        result={"_meta": {SUBSCRIPTION_ID_META_KEY: request_id}},
    ).to_dict()


__all__ = ["subscription_closed_response"]
