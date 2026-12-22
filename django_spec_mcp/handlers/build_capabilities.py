from __future__ import annotations

from typing import Any

from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.server_capabilities import ServerCapabilities
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID


def build_capabilities(context: MCPCallContext, *, modern: bool) -> ServerCapabilities:
    """What this server can answer, from its registries."""
    extensions: dict[str, Any] = {}
    if modern and context.tasks is not None and context.task_executor is not None:
        extensions[TASKS_EXTENSION_ID] = {}

    pushes: bool = modern and context.subscriptions is not None
    return ServerCapabilities(
        tools=_capability(len(context.tools) > 0, listChanged=pushes),
        resources=_capability(len(context.resources) > 0, listChanged=pushes, subscribe=pushes),
        prompts=_capability(len(context.prompts) > 0, listChanged=pushes),
        completions={} if _has_completers(context) else None,
        extensions=extensions or None,
    )


def _capability(present: bool, **flags: bool) -> dict[str, Any] | None:
    """A capability object, or ``None`` when there is nothing behind it."""
    if not present:
        return None
    return {name: True for name, value in flags.items() if value}


def _has_completers(context: MCPCallContext) -> bool:
    """Whether any registered prompt or resource can complete an argument."""
    return any(b.completions for b in context.prompts.all()) or any(
        b.completions for b in context.resources.all()
    )


__all__ = ["build_capabilities"]
