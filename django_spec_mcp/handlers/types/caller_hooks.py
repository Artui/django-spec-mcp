from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from django.http import HttpRequest

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


@dataclass(frozen=True)
class CallerHooks:
    """The callables a server asks about each caller, ``None`` where it was given none."""

    call_context_base: Callable[[HttpRequest, TokenInfo], Mapping[str, Any]] | None = None
    tool_gate: Callable[[KernelToolBinding, Mapping[str, Any]], bool] | None = None
    result_cut: (
        Callable[[KernelToolBinding | KernelResourceBinding, Any, Mapping[str, Any]], Any] | None
    ) = None


__all__ = ["CallerHooks"]
