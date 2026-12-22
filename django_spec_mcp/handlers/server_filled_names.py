from __future__ import annotations

from typing import Final

# What a prompt and a completion are handed by the server, whatever a client sends.
SERVER_FILLED_NAMES: Final[tuple[str, ...]] = ("request", "user", "impersonator")

__all__ = ["SERVER_FILLED_NAMES"]
