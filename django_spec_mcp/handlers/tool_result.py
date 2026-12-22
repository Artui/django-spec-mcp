from __future__ import annotations

from typing import Any

from django_service_specs import (
    FileResult,
    FileTooLarge,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.emptied_file import emptied_file
from django_spec_mcp.handlers.file_budget import file_budget
from django_spec_mcp.handlers.file_not_sent import file_not_sent
from django_spec_mcp.handlers.read_file import read_file
from django_spec_mcp.handlers.utils import (
    resolve_bound,
)
from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.output.build_tool_result import build_tool_result
from django_spec_mcp.output.resolve_structured_output import resolve_structured_output
from django_spec_mcp.protocol.types.tool_content_block import ToolContentBlock
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.registry.types.utils import file_content_kind
from django_spec_mcp.types.file_content_kinds import FILE_CONTENT_KINDS


def tool_result(binding: KernelToolBinding, payload: Any, *, config: MCPConfig) -> ToolResult:
    """The successful ``tools/call`` result for ``payload``; a file is read under the ceiling."""
    if isinstance(payload, FileResult):
        if binding.content_kind not in FILE_CONTENT_KINDS:
            payload.close()
            return build_error_tool_result(
                f"Tool {binding.name!r} produced a FileResult, and its spec presents no file. "
                "Present it through FilePresenter(content_type), which declares the file.",
                error_type="output_encoding",
            )
        label = f"Tool {binding.name!r}"
        kind = file_content_kind(payload.content_type or binding.content_mime_type or "")
        if kind is not binding.content_kind:
            payload.close()
            return build_error_tool_result(
                f"{label} produced a {payload.content_type!r} file, which a tool serves as "
                f"{kind.name}, where its FilePresenter declares {binding.content_kind.name}. "
                "Return a file of the presenter's kind.",
                error_type="output_encoding",
            )
        ceiling = resolve_bound(binding.max_result_bytes, config.max_result_bytes)
        envelope = _presented(binding, emptied_file(payload), config).to_dict()
        read = read_file(payload, file_budget(ceiling, envelope))
        if isinstance(read, FileTooLarge):
            note = file_not_sent(label, payload, ceiling, read)
            return ToolResult(content=[ToolContentBlock.text_block(note)])
        if isinstance(read, TypeError):
            return build_error_tool_result(f"{label}: {read}", error_type="output_encoding")
        payload = read
    elif binding.content_kind in FILE_CONTENT_KINDS:
        return build_tool_result(None, include_structured_content=False)
    return _presented(binding, payload, config)


def _presented(binding: KernelToolBinding, payload: Any, config: MCPConfig) -> ToolResult:
    """The successful ``tools/call`` result carrying ``payload`` as ``binding`` declares it."""
    _emit_output_schema, emit_structured_content = resolve_structured_output(
        include_output_schema_override=binding.include_output_schema,
        include_structured_content_override=binding.include_structured_content,
        binding_name=binding.name,
        default_output_schema=config.include_output_schema,
        default_structured_content=config.include_structured_content,
    )
    return build_tool_result(
        payload,
        include_structured_content=emit_structured_content,
        content_kind=binding.content_kind,
        content_mime_type=binding.content_mime_type,
        binding_name=binding.name,
    )


__all__ = ["tool_result"]
