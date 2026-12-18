from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    UNSET,
    AudienceProjection,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    UnknownArguments,
    UnsetType,
    audience_projection_for_spec,
)

from django_spec_mcp.protocol.types.icon import Icon
from django_spec_mcp.registry.types.utils import (
    check_tool_file,
    scope_names,
    validate_content_kind,
)
from django_spec_mcp.types.task_policy import TaskPolicy
from django_spec_mcp.types.tool_content_kind import ToolContentKind


@dataclass(frozen=True)
class KernelToolBinding:
    """All wiring for one MCP tool whose operation is a kernel spec.

    ``spec`` is a ``django_service_specs`` ``ServiceSpec`` or ``SelectorSpec``, and
    its class says which kind of tool this is: a service tool runs a mutation, a
    selector tool reads. The call goes through the kernel's ``dispatch`` /
    ``adispatch``, and the advertised schemas are the kernel's own
    ``spec_caller_input_schema`` / ``spec_output_schema``, so the arguments a service
    tool takes are the spec's parameters, spread at the top level of
    ``arguments`` rather than nested under a ``data`` key.

    Every other field is a fact of the MCP binding rather than of the operation:
    the scope gate (``scopes``), ``rate_limits``, ``server_arguments``,
    ``task_policy``, ``invalidates``, ``dispatch_timeout``,
    ``denials_as_tool_errors`` and ``max_result_bytes`` are read by the
    ``tools/call`` shell around the dispatch, never by the spec.
    """

    name: str
    description: str | None
    spec: ServiceSpec | SelectorSpec
    title: str | None = None
    display_name: str | None = None
    """Consumer-only label, **never emitted on the MCP wire**, so a downstream
    library can render a richer label than the protocol ``title``."""

    display_description: str | None = None
    """Consumer-only blurb, the sibling of ``display_name`` and likewise
    never emitted on the MCP wire."""

    icons: tuple[Icon, ...] = ()
    annotations: dict[str, Any] = field(default_factory=dict)
    # A free-form dict, because ``_meta`` is MCP's open extension namespace.
    meta: dict[str, Any] = field(default_factory=dict)
    content_kind: ToolContentKind = ToolContentKind.TEXT
    """What the result's ``content`` holds; a file's kind is its spec's, checked here.

    A spec presenting through ``FilePresenter`` takes ``IMAGE``, ``AUDIO`` or
    ``RESOURCE`` with the presenter's type as ``content_mime_type``; a
    disagreeing declaration, or a file kind over a spec presenting no file, is
    refused when the binding is built. ``register_tool`` derives both."""
    content_mime_type: str | None = None
    include_structured_content: bool | None = None
    include_output_schema: bool | None = None
    invalidates: tuple[str, ...] = ()
    """Service tools only: URI templates naming the resources a successful call
    changed.

    Published as ``notifications/resources/updated`` once the transaction
    commits, so subscribers re-read. Same ``{var}`` syntax as a resource's
    ``uri_template``, rendered against the result merged with the call's
    arguments:

        invalidates=("invoices://{pk}", "invoices://")

    **Name the collection too if you want it watched.** Topic matching is
    exact: a prefix rule would match ``invoices://1`` against
    ``invoices://11`` and miss a tenant-scoped scheme entirely.

    Only calls that go through this server fire it. A management command, a
    Celery job or an admin edit changes the same rows and publishes nothing;
    ``MCPServer.notify_resource_updated`` covers those."""
    invalidates_may_reveal_cut_fields: bool = False
    """Whether the ``invalidates`` addresses are rendered from the result before the
    server's ``result_cut``, so that **one may reveal a field the cut withheld** to
    whoever watches it. Off, they are rendered from the result as sent. The caller's
    own answer is cut either way."""
    paginate: bool = False
    """``LIST`` selector tools only: serve the result a page at a time, under
    the model-supplied ``page`` and ``limit``."""
    max_page_size: int | None | UnsetType = UNSET
    """``LIST`` selector tools only: the per-tool ceiling on the model-supplied
    ``limit``. ``UNSET`` defers to the server's ``MAX_PAGE_SIZE``, ``None``
    serves any ``limit`` the model asks for.

    Only meaningful with ``paginate=True``: an unpaginated selector has no
    ``limit`` to clamp, and clamping its result would drop rows with nothing in
    the payload to say so (see ``UnboundedListWarning``)."""
    include_total: bool | UnsetType = UNSET
    """``paginate=True`` tools only: whether the page carries ``total``, the rows
    matched across every page, and the ``outputSchema`` requires it. ``UNSET``
    defers to the server's ``INCLUDE_TOTAL``."""
    max_result_bytes: int | None | UnsetType = UNSET
    dispatch_timeout: float | None | UnsetType = UNSET
    denials_as_tool_errors: bool | UnsetType = UNSET
    """Whether this tool answers a refusal after its ``scopes`` check as a
    ``permission_denied`` result rather than ``-32006``. ``UNSET`` defers to the
    server's ``DENIALS_AS_TOOL_ERRORS``."""
    always_listed: bool = False
    """Keep this tool in ``tools/list`` whatever would otherwise leave it out:
    ``FILTER_LISTINGS_BY_PERMISSIONS`` dropping it because its spec's checks
    refuse the caller, or an operation-scope condition in the spec's
    ``affordances`` that is unmet right now, which leaves a tool out with or
    without that setting (``test_always_listed_keeps_an_unavailable_tool``). A
    discovery aid for a tool the caller can see but not run: the condition is
    not asked at list time at all, and ``tools/call`` still refuses the call
    (``test_an_always_listed_tool_still_refuses_a_call_failing_its_shape``)."""
    rate_limits: tuple[Any, ...] = ()
    scopes: tuple[str, ...] | None = None
    """The OAuth scopes a caller's token must carry, every one of them.

    ``None`` is no scope gate. Judged by ``handlers.utils.scope_verdict``, so a
    token missing one is answered ``-32006`` with every declared scope in
    ``requiredScopes``, not only the missing ones, as the scope gate is answered
    on every other binding. An empty
    tuple is refused when the binding is built, by hand or by the registrar: it
    would read as a gate and admit every caller."""
    unknown_arguments: UnknownArguments = UnknownArguments.REJECT
    """Handed to the kernel's ``dispatch`` as ``unknown_arguments=``, and read by
    ``spec_caller_input_schema`` so the advertised schema is closed exactly when the
    call refuses an undeclared key."""
    server_arguments: ServerArguments = field(default_factory=ServerArguments)
    """Declared parameters the server answers for, so no caller does.

    The kernel's [`ServerArguments`][django_service_specs.ServerArguments],
    given as ``server_arguments=`` at registration. Its ``values`` are supplied
    on every call and outrank the caller's; its ``withheld`` names are taken
    from no one, so the callable's own default answers. Each is left out of the
    advertised ``inputSchema``, and the caller's value for it is dropped before
    anything reads the arguments (``handlers.utils.apply_tool_server_arguments``).
    Checked against the spec when the binding is registered
    (``ToolRegistry.register``)."""
    task_policy: TaskPolicy = TaskPolicy.FORBIDDEN
    """Whether a call is answered with a task handle instead of a result. See
    [`TaskPolicy`][django_spec_mcp.types.TaskPolicy]. Read by ``maybe_create_task``, which asks
    a kernel spec's own checks before it creates the task; the worker runs the
    call, under either policy, through the same ``dispatch`` an inline call takes."""
    displaced: tuple[ServiceSpec | SelectorSpec, ...] = ()
    """The specs a ``SpecRegistry.replace`` displaced from this tool's entry, oldest first,
    so a link to one of them names this tool (``register_tools`` sets it)."""
    unguarded: bool = field(default=False, init=False)
    """Whether a call runs the spec without a permission check.

    Set only by the registrar, when it registers a spec declaring
    ``permissions=None`` with ``REQUIRE_TOOL_PERMISSIONS`` off, so nothing can set
    it at construction: a binding built by hand stays unmarked, and the kernel's
    dispatch refuses its unguarded spec
    (``test_a_handbuilt_unguarded_kernel_tool_is_never_called``)."""

    def __post_init__(self) -> None:
        # Each conjunct is held by a test of its own.
        if self.include_output_schema is True and self.include_structured_content is False:
            raise ImproperlyConfigured(
                f"Tool {self.name!r}: include_output_schema=True is incompatible "
                "with include_structured_content=False. The MCP spec requires that "
                "any tool advertising outputSchema also return conforming "
                "structuredContent. Set one of them differently."
            )
        validate_content_kind(
            name=self.name,
            content_kind=self.content_kind,
            content_mime_type=self.content_mime_type,
            include_structured_content=self.include_structured_content,
            include_output_schema=self.include_output_schema,
        )
        check_tool_file(f"Tool {self.name!r}", self.spec, self.content_kind, self.content_mime_type)
        object.__setattr__(self, "scopes", scope_names(f"Tool {self.name!r}", self.scopes))

    @property
    def is_selector(self) -> bool:
        """Whether this is a selector tool, a read, rather than a service tool."""
        return isinstance(self.spec, SelectorSpec)

    @property
    def kind(self) -> SelectorKind | None:
        """A selector tool's ``RETRIEVE`` / ``LIST``; ``None`` for a service tool."""
        return self.spec.kind if isinstance(self.spec, SelectorSpec) else None

    @cached_property
    def audience_projection(self) -> AudienceProjection:
        """The spec's resolved audience markings, derived once per binding.

        The kernel's own ``audience_projection_for_spec``, so the projected
        payload and the advertised ``outputSchema`` read the same markings."""
        return audience_projection_for_spec(self.spec, name=f"Tool {self.name!r}")


__all__ = ["KernelToolBinding"]
