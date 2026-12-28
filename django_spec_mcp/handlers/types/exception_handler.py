from __future__ import annotations

from collections.abc import Callable

from django_spec_mcp.protocol.types.tool_result import ToolResult

ExceptionHandler = Callable[..., ToolResult]
"""What an ``MCPServer(exception_map=...)`` entry maps an exception type to.

Called as ``handler(exc)``, and returns the tool's result, so the caller still gets a
well-formed ``tools/call`` response. Synchronous on both transports: the async one
runs it off the event loop, so it may read the database.

A handler that declares either keyword is handed it too:

- ``tool``: the name of the tool that was called.
- ``arguments``: the arguments of the call, as the caller sent them. What the caller
  sent and nothing else, by name, in a read-only mapping. A value the server binds is
  never in it, and neither is a default or a seed. An argument the call goes on to drop
  or refuse still is, so a name the server binds holds the caller's own value when it
  sent one: never read who the caller is, or what it may reach, from here."""


__all__ = ["ExceptionHandler"]
