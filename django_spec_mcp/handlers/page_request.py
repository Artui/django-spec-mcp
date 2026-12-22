from __future__ import annotations

from typing import Any

from django_service_specs import (
    DEFAULT_PAGE_SIZE,
    PAGING_ARGUMENTS,
)

from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.types.kernel_page_request import KernelPageRequest
from django_spec_mcp.handlers.utils import (
    includes_total,
    resolve_bound,
)
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def page_request(
    binding: KernelToolBinding, arguments: dict[str, Any], config: MCPConfig
) -> tuple[dict[str, Any], KernelPageRequest | None]:
    """Split a paginated ``LIST`` tool's ``page`` / ``limit`` off its arguments."""
    if not binding.paginate:
        return arguments, None
    remaining = {name: value for name, value in arguments.items() if name not in PAGING_ARGUMENTS}
    return remaining, KernelPageRequest(
        page=_coerce_int(arguments.get("page"), default=1),
        limit=_coerce_int(arguments.get("limit"), default=DEFAULT_PAGE_SIZE),
        max_page_size=resolve_bound(binding.max_page_size, config.max_page_size),
        include_total=includes_total(binding, config),
    )


def _coerce_int(value: Any, *, default: int) -> int:
    """``value`` as an int, or ``default`` for anything that is not one."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


__all__ = ["page_request"]
