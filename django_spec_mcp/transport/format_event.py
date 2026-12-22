from __future__ import annotations

import json
from typing import Any


def format_event(payload: Any, *, event_id: str | None = None) -> bytes:
    """Encode a single JSON-RPC payload as one SSE event."""
    body: str = json.dumps(payload, separators=(",", ":"))
    if event_id is None:
        return f"data: {body}\n\n".encode()
    return f"id: {event_id}\ndata: {body}\n\n".encode()


__all__ = ["format_event"]
