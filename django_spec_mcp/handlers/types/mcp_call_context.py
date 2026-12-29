from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from django.http import HttpRequest
from django_service_specs import DEFAULT_POOL_SEEDS, PoolSeeds, ProgressReporter

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.types.caller_hooks import CallerHooks
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.protocol.types.implementation import Implementation
from django_spec_mcp.registry.prompt_registry import PromptRegistry
from django_spec_mcp.registry.resource_registry import ResourceRegistry
from django_spec_mcp.registry.tool_registry import ToolRegistry
from django_spec_mcp.schema.types.agent_conventions import AgentConventions
from django_spec_mcp.subscriptions.types.subscription_broker import SubscriptionBroker
from django_spec_mcp.tasks.types.task_executor import TaskExecutor
from django_spec_mcp.tasks.types.task_store import TaskStore


class _EntriesSlot:
    """What the hooks did for one request: ``call_context_base``'s entries (``None`` until asked),
    ``tool_gate``'s verdict on each tool looked up by name, and the seconds both took of an async
    ``tools/call``'s deadline, all of it once one outlasted it."""

    def __init__(self) -> None:
        self.answer: dict[str, Any] | None = None
        self.admitted: dict[str, bool] = {}
        self.spent: float = 0.0


@dataclass(frozen=True)
class MCPCallContext:
    """Bundle of state every JSON-RPC handler needs."""

    http_request: HttpRequest
    token: TokenInfo
    tools: ToolRegistry
    resources: ResourceRegistry
    prompts: PromptRegistry
    protocol_version: str
    session_id: str | None = None

    server_info: Implementation | None = None
    """The owning server's identity, echoed by ``initialize``. Instance state,
    resolved once in ``MCPServer.__init__``, so two servers mounted in one
    project introduce themselves differently. ``None`` only for a context built
    without an [`MCPServer`][django_spec_mcp.server.mcp_server.MCPServer], in which
    case ``initialize`` falls back to the ``SERVER_INFO`` setting."""

    instructions: str | None = None
    """The server's ``description``, surfaced as ``initialize``'s
    ``instructions`` — the only slot the protocol gives a server to describe
    itself. ``None`` omits it."""

    progress: ProgressReporter | None = None
    """Where this request's progress reports go, or ``None`` for nowhere.

    Populated either by the async transport when the client asked (a
    ``progressToken`` in ``_meta``, reported down the open stream), or by a task
    worker, always, writing onto the task record for the client to poll. Either
    way it lands in the dispatched callable's kwarg pool as the ``progress``
    seed and the service body cannot tell which it got.

    ``None`` costs nothing: the kernel substitutes its no-op reporter, so a
    service declaring ``progress`` runs unchanged with nobody listening."""

    client_capabilities: dict[str, Any] = field(default_factory=dict)
    """What the client declared **on this request**, verbatim.

    Modern-only by construction: it comes out of the request's ``_meta``, which
    a legacy client does not send. A handler gating on a capability therefore
    gets ``{}`` for every legacy request and denies, which is correct — the spec
    forbids relying on a declaration that did not arrive with the request."""

    tasks: TaskStore | None = None
    """Where this server's tasks live, or ``None`` if it runs none. Without a
    store the server does not advertise the tasks extension, never answers with
    a task handle, and treats every task id as unknown."""

    task_executor: TaskExecutor | None = None
    """Where a newly created task is handed off. Paired with ``tasks`` — one
    without the other cannot run a task, so the extension stays unavailable
    unless the server has both."""

    subscriptions: SubscriptionBroker | None = None
    """Where server-pushed notifications fan out, or ``None`` if this server
    pushes none. Without a broker the server advertises no subscription
    capabilities and answers ``subscriptions/listen`` with an empty grant, so a
    client learns immediately rather than holding a silent stream open."""

    enforce_rate_limits: bool = True
    """Whether a tool's rate limiters are consumed on this dispatch.

    ``True`` everywhere except inside a task worker. A task charges its limits
    once, on the request that actually carries the caller's address and token;
    charging again on replay would bill one client call twice and halve every
    configured quota. Permissions are deliberately not treated this way —
    testing a predicate costs nothing to repeat, consuming a quota is a side
    effect that must happen exactly once."""

    in_task_worker: bool = False
    """Whether this call is a task worker's run of a task already created.

    Set only by the worker's context (``MCPServer._worker_context``). The run is
    the task, so ``maybe_create_task`` never asks it to become one: answering it
    by the tool's ``task_policy`` again refused every ``REQUIRED`` tool's run
    ``-32021``, since the worker declares no extension, and no such task could
    ever complete."""

    config: MCPConfig = field(default_factory=build_mcp_config)
    """The owning server's resolved scalars, snapshotted in
    ``MCPServer.__init__``. Handlers read these instead of calling
    ``get_setting``, which could only ever be global — two servers in one
    project could not otherwise differ on any of them.

    The default builds a config from settings for a context constructed without a server
    (a hand-wired view, or a test driving a handler directly), which does make the
    *default* a settings read at construction time; a context built by
    [`MCPServer`][django_spec_mcp.server.mcp_server.MCPServer] never takes that
    path."""

    pool_seeds: PoolSeeds = DEFAULT_POOL_SEEDS
    """The owning server's ``pool_seeds=``: the project's own always-available
    names (a tenant, a locale, a clock) that hang off ``request`` over HTTP.

    Read wherever this context reaches a spec -- every ``dispatch`` /
    ``adispatch``, and the availability check ``tools/list`` runs -- so a
    condition is asked with the same seeds the call that enforces it resolves.
    The kernel's own default, so a context built without a server behaves
    exactly as before."""

    conventions: AgentConventions = field(default_factory=AgentConventions)
    """The owning server's ``conventions=``: the sentences it writes for a model.

    Read where each one is written -- ``tools/list`` for the handle wording and
    a paged tool's scope sentence, the argument-validation and render-time
    ``isError`` results for the rest -- so two servers in one project can say
    different things. The defaults for a context built without a server, which
    is exactly what a server given no ``conventions=`` says."""

    exception_map: Mapping[type[Exception], ExceptionHandler] = field(default_factory=dict)
    """The owning server's ``exception_map=``: how a tool answers a project's own
    exception. Read only on a ``tools/call``, whose answer is a tool result. Empty for a
    context built without a server, which is what a server given none does."""

    task_arguments: Mapping[str, Any] | None = None
    """What the caller of a task sent, for a worker, whose ``params`` hold the arguments the
    server's values were laid over. ``None`` on a request, where ``params`` are the caller's."""

    caller_hooks: CallerHooks = CallerHooks()
    """The owning server's per-caller hooks, none for a context built without a server."""

    entries: _EntriesSlot = field(default_factory=_EntriesSlot)
    """What the hooks answered, kept; ``replace`` shares it, so a request asks once."""


__all__ = ["MCPCallContext"]
