from __future__ import annotations

# Time between idle keep-alive comments. The MCP spec prescribes no value;
# 15 s avoids most intermediate proxy timeouts (60 s+ idle is risky behind
# nginx / cloudflare) without flooding the connection.
DEFAULT_KEEPALIVE_INTERVAL_SECONDS: float = 15.0


__all__ = ["DEFAULT_KEEPALIVE_INTERVAL_SECONDS"]
