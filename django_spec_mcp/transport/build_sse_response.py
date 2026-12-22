from __future__ import annotations

from django.http import StreamingHttpResponse

from django_spec_mcp.transport.default_keepalive_interval_seconds import (
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
)
from django_spec_mcp.transport.stream_events import stream_events
from django_spec_mcp.transport.types.sse_broker import SSEBroker
from django_spec_mcp.transport.types.sse_replay_buffer import SSEReplayBuffer


def build_sse_response(
    broker: SSEBroker,
    session_id: str,
    *,
    keepalive_interval: float = DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
    replay_buffer: SSEReplayBuffer | None = None,
    last_event_id: str | None = None,
    max_seconds: float | None = None,
) -> StreamingHttpResponse:
    """Build the spec-compliant ``StreamingHttpResponse`` for an SSE GET."""
    response = StreamingHttpResponse(
        stream_events(
            broker,
            session_id,
            keepalive_interval=keepalive_interval,
            replay_buffer=replay_buffer,
            last_event_id=last_event_id,
            max_seconds=max_seconds,
        ),
        content_type="text/event-stream",
    )
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


__all__ = ["build_sse_response"]
