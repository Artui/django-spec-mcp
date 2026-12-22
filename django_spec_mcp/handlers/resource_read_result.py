from __future__ import annotations

from dataclasses import replace
from typing import Any

from django_service_specs import (
    DispatchResult,
    FileResult,
    FileTooLarge,
)

from django_spec_mcp.handlers.file_budget import file_budget
from django_spec_mcp.handlers.file_not_sent import file_not_sent
from django_spec_mcp.handlers.read_file import read_file
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import (
    resource_answer_body,
    resource_ceiling,
    resource_not_found_code,
    resource_read_answer,
)
from django_spec_mcp.output.encode_resource_contents import encode_resource_contents
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.resource_contents import ResourceContents
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.resource_encoding import ResourceEncoding

# What a kernel resource's wrong-typed body is blamed on: ``present`` hands the
# presenter's answer through unchanged, or the selector's value when the spec
# declares no presenter, so one of the two returned it.
_PRESENTED_BY: str = "the spec's presenter (or its selector, when it declares none)"


def resource_read_result(
    binding: KernelResourceBinding,
    uri: str,
    result: DispatchResult,
    payload: Any,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """The ``resources/read`` answer for a kernel resource's dispatch ``result``."""
    if result.kind == "not_found":
        return JsonRpcError(
            resource_not_found_code(context.protocol_version),
            f"Resource not found: {uri!r}",
            data={"uri": uri},
        )
    media_type: str | None = None
    if isinstance(payload, FileResult):
        if binding.encoding is not ResourceEncoding.BLOB:
            payload.close()
            return JsonRpcError(
                JsonRpcErrorCode.INTERNAL_ERROR,
                f"Resource {binding.name!r} produced a FileResult, and its spec presents no "
                "file. Present it through FilePresenter(content_type), which declares the file.",
            )
        media_type = payload.content_type
        ceiling = resource_ceiling(binding, context.config)
        empty = _blob_contents(b"", binding, uri, media_type)
        envelope = resource_answer_body(empty, binding, context)
        read = read_file(payload, file_budget(ceiling, envelope))
        if isinstance(read, FileTooLarge):
            note = file_not_sent(f"Resource {uri!r}", payload, ceiling, read)
            text = ResourceContents(uri=uri, mime_type="text/plain", text=note, meta=empty.meta)
            return resource_read_answer(text, binding, uri, context)
        if isinstance(read, TypeError):
            return JsonRpcError(JsonRpcErrorCode.INTERNAL_ERROR, f"Resource {uri!r}: {read}")
        payload = read.content
    contents = encode_resource_contents(payload, binding=binding, uri=uri, producer=_PRESENTED_BY)
    if isinstance(contents, JsonRpcError):
        return contents
    if media_type is not None:
        contents = replace(contents, mime_type=media_type)
    return resource_read_answer(contents, binding, uri, context)


def _blob_contents(
    data: bytes, binding: KernelResourceBinding, uri: str, media_type: str | None
) -> ResourceContents:
    """The ``contents`` block a file resource answers for ``data``."""
    contents = encode_resource_contents(data, binding=binding, uri=uri, producer=_PRESENTED_BY)
    assert isinstance(contents, ResourceContents)  # noqa: S101 — bytes under BLOB always encode
    return contents if media_type is None else replace(contents, mime_type=media_type)


__all__ = ["resource_read_result"]
