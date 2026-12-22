from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from django_spec_mcp.transport.default_keepalive_interval_seconds import (
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
)
from django_spec_mcp.transport.format_event import format_event
from django_spec_mcp.transport.types.sse_broker import SSEBroker
from django_spec_mcp.transport.types.sse_replay_buffer import SSEReplayBuffer


async def stream_events(
    broker: SSEBroker,
    session_id: str,
    *,
    keepalive_interval: float = DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
    replay_buffer: SSEReplayBuffer | None = None,
    last_event_id: str | None = None,
    max_seconds: float | None = None,
) -> AsyncIterator[bytes]:
    """Async generator that yields SSE bytes for one session's stream."""
    queue: asyncio.Queue[Any] = broker.subscribe(session_id)
    deadline: float | None = (
        None if max_seconds is None else asyncio.get_running_loop().time() + max_seconds
    )
    try:
        yield b": stream open\n\n"
        if replay_buffer is not None and last_event_id is not None:
            async for event_id, payload in replay_buffer.replay(  # pragma: no branch
                session_id, last_event_id
            ):
                yield format_event(payload, event_id=event_id)
        while True:
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                yield b": stream closed\n\n"
                return
            try:
                payload: Any = await asyncio.wait_for(queue.get(), timeout=keepalive_interval)
            except TimeoutError:
                yield b": keepalive\n\n"
                continue
            if (
                replay_buffer is not None
                and isinstance(payload, dict)
                and "_mcp_event_id" in payload
                and "_mcp_payload" in payload
            ):
                yield format_event(payload["_mcp_payload"], event_id=payload["_mcp_event_id"])
            else:
                yield format_event(payload)
    finally:
        broker.unsubscribe(session_id, queue)


__all__ = ["stream_events"]
