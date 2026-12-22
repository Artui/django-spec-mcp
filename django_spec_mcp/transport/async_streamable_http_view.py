from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseNotAllowed,
    JsonResponse,
)
from django.utils.decorators import classonlymethod
from django.views import View
from django_service_specs import DEFAULT_POOL_SEEDS, Impersonating, PoolSeeds, ProgressReporter

from django_spec_mcp._compat.acall import acall
from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.auth.types.mcp_auth_backend import MCPAuthBackend
from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.handlers.adispatch import adispatch
from django_spec_mcp.handlers.base_in_time import base_in_time
from django_spec_mcp.handlers.declares_tasks_extension import declares_tasks_extension
from django_spec_mcp.handlers.gate_in_time import gate_in_time
from django_spec_mcp.handlers.handle_tools_call_async import handle_tools_call_async
from django_spec_mcp.handlers.impersonation_refusal import impersonation_refusal
from django_spec_mcp.handlers.missing_capability_error import missing_capability_error
from django_spec_mcp.handlers.task_refusal import task_refusal
from django_spec_mcp.handlers.types.admitted_call import AdmittedCall
from django_spec_mcp.handlers.types.caller_hooks import CallerHooks
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.handlers.utils import answer_in_time, tool_past_deadline
from django_spec_mcp.observability.get_logger import get_logger
from django_spec_mcp.protocol.types.implementation import Implementation
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.json_rpc_message import JsonRpcMessage
from django_spec_mcp.protocol.types.json_rpc_notification import JsonRpcNotification
from django_spec_mcp.protocol.types.json_rpc_request import JsonRpcRequest
from django_spec_mcp.protocol.types.json_rpc_response import JsonRpcResponse
from django_spec_mcp.registry.prompt_registry import PromptRegistry
from django_spec_mcp.registry.resource_registry import ResourceRegistry
from django_spec_mcp.registry.tool_registry import ToolRegistry
from django_spec_mcp.schema.types.agent_conventions import AgentConventions
from django_spec_mcp.subscriptions.grant_subscription import grant_subscription
from django_spec_mcp.subscriptions.in_memory_subscription_broker import (
    InMemorySubscriptionBroker,
)
from django_spec_mcp.subscriptions.types.subscription_broker import SubscriptionBroker
from django_spec_mcp.subscriptions.types.subscription_filter import SubscriptionFilter
from django_spec_mcp.tasks.types.task_executor import TaskExecutor
from django_spec_mcp.tasks.types.task_store import TaskStore
from django_spec_mcp.transport.build_sse_response import build_sse_response
from django_spec_mcp.transport.build_subscription_stream import build_subscription_stream
from django_spec_mcp.transport.can_report_progress import can_report_progress
from django_spec_mcp.transport.negotiate_protocol_version import negotiate_protocol_version
from django_spec_mcp.transport.preflight_in_time import preflight_in_time
from django_spec_mcp.transport.progress_token import progress_token
from django_spec_mcp.transport.stream_with_progress import stream_with_progress
from django_spec_mcp.transport.types.request_metadata import RequestMetadata
from django_spec_mcp.transport.types.session_store import SessionStore
from django_spec_mcp.transport.types.sse_broker import SSEBroker
from django_spec_mcp.transport.types.sse_replay_buffer import SSEReplayBuffer
from django_spec_mcp.transport.utils import (
    allowed_methods,
    carry_principal,
    challenged_error_response,
    error_response,
    exempt_endpoint,
    internal_error_response,
    is_raised_denial,
    legacy_result_response,
    modern_era_requested,
    modern_header_refusal,
    modern_refusal,
    modern_result_response,
    not_acceptable,
    origin_refusal,
    params_dict,
    raised_denial_error,
    read_message,
    refused_impersonation_response,
    seat_anonymous,
    session_rejection,
    unauthenticated_response,
    unknown_session_response,
    unsupported_version_response,
)
from django_spec_mcp.transport.validate_modern_request import (
    VERSION_HEADER,
)
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.sessionless_methods import SESSIONLESS_METHODS
from django_spec_mcp.types.subscriptions_listen_method import SUBSCRIPTIONS_LISTEN_METHOD

_SESSION_HEADER: str = "Mcp-Session-Id"
# JSON, and the server-sent events a GET, a subscription or a streamed call
# answers with. ``text/event-stream`` alone is the ``Accept`` the spec tells a
# client to send for the GET stream, so it is served rather than refused
# (``test_an_accept_naming_only_a_stream_reaches_the_async_endpoint``).
_ANSWERS_WITH: tuple[str, ...] = ("application/json", "text/event-stream")

logger = get_logger(__name__)


def _capacity_refusal(cap: int, what: str, setting: str, *, request_id: Any = None) -> JsonResponse:
    """The ``503`` for a stream past its per-worker cap, naming the setting to raise."""
    return error_response(
        code=JsonRpcErrorCode.INTERNAL_ERROR,
        message=(
            f"This server is already serving its maximum of {cap} concurrent "
            f"{what}. Retry shortly, or raise SPEC_MCP['{setting}']."
        ),
        status=503,
        request_id=request_id,
    )


class AsyncStreamableHttpView(View):
    """Async sibling of ``StreamableHttpView`` for ASGI deployments."""

    tools: ToolRegistry | None = None
    resources: ResourceRegistry | None = None
    prompts: PromptRegistry | None = None
    auth_backend: MCPAuthBackend | None = None
    session_store: SessionStore | None = None
    # Serving a subscription is async-only: the stream stays open.
    subscription_broker: SubscriptionBroker | None = None
    # ``None`` on both means this server runs no tasks.
    task_store: TaskStore | None = None
    task_executor: TaskExecutor | None = None
    sse_broker: SSEBroker | None = None
    sse_replay_buffer: SSEReplayBuffer | None = None
    server_info: Implementation | None = None
    instructions: str | None = None
    config: MCPConfig | None = None
    pool_seeds: PoolSeeds = DEFAULT_POOL_SEEDS
    conventions: AgentConventions = AgentConventions()
    exception_map: Mapping[type[Exception], ExceptionHandler] = MappingProxyType({})
    caller_hooks: CallerHooks = CallerHooks()

    @classonlymethod
    def as_view(cls, **initkwargs: Any) -> Callable[..., Any]:
        """Build the view function, opted out of CSRF and of the login redirect."""
        return exempt_endpoint(super().as_view(**initkwargs))

    async def dispatch(  # ty: ignore[incompatible-method-override]
        self, request: HttpRequest, *args: Any, **kwargs: Any
    ) -> HttpResponseBase:
        refused: JsonResponse | None = not_acceptable(request, _ANSWERS_WITH)
        if refused is not None:
            return refused
        # Every route is a coroutine here, because ``view_is_async`` is set.
        routed: Any = super().dispatch(request, *args, **kwargs)
        return await routed

    async def post(self, http_request: HttpRequest) -> HttpResponseBase:
        config: MCPConfig = self._require_config()
        refused: JsonResponse | None = origin_refusal(http_request, config)
        if refused is not None:
            return refused

        message: JsonRpcMessage | JsonResponse = read_message(http_request, config)
        if isinstance(message, JsonResponse):
            return message

        is_initialize: bool = isinstance(message, JsonRpcRequest) and message.method == "initialize"
        # Answerable without a session, but does *not* mint one.
        is_sessionless: bool = (
            isinstance(message, JsonRpcRequest) and message.method in SESSIONLESS_METHODS
        )

        metadata: RequestMetadata | None = RequestMetadata.from_params(
            params_dict(getattr(message, "params", None))
        )
        if metadata is not None:
            return await self._handle_modern(http_request, message, metadata)

        negotiated: str | None = negotiate_protocol_version(
            http_request.headers.get(VERSION_HEADER), is_sessionless=is_sessionless, config=config
        )
        if negotiated is None:
            return unsupported_version_response(getattr(message, "id", None))

        token = await self._authenticate(http_request, getattr(message, "id", None))
        if token is None:
            logger.warning("Authentication failed for %s", http_request.path)
            return unauthenticated_response(self._require_auth_backend(), http_request)
        if isinstance(token, HttpResponse):
            return token

        store = self._require_session_store()
        session_id: str | None = http_request.headers.get(_SESSION_HEADER)
        principal: str = principal_for_token(token)
        if self._sessions_enabled() and not is_sessionless:
            owner_matches = bool(session_id) and await acall(store.owner, session_id) == principal
            rejected: JsonResponse | None = session_rejection(
                session_id,
                owner_matches=owner_matches,
                principal=principal,
                message=message,
                logger=logger,
            )
            if rejected is not None:
                return rejected

        context: MCPCallContext = self._context(
            http_request, token, protocol_version=negotiated, session_id=session_id
        )

        if isinstance(message, JsonRpcNotification):
            return HttpResponse(status=202)

        if not isinstance(message, JsonRpcRequest):
            return error_response(
                code=JsonRpcErrorCode.INVALID_REQUEST, message="Expected a JSON-RPC request"
            )

        try:
            streamed: HttpResponseBase | None = await self._maybe_stream(message, context)
            if streamed is not None:
                return streamed
            result: Any = await adispatch(message.method, params_dict(message.params), context)
        except Exception as exc:  # noqa: BLE001 — the backstop; see ``internal_error_response``
            if not is_raised_denial(exc):
                return internal_error_response(message, logger)
            result = raised_denial_error()

        http_response: JsonResponse = legacy_result_response(
            message.id, result, self._require_auth_backend()
        )
        if is_initialize and self._sessions_enabled() and not isinstance(result, JsonRpcError):
            new_session: str = await acall(store.create, principal_id=principal)
            http_response[_SESSION_HEADER] = new_session
        return http_response

    async def _handle_modern(
        self, http_request: Any, message: Any, metadata: RequestMetadata
    ) -> HttpResponseBase:
        """Async sibling of the sync view's modern path — same rules."""
        refused: JsonResponse | None = modern_header_refusal(
            http_request, message, metadata, self._require_config()
        )
        if refused is not None:
            return refused

        token = await self._authenticate(http_request, getattr(message, "id", None))
        if token is None:
            return unauthenticated_response(self._require_auth_backend(), http_request)
        if isinstance(token, HttpResponse):
            return token

        context: MCPCallContext = self._context(
            http_request,
            token,
            protocol_version=metadata.protocol_version,
            session_id=None,
            client_capabilities=metadata.client_capabilities,
        )

        if isinstance(message, JsonRpcNotification):
            return HttpResponse(status=202)

        try:
            subscribed: HttpResponseBase | None = await self._maybe_subscribe(message, context)
            if subscribed is not None:
                return subscribed
            streamed: HttpResponseBase | None = await self._maybe_stream(message, context)
            if streamed is not None:
                return streamed
            result: Any = await adispatch(message.method, params_dict(message.params), context)
        except Exception as exc:  # noqa: BLE001 — the backstop; see ``internal_error_response``
            if not is_raised_denial(exc):
                return internal_error_response(message, logger)
            result = raised_denial_error()
        return modern_result_response(message.id, result, self._require_auth_backend())

    async def get(self, http_request: HttpRequest) -> HttpResponseBase:
        """GET action: open a server-pushed SSE stream for the current session."""
        refused: JsonResponse | None = origin_refusal(http_request, self._require_config())
        if refused is not None:
            return refused
        if modern_era_requested(http_request):
            return self._method_not_allowed()

        broker = self.sse_broker
        if broker is None or not self._sessions_enabled():
            return self._method_not_allowed()

        token = await self._authenticate(http_request)
        if token is None:
            return unauthenticated_response(self._require_auth_backend(), http_request)
        if isinstance(token, HttpResponse):
            return token

        config: MCPConfig = self._require_config()
        if (
            negotiate_protocol_version(
                http_request.headers.get(VERSION_HEADER), is_sessionless=False, config=config
            )
            is None
        ):
            return unsupported_version_response()

        session_id: str | None = http_request.headers.get(_SESSION_HEADER)
        store = self._require_session_store()
        if not session_id or await acall(store.owner, session_id) != principal_for_token(token):
            return unknown_session_response()

        cap: int | None = config.max_concurrent_sse_streams
        if cap is not None and broker.active_streams >= cap:
            return _capacity_refusal(cap, "SSE streams", "MAX_CONCURRENT_SSE_STREAMS")

        last_event_id: str | None = (
            http_request.headers.get("Last-Event-ID")
            if self.sse_replay_buffer is not None
            else None
        )
        return build_sse_response(
            broker,
            session_id,
            replay_buffer=self.sse_replay_buffer,
            last_event_id=last_event_id,
            max_seconds=config.sse_stream_max_seconds,
        )

    async def delete(self, http_request: HttpRequest) -> HttpResponse:
        """DELETE action: end the session named by ``MCP-Session-Id``."""
        refused: JsonResponse | None = origin_refusal(http_request, self._require_config())
        if refused is not None:
            return refused
        if modern_era_requested(http_request) or not self._sessions_enabled():
            return self._method_not_allowed()
        token = await self._authenticate(http_request)
        if token is None:
            return unauthenticated_response(self._require_auth_backend(), http_request)
        if isinstance(token, HttpResponse):
            return token
        session_id: str | None = http_request.headers.get(_SESSION_HEADER)
        if session_id:
            store = self._require_session_store()
            if await acall(store.owner, session_id) != principal_for_token(token):
                return unknown_session_response()
            if self.sse_replay_buffer is not None:
                await self.sse_replay_buffer.forget(session_id)
            await acall(store.destroy, session_id)
        return HttpResponse(status=204)

    async def _maybe_subscribe(
        self, message: Any, context: MCPCallContext
    ) -> HttpResponseBase | None:
        """Answer ``subscriptions/listen`` with a stream that stays open."""
        if getattr(message, "method", None) != SUBSCRIPTIONS_LISTEN_METHOD:
            return None
        broker = context.subscriptions
        if broker is None:
            return build_subscription_stream(
                broker=InMemorySubscriptionBroker(),
                topics=frozenset(),
                granted=SubscriptionFilter(),
                request_id=message.id,
                max_seconds=context.config.subscription_max_seconds,
            )

        cap: int | None = context.config.max_concurrent_subscriptions
        if cap is not None and broker.active_subscriptions >= cap:
            return _capacity_refusal(
                cap, "subscriptions", "MAX_CONCURRENT_SUBSCRIPTIONS", request_id=message.id
            )

        params: dict[str, Any] | None = params_dict(message.params)
        requested = SubscriptionFilter.from_params(
            params.get("notifications") if params is not None else None
        )
        if requested.task_ids and not declares_tasks_extension(context):
            return modern_refusal(missing_capability_error(), message.id)
        if context.caller_hooks.call_context_base is None:
            decided: Any = await acall(grant_subscription, requested, context)
        else:
            decided = await answer_in_time(
                context, message.method, grant_subscription, requested, context
            )
        if isinstance(decided, JsonRpcError):
            return modern_refusal(decided, message.id)
        granted, topics = decided
        return build_subscription_stream(
            broker=broker,
            topics=topics,
            granted=granted,
            request_id=message.id,
            max_seconds=context.config.subscription_max_seconds,
        )

    async def _maybe_stream(self, message: Any, context: MCPCallContext) -> HttpResponseBase | None:
        """A progress stream if asked for; a hook past the deadline still holds the one thread."""
        params: dict[str, Any] | None = params_dict(message.params)
        token: str | int | None = progress_token(params)
        if params is None or token is None or message.method != "tools/call":
            return None

        if (
            not await gate_in_time(params, context)
            or not can_report_progress(params, context)
            or not await base_in_time(context)
            or task_refusal(context.tools.get(params["name"]), context) is not None
        ):
            return None

        outcome: JsonRpcError | dict[str, Any] | AdmittedCall | None
        try:
            outcome = await preflight_in_time(params, context)
        except TimeoutError:

            async def abandoned(_reporter: ProgressReporter) -> Any:
                return tool_past_deadline(params["name"])

            return stream_with_progress(
                dispatch=abandoned, request_id=message.id, token=token, context=context
            )
        if isinstance(outcome, JsonRpcError):
            return challenged_error_response(
                outcome, request_id=message.id, status=403, backend=self._require_auth_backend()
            )
        if isinstance(outcome, dict):
            return JsonResponse(JsonRpcResponse(id=message.id, result=outcome).to_dict())
        admitted: AdmittedCall | None = outcome

        def dispatch_with(reporter: ProgressReporter) -> Any:
            # Calling it here is the same dispatch, with the pre-flight's admission handed along.
            return handle_tools_call_async(
                params, dataclasses.replace(context, progress=reporter), admitted=admitted
            )

        return stream_with_progress(
            dispatch=dispatch_with, request_id=message.id, token=token, context=context
        )

    def _context(
        self,
        http_request: HttpRequest,
        token: Any,
        *,
        protocol_version: str,
        session_id: str | None,
        client_capabilities: dict[str, Any] | None = None,
    ) -> MCPCallContext:
        """The context a dispatch reads, from this view's collaborators."""
        return MCPCallContext(
            http_request=http_request,
            token=token,
            tools=self._require_tools(),
            resources=self._require_resources(),
            prompts=self._require_prompts(),
            protocol_version=protocol_version,
            session_id=session_id,
            client_capabilities=client_capabilities if client_capabilities is not None else {},
            server_info=self.server_info,
            instructions=self.instructions,
            tasks=self.task_store,
            task_executor=self.task_executor,
            subscriptions=self.subscription_broker,
            config=self._require_config(),
            pool_seeds=self.pool_seeds,
            conventions=self.conventions,
            exception_map=self.exception_map,
            caller_hooks=self.caller_hooks,
        )

    def _method_not_allowed(self) -> HttpResponse:
        """A ``405`` naming the methods this view routes, as RFC 9110 requires."""
        return HttpResponseNotAllowed(allowed_methods(self))

    async def _authenticate(self, http_request: HttpRequest, request_id: Any = None) -> Any:
        """Resolve the caller's token, now on the request, or the 403 of a refused impersonation."""
        backend = self._require_auth_backend()
        seat_anonymous(http_request)
        token: Any = await acall(backend.authenticate, http_request)
        if token is None:
            return None
        if (
            isinstance(token.user, Impersonating)
            and await acall(impersonation_refusal, token.user) is not None
        ):
            return refused_impersonation_response(http_request, backend, request_id, logger)
        carry_principal(http_request, token)
        return token

    def _require_tools(self) -> ToolRegistry:
        if self.tools is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing a ToolRegistry")
        return self.tools

    def _require_resources(self) -> ResourceRegistry:
        if self.resources is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing a ResourceRegistry")
        return self.resources

    def _require_prompts(self) -> PromptRegistry:
        if self.prompts is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing a PromptRegistry")
        return self.prompts

    def _require_auth_backend(self) -> MCPAuthBackend:
        if self.auth_backend is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing an MCPAuthBackend")
        return self.auth_backend

    def _require_config(self) -> MCPConfig:
        if self.config is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing an MCPConfig")
        return self.config

    def _sessions_enabled(self) -> bool:
        """Whether the legacy era mints and requires an ``Mcp-Session-Id``."""
        return self._require_config().sessions_enabled

    def _require_session_store(self) -> SessionStore:
        if self.session_store is None:  # pragma: no cover - guarded by MCPServer
            raise RuntimeError("AsyncStreamableHttpView is missing a SessionStore")
        return self.session_store


__all__ = ["AsyncStreamableHttpView"]
