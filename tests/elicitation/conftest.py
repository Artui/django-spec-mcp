from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.http import HttpRequest
from django_service_specs import (
    AdditionalInputRequired,
    DataclassValidator,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.transport.in_memory_session_store import InMemorySessionStore

TOOL: str = "rows.delete"


@dataclass
class DeleteRows:
    """What ``rows.delete`` takes: the count, and the two answers it may ask for.

    Both answers are declared like any argument, with the defaults that make
    them optional, because the answer comes back as an ordinary argument and
    the closed argument set admits only what the spec declares.
    """

    count: int
    confirmed: bool = False
    reason: str = ""


def delete_rows_kernel(*, count: int, confirmed: bool = False, reason: str = "") -> dict[str, Any]:
    """A service that asks to confirm a large delete, and for a reason on a larger one."""
    if count > 100 and not confirmed:
        raise AdditionalInputRequired(
            f"{count} rows match. Confirm to proceed.",
            schema={"confirmed": {"type": "boolean"}},
        )
    if count > 1000 and not reason:
        raise AdditionalInputRequired(
            "Deleting more than 1000 rows needs a reason.",
            schema={"reason": {"type": "string", "title": "Why?"}},
        )
    return {"deleted": count, "confirmed": confirmed, "reason": reason}


def vague_kernel(*, count: int, confirmed: bool = False, reason: str = "") -> dict[str, Any]:  # noqa: ARG001
    """A service that asks for input it cannot describe in a schema."""
    raise AdditionalInputRequired("This needs something I cannot describe.")


@dataclass
class Profile:
    name: str


@dataclass
class AboutYou:
    """What ``rows.unrenderable`` takes: the count, and the object it asks for."""

    count: int
    profile: Profile | None = None


def unrenderable_kernel(*, count: int, profile: Profile | None = None) -> dict[str, Any]:  # noqa: ARG001
    """A service that asks for an argument it declares, in a shape no form can render."""
    raise AdditionalInputRequired(
        "Tell me about yourself.",
        schema={"profile": {"type": "object", "properties": {"name": {"type": "string"}}}},
    )


def build_kernel_server() -> MCPServer:
    """The elicitation server: the delete, vague and unrenderable tools, as kernel specs."""
    built = MCPServer(
        name="elicitation-kernel",
        auth_backend=AllowAnyBackend(),
        session_store=InMemorySessionStore(),
    )
    for name, service, takes, description in (
        (TOOL, delete_rows_kernel, DeleteRows, "Delete rows."),
        ("rows.vague", vague_kernel, DeleteRows, "Needs something unnamed."),
        ("rows.unrenderable", unrenderable_kernel, AboutYou, "Asks for a shape no form can hold."),
    ):
        built.register_tool(
            ServiceSpec(
                service=service,
                validator=DataclassValidator(takes),
                permissions=[Unrestricted()],
                atomic=False,
            ),
            name=name,
            description=description,
        )
    return built


def context(
    server: MCPServer,
    *,
    capabilities: dict[str, Any] | None = None,
    protocol_version: str = "2026-07-28",
    user: Any = None,
    **config_overrides: Any,
) -> MCPCallContext:
    """A modern request context that can be asked, unless told otherwise."""
    http_request = HttpRequest()
    http_request.method = "POST"
    return MCPCallContext(
        http_request=http_request,
        token=TokenInfo(user=user),
        tools=server.tools,
        resources=server.resources,
        prompts=server.prompts,
        protocol_version=protocol_version,
        client_capabilities={"elicitation": {}} if capabilities is None else capabilities,
        config=build_mcp_config(**config_overrides) if config_overrides else server._config,
    )


__all__ = [
    "TOOL",
    "AboutYou",
    "DeleteRows",
    "build_kernel_server",
    "context",
    "delete_rows_kernel",
    "unrenderable_kernel",
    "vague_kernel",
]
