from __future__ import annotations

from django_service_specs import (
    DispatchError,
    InvalidArguments,
    ServiceError,
)

from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.invalid_arguments_error import invalid_arguments_error
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError


def resource_refusal(exc: DispatchError | ServiceError, scene: KernelRefusalScene) -> JsonRpcError:
    """A kernel refusal on ``resources/read``, where there is no ``isError`` result."""
    if isinstance(exc, InvalidArguments):
        return invalid_arguments_error(exc.detail, scene.arguments, scene.config)
    answer = answer_kernel_refusal(exc, scene)
    if isinstance(answer, JsonRpcError):
        return answer
    raise exc


__all__ = ["resource_refusal"]
