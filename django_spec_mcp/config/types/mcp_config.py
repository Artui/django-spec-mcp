from __future__ import annotations

from dataclasses import dataclass, field

from django_spec_mcp.schema.output_schema_memo import OutputSchemaMemo
from django_spec_mcp.types.modern_protocol_versions import MODERN_PROTOCOL_VERSIONS


@dataclass(frozen=True)
class MCPConfig:
    """A server's resolved scalar configuration."""

    protocol_versions: tuple[str, ...]
    """Supported versions, most-preferred first, across both eras. One list
    rather than two: a version belongs to exactly one era, so splitting the
    setting would let a project configure a contradiction."""

    require_protocol_version_header: bool
    """Whether a non-``initialize`` request must carry a supported
    ``MCP-Protocol-Version``. Present-but-unsupported is rejected either way."""

    sessions_enabled: bool
    """Whether the legacy era mints and requires an ``Mcp-Session-Id``.
    ``False`` is conformant, not a fallback: both legacy revisions say a server
    **MAY** assign one. The modern era is sessionless and ignores this."""

    include_structured_content: bool
    """Whether successful ``tools/call`` results carry ``structuredContent``.
    Per-binding overrides win."""

    include_output_schema: bool
    """Whether ``tools/list`` descriptors carry an ``outputSchema``. Advertising
    one while suppressing ``structuredContent`` violates the spec and is
    rejected at request time. Per-binding overrides win."""

    allowed_origins: tuple[str, ...]
    """``Origin`` allowlist. Empty rejects every cross-origin request; the MCP
    spec makes this check mandatory."""

    max_request_bytes: int
    """Request-body ceiling; larger bodies get a ``413`` before parsing."""

    max_progress_notifications: int
    """Ceiling on ``notifications/progress`` frames for one request. Past it
    reports are dropped; the dispatch and final response are untouched."""

    max_result_bytes: int | None
    """Ceiling on one tool result or resource read, measured on the encoded wire
    payload, so an object result's ``structuredContent`` + text-mirror double
    emission counts once each and a scalar's text block alone once. Over it the call
    returns ``isError``, never a truncated payload. ``None`` disables; per-binding overrides win."""

    max_page_size: int | None
    """Ceiling on a ``paginate=True`` selector tool's model-supplied ``limit``,
    advertised as ``maximum`` and clamped at dispatch. ``None`` disables;
    per-binding overrides win."""

    dispatch_timeout: float | None
    """Wall-clock ceiling, in seconds, on one dispatch. **Async transport only**,
    and it does **not** reclaim the worker — a thread in a driver's socket read
    is not interruptible. On ``tools/call`` the ``call_context_base`` and ``tool_gate``
    hooks share it, held to this value alone; the other methods that ask a hook are held to
    it when one is set. ``None`` disables; per-binding overrides
    win for the dispatch."""

    page_size: int
    """Maximum items per list-style call. Clients page with the opaque
    ``cursor``."""

    include_validation_value: bool
    """Whether validation errors echo the offending ``arguments`` under
    ``data.value``. Off by default — the dict can carry PII or secrets."""

    record_service_exceptions: bool
    """Whether a ``ServiceError`` is recorded on the active OpenTelemetry span.
    ``ServiceValidationError`` never is — client input failure, not a fault."""

    filter_listings_by_permissions: bool
    """Whether list-style calls hide bindings whose ``permissions`` deny the caller.
    Per-binding ``always_listed=True`` opts back in. A tool whose operation-scope
    ``affordances`` condition is unmet is left out of ``tools/list`` whatever
    this says."""

    require_tool_permissions: bool
    """Whether registering a tool with no permissions raises instead of warning.
    Read at *registration* time, not per request."""

    require_tool_descriptions: bool
    """Whether registering a tool with no description raises instead of warning.
    Read at *registration* time, not per request."""

    require_list_pagination: bool
    """Whether registering an unpaginated LIST selector tool raises instead of
    warning. Read at *registration* time, not per request."""

    catalog_cache_ttl_ms: int
    """How long a client may cache a catalog result — ``server/discover`` and
    the four list methods. ``0`` means "re-fetch every time"."""

    resource_cache_ttl_ms: int
    """The same, for ``resources/read``. A resource body is whatever a selector
    just produced, so a static one opts in with ``cache_ttl_ms=`` instead."""

    task_ttl_ms: int | None
    """How long a created task stays readable. Reported as ``ttlMs`` and
    enforced by the store, so it is both a promise and a bound. ``None`` means
    tasks accumulate until something else evicts them — sound only for a store
    that expires entries itself; the cache-backed one falls back to a week."""

    task_poll_interval_ms: int | None
    """How often the server suggests a client polls ``tasks/get``, or ``None``
    to omit the hint. Advisory: the spec has clients *SHOULD* honour it."""

    subscription_max_seconds: float | None
    """How long one subscription stream may stay open, or ``None`` for no cap.
    Doubles as the re-authorization interval: permissions are checked once, at
    open, so this bounds how long a revoked principal keeps receiving signals."""

    max_concurrent_subscriptions: int | None
    """Ceiling on concurrent subscription streams **per worker**, or ``None``.
    Each parks an ASGI task for its lifetime, so this is what stops an
    authenticated caller exhausting the worker pool."""

    sse_stream_max_seconds: float | None
    """How long one GET session stream may stay open, or ``None`` for no cap.
    The session stream's counterpart to ``subscription_max_seconds``, and it
    bounds the same thing: authentication is checked once, when the stream
    opens, so this is how long a revoked principal can keep receiving a
    session's pushes. An SSE client reconnects on its own, and with a replay
    buffer wired in the reconnect is gapless."""

    max_concurrent_sse_streams: int | None
    """Ceiling on concurrent GET session streams **per worker**, or ``None``.
    Each parks an ASGI task for its lifetime and minting sessions is
    uncapped, so without this an authenticated caller exhausts the worker pool
    by opening one stream per session it minted."""

    input_request_ttl_seconds: int
    """How long a ``requestState`` stays redeemable. Bounds the replay window on
    the one value here that travels through the client and comes back trusted."""

    max_input_rounds: int
    """How many elicitation rounds one call may take before it fails instead of
    asking again, for a service whose condition the answer never clears."""

    include_total: bool = False
    """Whether a ``paginate=True`` tool's page carries ``total``, the rows matched
    across every page, after ``hasNext``, and its ``outputSchema`` requires it.
    From the count the page already takes, so it costs no query. Off by default;
    per-binding overrides win."""

    docstring_descriptions: bool = False
    """Whether a tool registered with no description takes its spec's docstring,
    through the kernel's ``spec_description``. An explicit description wins. Off by
    default: a docstring is written for the next developer, not for a model."""

    per_caller_tool_schemas: bool = False
    """Whether ``tools/list`` describes each ``inputSchema`` under the ``call_context``
    this caller's call of the tool runs under, which makes every page ``private``. Off by
    default: the schemas are then the same for everyone, and an argument declared to some
    callers only is described as to no caller."""

    denials_as_tool_errors: bool = False
    """Whether a ``tools/call`` refused after its ``scopes`` check is answered as an
    ``isError`` result of type ``permission_denied``, carrying the refusal's own message,
    rather than ``-32006`` under a ``403``. Off by default; a tool's own
    ``denials_as_tool_errors=`` wins."""

    cache_output_schema: bool = False
    """Whether ``tools/list`` resolves each ``outputSchema`` once per language and keeps it
    until the process restarts. Off by default: a field or a choice read from the database
    or from settings then stays as it was first listed, and a client may refuse a valid
    ``structuredContent``."""

    output_schema_memo: OutputSchemaMemo = field(
        default_factory=OutputSchemaMemo, init=False, repr=False, compare=False
    )
    """What ``cache_output_schema`` keeps: state of this config, so of the server holding it."""

    @property
    def modern_protocol_versions(self) -> tuple[str, ...]:
        """The configured versions that carry per-request metadata."""
        return tuple(v for v in self.protocol_versions if v in MODERN_PROTOCOL_VERSIONS)

    @property
    def legacy_protocol_versions(self) -> tuple[str, ...]:
        """The configured versions that negotiate through ``initialize``."""
        return tuple(v for v in self.protocol_versions if v not in MODERN_PROTOCOL_VERSIONS)

    @property
    def legacy_fallback_version(self) -> str | None:
        """The version a legacy client is answered with when it names none."""
        legacy: tuple[str, ...] = self.legacy_protocol_versions
        return legacy[0] if legacy else None


__all__ = ["MCPConfig"]
