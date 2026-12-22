from __future__ import annotations

from dataclasses import dataclass

from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext


@dataclass(frozen=True)
class KernelInputRound:
    """The round an ``AdditionalInputRequired`` can ask its question in."""

    prior: ResolvedInput
    context: MCPCallContext
    admitted: frozenset[str]
    """The argument names an answer may be given under (``admitted_arguments``)."""


__all__ = ["KernelInputRound"]
