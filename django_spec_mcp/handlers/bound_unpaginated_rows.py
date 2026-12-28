from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from itertools import islice
from typing import Any

from django_service_specs import (
    DispatchResult,
    SelectorKind,
    is_queryset,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.answer_mapped_exception import answer_mapped_exception
from django_spec_mcp.handlers.exception_handler_for import exception_handler_for
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.handlers.types.kernel_page_request import KernelPageRequest
from django_spec_mcp.handlers.utils import (
    resolve_bound,
)
from django_spec_mcp.observability.get_logger import get_logger
from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding

# The name operators already filter on, from before this module was split out.
logger = get_logger("django_spec_mcp.handlers.kernel_utils")


def bound_unpaginated_rows(
    binding: KernelToolBinding,
    result: DispatchResult,
    page: KernelPageRequest | None,
    config: MCPConfig,
    *,
    sent: Mapping[str, Any],
    exception_map: Mapping[type[Exception], ExceptionHandler],
    span: Any = None,
) -> DispatchResult | ToolResult:
    """``result`` with an unpaginated ``LIST`` tool's rows taken up to the row ceiling."""
    max_rows = resolve_bound(binding.max_page_size, config.max_page_size)
    if page is not None or binding.kind is not SelectorKind.LIST or max_rows is None:
        return result
    rows: Any = result.value
    try:
        window: Any = (
            rows[: max_rows + 1] if is_queryset(rows) else list(islice(rows, max_rows + 1))
        )
        over_the_ceiling = len(window) > max_rows
    except Exception as exc:
        handler = exception_handler_for(exc, exception_map)
        if handler is None:
            raise
        return answer_mapped_exception(
            handler, exc, tool=binding.name, arguments=sent, config=config, span=span
        )
    if over_the_ceiling:
        return _over_row_ceiling(binding, max_rows)
    return replace(result, value=window)


def _over_row_ceiling(binding: KernelToolBinding, max_rows: int) -> ToolResult:
    """The refusal of an unpaginated result carrying more rows than the ceiling."""
    logger.warning(
        "Row bound exceeded: unpaginated tool %r resolved more than the %d row ceiling",
        binding.name,
        max_rows,
    )
    return build_error_tool_result(
        f"Tool {binding.name!r} is unpaginated and resolved more than this server's "
        f"{max_rows} row ceiling. Narrow the request (add or tighten a filter) and "
        "call again. The result was not truncated: an unpaginated payload carries "
        "nothing to say rows were dropped, so a partial one would look complete. "
        "Registering the tool with paginate=True lets it be read a page at a time.",
        error_type="result_too_large",
    )


__all__ = ["bound_unpaginated_rows"]
