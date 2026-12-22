from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    UNSET,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    UnknownArguments,
    UnsetType,
    spec_input_schema,
    spec_output_schema,
)

from django_spec_mcp.adapters.utils import merge_tool_annotations
from django_spec_mcp.handlers.call_context import call_context
from django_spec_mcp.protocol.types.icon import Icon
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.registry.types.utils import derived_tool_content, scope_names
from django_spec_mcp.types.task_policy import TaskPolicy
from django_spec_mcp.types.tool_content_kind import ToolContentKind


def kernel_spec_to_tool(
    spec: ServiceSpec | SelectorSpec,
    *,
    name: str,
    description: str | None,
    title: str | None,
    display_name: str | None,
    display_description: str | None,
    icons: tuple[Icon, ...],
    annotations: dict[str, Any] | None,
    meta: dict[str, Any],
    content_kind: ToolContentKind | UnsetType,
    content_mime_type: str | None | UnsetType,
    include_structured_content: bool | None,
    include_output_schema: bool | None,
    task_policy: TaskPolicy,
    invalidates: tuple[str, ...],
    invalidates_may_reveal_cut_fields: bool,
    paginate: bool,
    max_page_size: int | None | UnsetType,
    include_total: bool | UnsetType,
    max_result_bytes: int | None | UnsetType,
    dispatch_timeout: float | None | UnsetType,
    always_listed: bool,
    rate_limits: tuple[Any, ...],
    scopes: str | Sequence[str] | None,
    unknown_arguments: UnknownArguments,
    server_arguments: ServerArguments | None,
) -> KernelToolBinding:
    """Build the binding ``MCPServer.register_tool`` registers for a kernel spec."""
    _refuse_other_kinds_knobs(name, spec, invalidates, paginate, max_page_size)
    _refuse_total_off_a_page(name, paginate, include_total)
    _refuse_reveal_of_no_address(name, invalidates, invalidates_may_reveal_cut_fields)
    if unknown_arguments is UnknownArguments.PASSTHROUGH:
        raise ImproperlyConfigured(
            f"Tool {name!r}: UnknownArguments.PASSTHROUGH is not honoured by the kernel, "
            "where an argument the spec does not declare never reaches a callable. Pass "
            "UnknownArguments.IGNORE or UnknownArguments.REJECT."
        )
    spec_input_schema(
        spec, unknown_arguments=unknown_arguments, call_context=call_context(None, name)
    )
    spec_output_schema(spec, paginate=paginate)
    content_kind, content_mime_type = derived_tool_content(
        f"Tool {name!r}", spec, content_kind, content_mime_type
    )
    return KernelToolBinding(
        name=name,
        description=description,
        spec=spec,
        title=title,
        display_name=display_name,
        display_description=display_description,
        icons=icons,
        annotations=merge_tool_annotations(
            annotations,
            read_only=isinstance(spec, SelectorSpec),
            idempotent=spec.idempotent if isinstance(spec, ServiceSpec) else None,
        ),
        meta=meta,
        content_kind=content_kind,
        content_mime_type=content_mime_type,
        include_structured_content=include_structured_content,
        include_output_schema=include_output_schema,
        task_policy=task_policy,
        invalidates=invalidates,
        invalidates_may_reveal_cut_fields=invalidates_may_reveal_cut_fields,
        paginate=paginate,
        max_page_size=max_page_size,
        include_total=include_total,
        max_result_bytes=max_result_bytes,
        dispatch_timeout=dispatch_timeout,
        always_listed=always_listed,
        rate_limits=rate_limits,
        scopes=scope_names(f"Tool {name!r}", scopes),
        unknown_arguments=unknown_arguments,
        server_arguments=server_arguments or ServerArguments(),
    )


def _refuse_other_kinds_knobs(
    name: str,
    spec: ServiceSpec | SelectorSpec,
    invalidates: tuple[str, ...],
    paginate: bool,
    max_page_size: int | None | UnsetType,
) -> None:
    """Refuse a knob that belongs to the other kind of tool."""
    pages: bool = paginate or max_page_size is not UNSET
    if isinstance(spec, ServiceSpec):
        if pages:
            raise ImproperlyConfigured(
                f"Tool {name!r}: paginate and max_page_size belong to a LIST selector "
                "tool; a service tool's result is never paginated."
            )
        return
    if invalidates:
        raise ImproperlyConfigured(
            f"Tool {name!r}: invalidates belongs to a service tool; a selector tool "
            "reads and changes nothing."
        )
    if pages and spec.kind is not SelectorKind.LIST:
        raise ImproperlyConfigured(
            f"Tool {name!r}: paginate and max_page_size belong to a LIST selector "
            "tool; a RETRIEVE answers one row."
        )


def _refuse_total_off_a_page(name: str, paginate: bool, include_total: bool | UnsetType) -> None:
    """Refuse ``include_total`` on a tool with no page to count; ``paginate`` is LIST-only."""
    if include_total is not UNSET and not paginate:
        raise ImproperlyConfigured(
            f"Tool {name!r}: include_total belongs to a LIST selector tool registered "
            "with paginate=True; only a page carries a total."
        )


def _refuse_reveal_of_no_address(name: str, invalidates: tuple[str, ...], reveals: bool) -> None:
    """Refuse ``invalidates_may_reveal_cut_fields`` that is no bool or has no address."""
    if not isinstance(reveals, bool):
        raise ImproperlyConfigured(
            f"Tool {name!r}: invalidates_may_reveal_cut_fields must be a bool, not "
            f"{reveals!r}; only True opts in to revealing a cut field's value."
        )
    if reveals and not invalidates:
        raise ImproperlyConfigured(
            f"Tool {name!r}: invalidates_may_reveal_cut_fields belongs to a service tool "
            "registered with invalidates=; no other tool announces an address."
        )


__all__ = ["kernel_spec_to_tool"]
