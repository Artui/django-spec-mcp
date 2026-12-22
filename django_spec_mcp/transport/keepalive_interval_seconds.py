from __future__ import annotations

from django_spec_mcp.transport.default_keepalive_interval_seconds import (
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
)


def keepalive_interval_seconds() -> float:
    """The idle keep-alive period shared by both SSE surfaces."""
    return DEFAULT_KEEPALIVE_INTERVAL_SECONDS


__all__ = ["keepalive_interval_seconds"]
