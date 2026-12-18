from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from itertools import islice
from time import monotonic
from types import MappingProxyType
from typing import Any, cast

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django_service_specs import (
    DEFAULT_PAGE_SIZE,
    PAGING_ARGUMENTS,
    RAW_VALUES_ARGUMENT,
    AudienceProjection,
    CallSeeds,
    ContextRowNotFound,
    DispatchError,
    DispatchResult,
    FileResult,
    FileTooLarge,
    Grant,
    InvalidArguments,
    NotPermitted,
    OutputPage,
    PoolSeeds,
    PresentationContext,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
    UnknownArguments,
    authorize_without_arguments,
    build_call_context,
    check_call,
    checks_read_arguments,
    coerce_flat,
    is_queryset,
    paginate_output,
    present,
    project_payload,
    server_owned_keys,
    spec_output_schema,
    split_raw_values,
)

from django_spec_mcp._compat.acall import acall
from django_spec_mcp._compat.reject_awaitable import reject_awaitable
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.types.mcp_config import MCPConfig
from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.answer_mapped_exception import answer_mapped_exception
from django_spec_mcp.handlers.cut_result import cut_result
from django_spec_mcp.handlers.denial_result import denial_result
from django_spec_mcp.handlers.exception_handler_for import exception_handler_for
from django_spec_mcp.handlers.types.caller_hooks import CallerHooks
from django_spec_mcp.handlers.types.context import MCPCallContext
from django_spec_mcp.handlers.types.exception_handler import ExceptionHandler
from django_spec_mcp.handlers.types.kernel_input_round import KernelInputRound
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.handlers.utils import (
    includes_total,
    resolve_bound,
    resource_answer_body,
    resource_ceiling,
    resource_not_found_code,
    resource_read_answer,
    run_with_deadline,
    time_left,
    validation_error_data,
)
from django_spec_mcp.handlers.with_tool_links import with_tool_links
from django_spec_mcp.observability import get_logger
from django_spec_mcp.output.encode_json import encode_json
from django_spec_mcp.output.encode_resource_contents import encode_resource_contents
from django_spec_mcp.output.error_tool_result import build_error_tool_result
from django_spec_mcp.output.resolve_structured_output import resolve_structured_output
from django_spec_mcp.output.tool_result import build_tool_result
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.resource_contents import ResourceContents
from django_spec_mcp.protocol.types.tool_content_block import ToolContentBlock
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.registry.tool_registry import ToolRegistry
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.registry.types.utils import file_content_kind
from django_spec_mcp.types.file_content_kinds import FILE_CONTENT_KINDS
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from django_spec_mcp.types.mcp_transport import MCP_TRANSPORT
from django_spec_mcp.types.resource_encoding import ResourceEncoding

logger = get_logger(__name__)

# What a kernel resource's wrong-typed body is blamed on: ``present`` hands the
# presenter's answer through unchanged, or the selector's value when the spec
# declares no presenter, so one of the two returned it.
_PRESENTED_BY: str = "the spec's presenter (or its selector, when it declares none)"


# The two refusals the kernel's prelude answers before the call is anyone's to
# charge: a principal its checks refuse, and one with no active account. Both
# are ``-32006`` in ``KERNEL_REFUSALS``. One arc to coverage at every
# ``except``: ``PrincipalUnavailable`` is held by
# ``test_a_deactivated_principal_is_not_charged`` and
# ``test_a_deactivated_reader_is_not_charged``, ``NotPermitted`` by
# ``test_a_caller_the_spec_refuses_is_not_charged``.
_DENIALS: tuple[type[DispatchError], ...] = (NotPermitted, PrincipalUnavailable)


# Sent to a task's client as its ``status_message``, so it carries nothing of the cause.
_BASE_FAULT: str = "The server's call_context_base failed, or returned something not a Mapping."


@dataclass(frozen=True)
class KernelAdmission:
    """A kernel call its spec's class-level checks admitted, as ``dispatch`` is to run it."""

    principal: Any
    grant: Grant | None
    call_context: dict[str, Any]
    seeds: CallSeeds | None
    refusal: Exception | None = None
    """What ``dispatch`` is left to refuse the call with, the checks' own ``ServiceError`` say."""


@dataclass(frozen=True)
class AdmittedCall:
    """A ``tools/call`` admitted before it is handled, on the ``arguments`` it is to run with."""

    prior: ResolvedInput
    arguments: dict[str, Any]
    admission: KernelAdmission


@dataclass(frozen=True)
class KernelPageRequest:
    """The page a paginated ``LIST`` tool was asked for, before clamping."""

    page: int
    limit: int
    max_page_size: int | None
    include_total: bool = False


def call_context(
    request: Any, action: str, *, base: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The ``call_context`` one kernel dispatch receives, over the caller's ``base`` entries."""
    return build_call_context(MCP_TRANSPORT, base=base, request=request, action=action)


def ask_call_context_base(
    hook: Callable[[Any, TokenInfo], Any] | None, request: Any, token: TokenInfo
) -> dict[str, Any] | None:
    """What a server's ``call_context_base`` answers for a caller, a failure of it a fault."""
    if hook is None:
        return None
    try:
        answer = reject_awaitable(
            hook(request, token),
            call="call_context_base",
            remedy="Make it a plain 'def'; the async transport runs it in a thread.",
            hazard="its entries would be missing from every call_context.",
        )
        if not isinstance(answer, Mapping):
            raise TypeError(f"It returned {type(answer).__name__}, not a Mapping.")
        return dict(answer)
    except Exception as exc:
        raise ImproperlyConfigured(_BASE_FAULT) from exc


def caller_context(context: MCPCallContext, action: str) -> dict[str, Any]:
    """The ``call_context`` ``action`` is asked and run under for this request's caller."""
    request = carry_token(context.http_request, context.token)
    slot = context.entries
    if slot.answer is None:
        hook = context.caller_hooks.call_context_base
        slot.answer = ask_call_context_base(hook, request, context.token)
    return call_context(request, action, base=slot.answer)


async def acaller_context(context: MCPCallContext, action: str) -> dict[str, Any]:
    """``caller_context`` from an event loop, in a thread when there is a hook to ask."""
    if context.caller_hooks.call_context_base is None:
        return caller_context(context, action)
    return await acall(caller_context, context, action)


def tool_call_context(binding: Any, context: MCPCallContext) -> dict[str, Any]:
    """The ``call_context`` a ``tools/call`` over the wire runs ``binding`` under."""
    return caller_context(context, binding.name)


def admits_tool(
    hook: Callable[[KernelToolBinding, Mapping[str, Any]], Any] | None,
    binding: KernelToolBinding,
    asked_under: Mapping[str, Any],
) -> bool:
    """Whether a server's ``tool_gate`` shows a caller ``binding``; one that fails hides it."""
    if hook is None:
        return True
    try:
        answer = reject_awaitable(
            hook(binding, asked_under),
            call="tool_gate",
            remedy="Make it a plain 'def'; the async transport runs it in a thread.",
            hazard="read as a truth value, it would show every caller the tool.",
        )
        if not isinstance(answer, bool):
            raise TypeError(f"tool_gate returned {type(answer).__name__}, not a bool.")
    except Exception:
        logger.exception("tool_gate failed, so tool %r is hidden from this caller", binding.name)
        return False
    return answer


def tool_named(name: str, context: MCPCallContext) -> KernelToolBinding | None:
    """The tool ``name`` is to this caller: ``None`` for one the gate hides as for an unknown."""
    gate = context.caller_hooks.tool_gate
    if gate is None:
        return context.tools.get(name)
    asked_under = caller_context(context, name)
    binding = context.tools.get(name)
    if binding is None:
        return None
    admitted = context.entries.admitted
    if name not in admitted:
        admitted[name] = admits_tool(gate, binding, asked_under)
    return binding if admitted[name] else None


async def _asked_in_time(context: MCPCallContext, ask: Callable[..., Any], *args: Any) -> Any:
    """``ask`` a hook in a thread, within what the server's deadline has left, and count it."""
    started = monotonic()
    try:
        seconds = time_left(context.config.dispatch_timeout, context)
        return await run_with_deadline(acall(ask, *args), seconds)
    finally:
        context.entries.spent += monotonic() - started


async def base_in_time(context: MCPCallContext) -> bool:
    """Ask ``call_context_base`` once, a late answer never kept; ``False`` past the deadline."""
    hook = context.caller_hooks.call_context_base
    slot = context.entries
    if hook is not None and slot.answer is None:
        request = carry_token(context.http_request, context.token)
        try:
            slot.answer = await _asked_in_time(
                context, ask_call_context_base, hook, request, context.token
            )
        except asyncio.TimeoutError:  # noqa: UP041
            return False
    return True


async def gate_in_time(params: Any, context: MCPCallContext) -> bool:
    """Ask the gate about the tool ``params`` name; ``False`` when its base is past the deadline."""
    gate = context.caller_hooks.tool_gate
    name: Any = params.get("name")
    if gate is None or not isinstance(name, str):
        return True
    if not await base_in_time(context):
        return False
    binding = context.tools.get(name)
    admitted = context.entries.admitted
    if binding is not None and name not in admitted:
        asked_under = caller_context(context, name)
        try:
            admitted[name] = await _asked_in_time(context, admits_tool, gate, binding, asked_under)
        except asyncio.TimeoutError:  # noqa: UP041
            logger.exception(
                "tool_gate outlasted the dispatch deadline, so tool %r is hidden from this caller",
                name,
            )
            admitted[name] = False
    return True


def resolve_tool_call(
    params: dict[str, Any], context: MCPCallContext
) -> tuple[KernelToolBinding, dict[str, Any]] | JsonRpcError:
    """The ``tools/call`` request both transports start from: the binding it names."""
    tool_name: Any = params.get("name")
    if not isinstance(tool_name, str):
        return JsonRpcError(
            JsonRpcErrorCode.INVALID_PARAMS, "'name' is required and must be a string"
        )

    binding = tool_named(tool_name, context)
    if binding is None:
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, f"Unknown tool: {tool_name!r}")

    arguments_raw: Any = params.get("arguments")
    if arguments_raw is None:
        arguments_raw = {}
    if not isinstance(arguments_raw, dict):
        return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "'arguments' must be an object")

    return binding, arguments_raw


def principal_of(user: Any) -> Any:
    """The principal a kernel dispatch runs for: ``user``, or an ``AnonymousUser``."""
    return AnonymousUser() if user is None else user


def unguarded_grant(binding: Any, principal: Any, config: MCPConfig) -> Grant | None:
    """The ``Grant`` an unguarded kernel binding is dispatched under, or ``None``."""
    if binding.unguarded and not config.require_tool_permissions:
        return Grant(binding.spec, principal)
    return None


def carry_token(request: Any, token: Any) -> Any:
    """Make ``request`` the caller's: the token on it, and its principal as the user."""
    request.mcp_token = token
    return seat(request, principal_of(token.user))


def seat(request: Any, principal: Any) -> Any:
    """Set ``principal`` as ``request``'s user, for its sync and async readers both."""

    async def auser() -> Any:
        return principal

    request.user = principal
    request.auser = auser
    return request


# What a handed request's body and parse state are stored under, which a copy
# reads and writes on the handed request rather than holding its own: the
# names ``HttpRequest`` reads and writes on ``self`` from Django 4.2 to 6.1, in
# ``body``, ``read``, ``_load_post_and_files`` and the ``encoding``,
# ``upload_handlers`` and ``multipart_parser_class`` setters, which a method
# override on the copy could not reach. The configuration names go with the
# parse they configure: the ``encoding`` setter discards the parsed ``POST``
# and the decoded ``GET``, so ``GET`` is shared with it, and the other two
# refuse once ``FILES`` is parsed, so a copy configuring itself alone would
# discard or refuse on the caller's parse. ``ASGIRequest``'s
# ``_post_parse_error`` is set in ``__init__`` and read by nothing, so it is
# not here. The test holding each name is on ``copy_request``.
_REQUEST_SHARES: frozenset[str] = frozenset(
    {
        "_body",
        "_stream",
        "_read_started",
        "_post",
        "_files",
        "_encoding",
        "GET",
        "_upload_handlers",
        "_multipart_parser_class",
    }
)

# DRF's ``Request`` parse cache, the same way: what ``data``, ``POST``,
# ``FILES`` and ``stream`` cache under these names, so a spec parsing through a
# copy leaves the parse on the caller's wrapper rather than a consumed stream
# for it to parse again. ``_content_type`` is never written by a parse: only
# ``__init__`` writes it, and DRF's ``clone_request`` on the new request it
# builds, so a copy never holds a value of its own for it, and it is not here.
_WRAPPER_SHARES: frozenset[str] = frozenset({"_data", "_files", "_full_data", "_stream"})


class _SharesBodyState:
    """The base of a copy ``copy_request`` makes, sharing names with the handed request."""

    _shared_names: frozenset[str]

    def __getattribute__(self, name: str) -> Any:
        return _holder(self, name).__getattribute__(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in type(self)._shared_names and isinstance(value, _SharesBodyState):
            value = object.__getattribute__(value, "_shares_with")
        _holder(self, name).__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        _holder(self, name).__delattr__(name)

    def _initialize_handlers(self) -> None:
        """Initialise the handed request's upload handlers, bound to it rather than to the copy."""
        object.__getattribute__(self, "_shares_with")._initialize_handlers()


def _holder(clone: _SharesBodyState, name: str) -> Any:
    """What ``name`` is read on for ``clone``: the handed request, or the copy itself."""
    if name in type(clone)._shared_names:
        return object.__getattribute__(clone, "_shares_with")
    return super(_SharesBodyState, clone)


def _sharing_class(
    cls: type, shared: frozenset[str], classes: dict[tuple[type, frozenset[str]], type]
) -> type:
    """A subclass of ``cls`` whose instances share ``shared`` with the request they copy."""
    made = classes.get((cls, shared))
    if made is None:
        namespace = {
            "__module__": cls.__module__,
            "__qualname__": cls.__qualname__,
            "_shared_names": shared,
        }
        made = classes.setdefault(
            (cls, shared), type(cls.__name__, (_SharesBodyState, cls), namespace)
        )
    return made


def copy_request(request: Any, classes: dict[tuple[type, frozenset[str]], type]) -> Any:
    """A copy of ``request`` for one in-process call to write its user to."""
    if isinstance(request, _SharesBodyState):
        cls: type = type(request)
        shared = type(request)._shared_names
        source = object.__getattribute__(request, "_shares_with")
    else:
        shared = _WRAPPER_SHARES if "_request" in request.__dict__ else _REQUEST_SHARES
        cls = _sharing_class(type(request), shared, classes)
        source = request
    clone: Any = object.__new__(cls)
    own = request.__dict__.copy()
    vars(clone).update((name, value) for name, value in own.items() if name not in shared)
    object.__setattr__(clone, "_shares_with", source)
    if "_request" in own:
        clone._request = copy_request(clone._request, classes)
    return clone


def admits_without_arguments(
    binding: KernelToolBinding | KernelResourceBinding,
    principal: Any,
    *,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether ``binding``'s spec lets ``principal`` past its checks, asked with no arguments."""
    grant = unguarded_grant(binding, principal, config)
    if grant is None and binding.spec.permissions is None:
        return False
    try:
        authorize_without_arguments(
            binding.spec,
            principal,
            grant=grant,
            call_context=call_context,
            pool_seeds=pool_seeds,
        )
    except ImproperlyConfigured:
        raise
    except Exception:
        return False
    return True


def refuses_without_arguments(
    binding: KernelToolBinding | KernelResourceBinding,
    principal: Any,
    *,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether the spec's checks refuse a call whose arguments failed their shape."""
    spec = binding.spec
    if spec.context_arguments is None or spec.permissions is None:
        return not admits_without_arguments(
            binding, principal, config=config, pool_seeds=pool_seeds, call_context=call_context
        )
    return any(
        _check_refuses(spec.derive(permissions=[check]), principal, pool_seeds, call_context)
        for check in spec.permissions
    )


def _check_refuses(
    asked: ServiceSpec | SelectorSpec,
    principal: Any,
    pool_seeds: PoolSeeds,
    call_context: dict[str, Any],
) -> bool:
    """Whether ``asked``'s one check refuses, where one waiting for the arguments has not yet."""
    try:
        authorize_without_arguments(
            asked, principal, call_context=call_context, pool_seeds=pool_seeds
        )
    except ImproperlyConfigured:
        raise
    except (*_DENIALS, PermissionDenied):
        return True
    except Exception:
        return not checks_read_arguments(asked)
    return False


def admit_kernel_call(
    binding: KernelToolBinding | KernelResourceBinding,
    arguments: dict[str, Any],
    *,
    user: Any,
    config: MCPConfig,
    pool_seeds: PoolSeeds,
    unknown_arguments: UnknownArguments,
    context: dict[str, Any],
    exception_map: Mapping[type[Exception], ExceptionHandler] = MappingProxyType({}),
) -> KernelAdmission:
    """Ask a kernel spec's class-level checks about a call before the transport acts on it."""
    principal: Any = principal_of(user)
    unchecked = unguarded_grant(binding, principal, config)
    keywords: dict[str, Any] = {"pool_seeds": pool_seeds, "call_context": context}
    grant: Grant | None = unchecked
    seeds: CallSeeds | None = None
    left: Exception | None = None
    try:
        checked = check_call(
            binding.spec,
            principal=principal,
            arguments=arguments,
            grant=unchecked,
            unknown_arguments=unknown_arguments,
            **keywords,
        )
        _arguments, grant = checked
        seeds = checked.seeds
    except _DENIALS:
        raise
    except InvalidArguments as refusal:
        if not refusal.after_authorize and refuses_without_arguments(
            binding, principal, config=config, pool_seeds=pool_seeds, call_context=context
        ):
            raise NotPermitted() from None
        left = refusal
    except (DispatchError, ServiceError) as refusal:
        left = refusal
    except Exception as exc:
        if exception_handler_for(exc, exception_map) is None:
            raise
        left = exc
    return KernelAdmission(
        principal=principal, grant=grant, call_context=context, seeds=seeds, refusal=left
    )


def admit_kernel_tool_call(
    binding: KernelToolBinding,
    arguments: dict[str, Any],
    context: MCPCallContext,
    dispatch_context: dict[str, Any],
) -> KernelAdmission | JsonRpcError | dict[str, Any]:
    """``admit_kernel_call`` for a ``tools/call`` over the wire, a denial as its answer."""
    dispatched, _page = page_request(binding, arguments, context.config)
    scene = KernelRefusalScene(
        arguments=arguments,
        config=context.config,
        conventions=context.conventions,
        denials_as_tool_errors=denies_as_tool_errors(binding, context.config),
    )
    try:
        return admit_kernel_call(
            binding,
            without_raw_values(binding, dispatched),
            user=context.token.user,
            config=context.config,
            pool_seeds=context.pool_seeds,
            unknown_arguments=binding.unknown_arguments,
            context=dispatch_context,
            exception_map=context.exception_map,
        )
    except _DENIALS as exc:
        return on_the_wire(answer_kernel_refusal(exc, scene))
    except PermissionDenied as exc:
        denied = denial_as_tool_error(exc, binding, context.config)
        if denied is None:
            raise
        return denied.to_dict()


def denies_as_tool_errors(binding: KernelToolBinding, config: MCPConfig) -> bool:
    """Whether ``binding`` answers a denial after its scopes as a result, else the server does."""
    return bool(resolve_bound(binding.denials_as_tool_errors, config.denials_as_tool_errors))


def denial_as_tool_error(
    exc: Exception, binding: KernelToolBinding, config: MCPConfig
) -> ToolResult | None:
    """Django's ``PermissionDenied`` as the ``permission_denied`` result, on a tool answering so."""
    if isinstance(exc, PermissionDenied) and denies_as_tool_errors(binding, config):
        return denial_result(exc)
    return None


def admit_kernel_read(
    binding: KernelResourceBinding, variables: dict[str, str], context: MCPCallContext
) -> KernelAdmission | JsonRpcError:
    """``admit_kernel_call`` for a ``resources/read``, a denial as its answer."""
    dispatched = caller_context(context, binding.name)
    arguments: dict[str, Any]
    try:
        arguments = coerce_flat(binding.spec.parameters(call_context=dispatched), variables)
    except InvalidArguments:
        arguments = dict(variables)
    try:
        return admit_kernel_call(
            binding,
            arguments,
            user=context.token.user,
            config=context.config,
            pool_seeds=context.pool_seeds,
            unknown_arguments=UnknownArguments.REJECT,
            context=dispatched,
        )
    except _DENIALS as exc:
        return resource_refusal(
            exc,
            KernelRefusalScene(
                arguments=variables, config=context.config, conventions=context.conventions
            ),
        )


def page_request(
    binding: KernelToolBinding, arguments: dict[str, Any], config: MCPConfig
) -> tuple[dict[str, Any], KernelPageRequest | None]:
    """Split a paginated ``LIST`` tool's ``page`` / ``limit`` off its arguments."""
    if not binding.paginate:
        return arguments, None
    remaining = {name: value for name, value in arguments.items() if name not in PAGING_ARGUMENTS}
    return remaining, KernelPageRequest(
        page=_coerce_int(arguments.get("page"), default=1),
        limit=_coerce_int(arguments.get("limit"), default=DEFAULT_PAGE_SIZE),
        max_page_size=resolve_bound(binding.max_page_size, config.max_page_size),
        include_total=includes_total(binding, config),
    )


def without_raw_values(binding: KernelToolBinding, arguments: dict[str, Any]) -> dict[str, Any]:
    """``arguments`` as the spec's checks are asked of them, even where ``raw_values`` is wrong."""
    if not binding.audience_projection.offers_raw_values():
        return arguments
    return {name: value for name, value in arguments.items() if name != RAW_VALUES_ARGUMENT}


def found_no_row(admission: KernelAdmission) -> bool:
    """Whether the admission's ``build`` found no row, which the run would only find again."""
    return isinstance(admission.refusal, ContextRowNotFound)


def raw_values_request(
    binding: KernelToolBinding, arguments: dict[str, Any], admission: KernelAdmission
) -> tuple[Mapping[str, Any], AudienceProjection]:
    """``split_raw_values``, a wrong value refused after what the admission was refused with."""
    try:
        return split_raw_values(arguments, binding.audience_projection)
    except InvalidArguments:
        if admission.refusal is not None:
            raise admission.refusal from None
        raise


def present_tool_result(
    binding: KernelToolBinding,
    result: DispatchResult,
    page: KernelPageRequest | None,
    tools: ToolRegistry,
    *,
    projection: AudienceProjection,
    caller_hooks: CallerHooks,
    call_context: Mapping[str, Any],
    show_uncut: Callable[[Any], None] | None = None,
) -> Any:
    """``result`` presented for an agent, as one page when the tool paginates."""
    if page is None:
        presented = _present_for_agent(
            binding, result, tools, projection, caller_hooks, call_context, show_uncut
        )
        if presented is None and _presents_a_list(binding):
            return []
        return presented
    output: OutputPage = paginate_output(
        result.value,
        page=page.page,
        limit=page.limit,
        max_page_size=page.max_page_size,
        include_total=page.include_total,
    )
    rows = _present_for_agent(
        binding, replace(result, value=output.items), tools, projection, caller_hooks, call_context
    )
    return output.envelope(rows)


def _present_for_agent(
    binding: KernelToolBinding,
    result: DispatchResult,
    tools: ToolRegistry,
    projection: AudienceProjection,
    caller_hooks: CallerHooks,
    call_context: Mapping[str, Any],
    show_uncut: Callable[[Any], None] | None = None,
) -> Any:
    """``present_for_audience`` with tool links, cut; ``show_uncut`` is handed it whole after."""

    def shown(target: KernelToolBinding) -> bool:
        under = build_call_context(MCP_TRANSPORT, base=call_context, action=target.name)
        return admits_tool(caller_hooks.tool_gate, target, under)

    presented = with_tool_links(binding.spec, present(binding.spec, result), tools, shown)
    projected = project_payload(presented, projection)
    left = cut_result(caller_hooks.result_cut, binding, projected, ran_under(result))
    if show_uncut is not None:
        show_uncut(projected)
    return left


def ran_under(result: DispatchResult) -> dict[str, Any]:
    """The context a dispatched ``result``'s call ran under, what the spec's ``build`` added too."""
    return cast(PresentationContext, result.context).call_context


def _presents_a_list(binding: KernelToolBinding) -> bool:
    """Whether the kernel describes what ``binding`` presents as a list or nothing."""
    schema = spec_output_schema(binding.spec)
    return schema is not None and schema.get("type") == ["array", "null"]


def bound_unpaginated_rows(
    binding: KernelToolBinding,
    result: DispatchResult,
    page: KernelPageRequest | None,
    config: MCPConfig,
    *,
    exception_map: Mapping[type[Exception], ExceptionHandler],
    span: Any = None,
) -> DispatchResult | ToolResult:
    """``result`` with an unpaginated ``LIST`` tool's rows taken up to the row ceiling."""
    max_rows = resolve_bound(binding.max_page_size, config.max_page_size)
    if page is not None or binding.kind is not SelectorKind.LIST or max_rows is None:
        return result
    rows: Any = result.value
    try:
        window: Any = (
            rows[: max_rows + 1] if is_queryset(rows) else list(islice(rows, max_rows + 1))
        )
        over_the_ceiling = len(window) > max_rows
    except Exception as exc:
        handler = exception_handler_for(exc, exception_map)
        if handler is None:
            raise
        return answer_mapped_exception(handler, exc, config=config, span=span)
    if over_the_ceiling:
        return _over_row_ceiling(binding, max_rows)
    return replace(result, value=window)


def _over_row_ceiling(binding: KernelToolBinding, max_rows: int) -> ToolResult:
    """The refusal of an unpaginated result carrying more rows than the ceiling."""
    logger.warning(
        "Row bound exceeded: unpaginated tool %r resolved more than the %d row ceiling",
        binding.name,
        max_rows,
    )
    return build_error_tool_result(
        f"Tool {binding.name!r} is unpaginated and resolved more than this server's "
        f"{max_rows} row ceiling. Narrow the request (add or tighten a filter) and "
        "call again. The result was not truncated: an unpaginated payload carries "
        "nothing to say rows were dropped, so a partial one would look complete. "
        "Registering the tool with paginate=True lets it be read a page at a time.",
        error_type="result_too_large",
    )


def not_found_result(binding: KernelToolBinding) -> ToolResult:
    """A ``not_found`` dispatch result as the tool's ``not_found`` error result."""
    if binding.kind is SelectorKind.LIST:
        return build_error_tool_result(f"{binding.name}: not found", error_type="not_found")
    return build_error_tool_result(
        f"{binding.name}: no matching instance found", error_type="not_found"
    )


def tool_result(binding: KernelToolBinding, payload: Any, *, config: MCPConfig) -> ToolResult:
    """The successful ``tools/call`` result for ``payload``; a file is read under the ceiling."""
    if isinstance(payload, FileResult):
        if binding.content_kind not in FILE_CONTENT_KINDS:
            payload.close()
            return build_error_tool_result(
                f"Tool {binding.name!r} produced a FileResult, and its spec presents no file. "
                "Present it through FilePresenter(content_type), which declares the file.",
                error_type="output_encoding",
            )
        label = f"Tool {binding.name!r}"
        kind = file_content_kind(payload.content_type or binding.content_mime_type or "")
        if kind is not binding.content_kind:
            payload.close()
            return build_error_tool_result(
                f"{label} produced a {payload.content_type!r} file, which a tool serves as "
                f"{kind.name}, where its FilePresenter declares {binding.content_kind.name}. "
                "Return a file of the presenter's kind.",
                error_type="output_encoding",
            )
        ceiling = resolve_bound(binding.max_result_bytes, config.max_result_bytes)
        envelope = _presented(binding, _emptied(payload), config).to_dict()
        read = _read_file(payload, _file_budget(ceiling, envelope))
        if isinstance(read, FileTooLarge):
            note = _file_not_sent(label, payload, ceiling, read)
            return ToolResult(content=[ToolContentBlock.text_block(note)])
        if isinstance(read, TypeError):
            return build_error_tool_result(f"{label}: {read}", error_type="output_encoding")
        payload = read
    elif binding.content_kind in FILE_CONTENT_KINDS:
        return build_tool_result(None, include_structured_content=False)
    return _presented(binding, payload, config)


def _presented(binding: KernelToolBinding, payload: Any, config: MCPConfig) -> ToolResult:
    """The successful ``tools/call`` result carrying ``payload`` as ``binding`` declares it."""
    _emit_output_schema, emit_structured_content = resolve_structured_output(
        include_output_schema_override=binding.include_output_schema,
        include_structured_content_override=binding.include_structured_content,
        binding_name=binding.name,
        default_output_schema=config.include_output_schema,
        default_structured_content=config.include_structured_content,
    )
    return build_tool_result(
        payload,
        include_structured_content=emit_structured_content,
        content_kind=binding.content_kind,
        content_mime_type=binding.content_mime_type,
        binding_name=binding.name,
    )


def on_the_wire(
    answer: ToolResult | dict[str, Any] | JsonRpcError,
) -> dict[str, Any] | JsonRpcError:
    """An answer as a ``tools/call`` handler returns it: a tool result as its dict."""
    return answer.to_dict() if isinstance(answer, ToolResult) else answer


def resource_read_result(
    binding: KernelResourceBinding,
    uri: str,
    result: DispatchResult,
    payload: Any,
    context: MCPCallContext,
) -> dict[str, Any] | JsonRpcError:
    """The ``resources/read`` answer for a kernel resource's dispatch ``result``."""
    if result.kind == "not_found":
        return JsonRpcError(
            resource_not_found_code(context.protocol_version),
            f"Resource not found: {uri!r}",
            data={"uri": uri},
        )
    media_type: str | None = None
    if isinstance(payload, FileResult):
        if binding.encoding is not ResourceEncoding.BLOB:
            payload.close()
            return JsonRpcError(
                JsonRpcErrorCode.INTERNAL_ERROR,
                f"Resource {binding.name!r} produced a FileResult, and its spec presents no "
                "file. Present it through FilePresenter(content_type), which declares the file.",
            )
        media_type = payload.content_type
        ceiling = resource_ceiling(binding, context.config)
        empty = _blob_contents(b"", binding, uri, media_type)
        envelope = resource_answer_body(empty, binding, context)
        read = _read_file(payload, _file_budget(ceiling, envelope))
        if isinstance(read, FileTooLarge):
            note = _file_not_sent(f"Resource {uri!r}", payload, ceiling, read)
            text = ResourceContents(uri=uri, mime_type="text/plain", text=note, meta=empty.meta)
            return resource_read_answer(text, binding, uri, context)
        if isinstance(read, TypeError):
            return JsonRpcError(JsonRpcErrorCode.INTERNAL_ERROR, f"Resource {uri!r}: {read}")
        payload = read.content
    contents = encode_resource_contents(payload, binding=binding, uri=uri, producer=_PRESENTED_BY)
    if isinstance(contents, JsonRpcError):
        return contents
    if media_type is not None:
        contents = replace(contents, mime_type=media_type)
    return resource_read_answer(contents, binding, uri, context)


def _blob_contents(
    data: bytes, binding: KernelResourceBinding, uri: str, media_type: str | None
) -> ResourceContents:
    """The ``contents`` block a file resource answers for ``data``."""
    contents = encode_resource_contents(data, binding=binding, uri=uri, producer=_PRESENTED_BY)
    assert isinstance(contents, ResourceContents)  # noqa: S101 — bytes under BLOB always encode
    return contents if media_type is None else replace(contents, mime_type=media_type)


def _emptied(file: FileResult) -> FileResult:
    """``file``'s name and type around no bytes, to measure the answer around its content."""
    return FileResult(b"", filename=file.filename, content_type=file.content_type)


def _file_budget(ceiling: int | None, envelope: Any) -> int | None:
    """The most bytes whose base64, in ``envelope`` around no file, keeps it under ``ceiling``."""
    if ceiling is None:
        return None
    spare = ceiling - len(encode_json(envelope).encode("utf-8"))
    return max(spare, 0) // 4 * 3


def _read_file(file: FileResult, budget: int | None) -> FileResult | FileTooLarge | TypeError:
    """``file`` read up to ``budget`` bytes, or why it was not; it is closed."""
    try:
        return FileResult(file.read(budget), filename=file.filename, content_type=file.content_type)
    except (FileTooLarge, TypeError) as exc:
        return exc


def _file_not_sent(label: str, file: FileResult, ceiling: int | None, exc: FileTooLarge) -> str:
    """The note for a file over the ceiling, worded as django-spec-agents words its own."""
    size = f"{file.size} bytes" if file.size is not None else f"at least {exc.max_bytes + 1} bytes"
    logger.warning(
        "Result bound exceeded: %s produced a %s file over a %s byte ceiling", label, size, ceiling
    )
    return (
        f"[{file.filename}] is a {file.content_type} file ({size}), over the {ceiling}-byte "
        "limit for returning a file's contents once base64-encoded; it was described rather "
        "than sent."
    )


def resource_refusal(exc: DispatchError | ServiceError, scene: KernelRefusalScene) -> JsonRpcError:
    """A kernel refusal on ``resources/read``, where there is no ``isError`` result."""
    if isinstance(exc, InvalidArguments):
        return invalid_arguments_error(exc.detail, scene.arguments, scene.config)
    answer = answer_kernel_refusal(exc, scene)
    if isinstance(answer, JsonRpcError):
        return answer
    raise exc


def invalid_arguments_error(
    detail: Any, arguments: Mapping[str, Any], config: MCPConfig
) -> JsonRpcError:
    """The ``-32602`` a ``resources/read`` answers for arguments it refuses."""
    return JsonRpcError(
        JsonRpcErrorCode.INVALID_PARAMS,
        "Invalid arguments",
        data=json.loads(
            json.dumps(
                validation_error_data(
                    detail, arguments, include_value=config.include_validation_value
                ),
                default=str,
            )
        ),
    )


def tool_refusal_scene(
    binding: KernelToolBinding,
    arguments: dict[str, Any],
    prior: ResolvedInput,
    context: MCPCallContext,
    otel_span: Any,
    dispatch_context: dict[str, Any],
) -> KernelRefusalScene:
    """The scene a ``tools/call`` refusal is answered in, on either transport."""
    return KernelRefusalScene(
        arguments=arguments,
        config=context.config,
        conventions=context.conventions,
        input_round=None
        if binding.is_selector
        else KernelInputRound(
            prior, context, admitted_arguments(binding, context.pool_seeds, dispatch_context)
        ),
        span=otel_span,
        denials_as_tool_errors=denies_as_tool_errors(binding, context.config),
    )


def admitted_arguments(
    binding: KernelToolBinding, pool_seeds: PoolSeeds, dispatch_context: dict[str, Any]
) -> frozenset[str]:
    """The argument names a client may answer an ``AdditionalInputRequired`` under."""
    owned = server_owned_keys(binding.spec, pool_seeds=pool_seeds, call_context=dispatch_context)
    return frozenset(binding.spec.parameters(call_context=dispatch_context).names()) - (
        binding.server_arguments.names() | owned
    )


def _coerce_int(value: Any, *, default: int) -> int:
    """``value`` as an int, or ``default`` for anything that is not one."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


__all__ = [
    "AdmittedCall",
    "tool_refusal_scene",
    "KernelAdmission",
    "KernelPageRequest",
    "acaller_context",
    "admit_kernel_call",
    "admit_kernel_read",
    "admit_kernel_tool_call",
    "admits_tool",
    "admits_without_arguments",
    "ask_call_context_base",
    "bound_unpaginated_rows",
    "call_context",
    "base_in_time",
    "caller_context",
    "carry_token",
    "copy_request",
    "denial_as_tool_error",
    "denies_as_tool_errors",
    "gate_in_time",
    "invalid_arguments_error",
    "not_found_result",
    "on_the_wire",
    "page_request",
    "principal_of",
    "present_tool_result",
    "resource_read_result",
    "ran_under",
    "found_no_row",
    "raw_values_request",
    "resolve_tool_call",
    "resource_refusal",
    "seat",
    "tool_call_context",
    "tool_named",
    "tool_result",
    "unguarded_grant",
    "without_raw_values",
]
