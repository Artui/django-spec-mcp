from __future__ import annotations


class UnguardedToolWarning(UserWarning):
    """A tool, resource or prompt was registered with no MCP permissions at all."""


__all__ = ["UnguardedToolWarning"]
