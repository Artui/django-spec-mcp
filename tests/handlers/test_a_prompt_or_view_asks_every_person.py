from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_service_specs import (
    ActingFor,
    AllOf,
    AnyOf,
    Impersonating,
    NoneOf,
    NotPermitted,
    PermissionCheck,
    ServiceSpec,
    Unrestricted,
    authorize,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers.handle_completion_complete import handle_completion_complete
from django_spec_mcp.handlers.handle_prompts_get import handle_prompts_get
from django_spec_mcp.handlers.handle_prompts_get_async import handle_prompts_get_async
from django_spec_mcp.handlers.handle_prompts_list import handle_prompts_list
from django_spec_mcp.handlers.handle_resources_list import handle_resources_list
from django_spec_mcp.handlers.handle_resources_read import handle_resources_read
from django_spec_mcp.handlers.handle_resources_read_async import handle_resources_read_async
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.prompt_argument import PromptArgument
from django_spec_mcp.subscriptions.grant_subscription import grant_subscription
from django_spec_mcp.subscriptions.types.subscription_filter import SubscriptionFilter
from django_spec_mcp.types.json_rpc_error_code import JsonRpcErrorCode
from tests.testapp.impersonation_policy import POLICY
from tests.utils import make_server

STAFF = User(username="staff", is_staff=True)
AGENT = User(username="agent")
CUSTOMER = User(username="customer")
VIEW = "ui://board.html"


class RefusesNamed(PermissionCheck):
    """Refuses one username and records everyone it was asked about."""

    def __init__(self, username: str | None = None) -> None:
        self.username = username
        self.asked: list[str | None] = []

    def has_permission(self, principal: Any, spec: Any) -> bool:
        username = getattr(principal, "username", None)
        self.asked.append(username)
        return username != self.username


class NoImpersonator(PermissionCheck):
    """A prompt's own refusal of an impersonated call, whose default admits a plain one."""

    def has_permission(self, principal: Any, spec: Any, *, impersonator: Any = None) -> bool:
        return impersonator is None


def _server(*checks: PermissionCheck) -> MCPServer:
    server = make_server()
    server.register_prompt(
        name="p",
        render=lambda: "hi",
        arguments=[PromptArgument(name="topic")],
        completions={"topic": lambda: ["tax"]},
        permissions=list(checks),
    )
    server.register_ui_resource(
        name="board", uri=VIEW, html="<p>board</p>", permissions=list(checks)
    )
    return server


def _ctx(server: MCPServer, user: Any) -> MCPCallContext:
    return MCPCallContext(
        http_request=HttpRequest(),
        token=TokenInfo(user=user),
        tools=server.tools,
        resources=server.resources,
        prompts=server.prompts,
        protocol_version="2025-11-25",
        config=dataclasses.replace(build_mcp_config(), filter_listings_by_permissions=True),
    )


_COMPLETION = {
    "ref": {"type": "ref/prompt", "name": "p"},
    "argument": {"name": "topic", "value": ""},
}
CALLS: dict[str, Callable[[MCPCallContext], Any]] = {
    "prompt": lambda context: handle_prompts_get({"name": "p"}, context),
    "prompt-async": lambda context: async_to_sync(handle_prompts_get_async)({"name": "p"}, context),
    "view": lambda context: handle_resources_read({"uri": VIEW}, context),
    "view-async": lambda context: async_to_sync(handle_resources_read_async)(
        {"uri": VIEW}, context
    ),
    "completion": lambda context: handle_completion_complete(_COMPLETION, context),
}
every_call = pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)


def _offered(server: MCPServer, user: Any) -> tuple[list[str], list[str], tuple[str, ...]]:
    """The prompts and views listed for ``user``, and the views it may watch."""
    prompts: Any = handle_prompts_list(None, _ctx(server, user))
    views: Any = handle_resources_list(None, _ctx(server, user))
    watched, _topics = grant_subscription(
        SubscriptionFilter(resource_uris=(VIEW,)), _ctx(server, user)
    )
    return (
        [prompt["name"] for prompt in prompts["prompts"]],
        [view["uri"] for view in views["resources"]],
        watched.resource_uris,
    )


OFFERED = (["p"], [VIEW], (VIEW,))
NOTHING: tuple[list[str], list[str], tuple[str, ...]] = ([], [], ())


def _refused(answer: Any) -> None:
    assert isinstance(answer, JsonRpcError), answer
    assert (answer.code, answer.message, answer.data) == (
        JsonRpcErrorCode.FORBIDDEN,
        "Insufficient permission",
        None,
    )


# ---------- a chain ----------


@every_call
@pytest.mark.parametrize("refused", ["staff", "agent", "customer"])
def test_a_link_refused_refuses_the_chain(call: Any, refused: str) -> None:
    server = _server(RefusesNamed(refused))
    _refused(call(_ctx(server, ActingFor((STAFF, AGENT, CUSTOMER)))))


@pytest.mark.parametrize("refused", ["staff", "agent", "customer"])
def test_a_prompt_or_view_a_link_may_not_use_is_not_offered(refused: str) -> None:
    server = _server(RefusesNamed(refused))
    assert _offered(server, ActingFor((STAFF, AGENT, CUSTOMER))) == NOTHING


@every_call
def test_a_chain_every_link_passes_is_admitted(call: Any) -> None:
    check = RefusesNamed()
    server = _server(check)
    chain = ActingFor((STAFF, AGENT, CUSTOMER))
    assert not isinstance(call(_ctx(server, chain)), JsonRpcError)
    assert check.asked == ["staff", "agent", "customer"]
    assert _offered(server, chain) == OFFERED


@pytest.mark.parametrize("position", [0, 1, 2])
def test_a_chain_with_a_deactivated_link_is_refused(position: int) -> None:
    links = [STAFF, AGENT, CUSTOMER]
    links[position] = User(username="gone", is_active=False)
    server = _server(Unrestricted())
    _refused(CALLS["prompt"](_ctx(server, ActingFor(links))))


# ---------- an impersonation ----------


@every_call
def test_the_checks_are_asked_about_the_subject_alone(call: Any, settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    check = RefusesNamed("staff")
    server = _server(check)
    assert not isinstance(call(_ctx(server, Impersonating(STAFF, CUSTOMER))), JsonRpcError)
    assert check.asked == ["customer"]
    _refused(call(_ctx(_server(RefusesNamed("customer")), Impersonating(STAFF, CUSTOMER))))


@every_call
def test_an_impersonation_the_policy_refuses_is_refused(call: Any, settings: Any) -> None:
    check = RefusesNamed()
    server = _server(check)
    _refused(call(_ctx(server, Impersonating(STAFF, CUSTOMER))))
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    _refused(call(_ctx(server, Impersonating(AGENT, CUSTOMER))))
    assert check.asked == []


def test_a_refused_impersonation_is_offered_nothing(settings: Any) -> None:
    server = _server(Unrestricted())
    assert _offered(server, Impersonating(STAFF, CUSTOMER)) == NOTHING
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    assert _offered(server, Impersonating(STAFF, CUSTOMER)) == OFFERED
    assert _offered(server, Impersonating(AGENT, CUSTOMER)) == NOTHING


@pytest.mark.parametrize("gone", ["actor", "subject"])
def test_either_person_deactivated_is_refused_before_the_policy(gone: str, settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.no.such.policy"
    people = {"actor": STAFF, "subject": CUSTOMER, gone: User(is_active=False, is_staff=True)}
    _refused(CALLS["prompt"](_ctx(_server(Unrestricted()), Impersonating(**people))))


def test_a_policy_that_cannot_be_asked_is_a_fault_not_a_refusal(settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.testapp.models.Invoice"
    with pytest.raises(ImproperlyConfigured, match="names the class Invoice"):
        CALLS["prompt"](_ctx(_server(Unrestricted()), Impersonating(STAFF, CUSTOMER)))


@every_call
@pytest.mark.parametrize(
    "check", [NoImpersonator(), AllOf(NoImpersonator())], ids=["alone", "in-a-combinator"]
)
def test_a_check_naming_the_impersonator_is_handed_the_actor(
    call: Any, check: PermissionCheck, settings: Any
) -> None:
    """Its default would otherwise read an impersonated call as a plain one."""
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    server = _server(check)
    _refused(call(_ctx(server, Impersonating(STAFF, CUSTOMER))))
    assert not isinstance(call(_ctx(server, CUSTOMER)), JsonRpcError)
    assert not isinstance(call(_ctx(server, ActingFor((STAFF, CUSTOMER)))), JsonRpcError)


# ---------- a check behind ``functools.wraps``, or inside a combinator ----------


def _refusing_impersonation(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(self: Any, principal: Any, spec: Any, *, impersonator: Any = None) -> Any:
        return impersonator is None and method(self, principal, spec)

    return wrapper


def _passing_on(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(self: Any, principal: Any, spec: Any) -> Any:
        return method(self, principal, spec)

    return wrapper


class WrapperNamesIt(PermissionCheck):
    """The wrapper declares ``impersonator``; the method it wraps does not."""

    @_refusing_impersonation
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return True


class OnlyTheWrappedNamesIt(PermissionCheck):
    """The method declares ``impersonator``; the wrapper takes no keyword for it."""

    @_passing_on
    def has_permission(self, principal: Any, spec: Any, *, impersonator: Any = None) -> bool:
        return impersonator is None


def _kernel_admits(check: PermissionCheck, principal: Any) -> bool:
    spec = ServiceSpec(service=lambda: None, permissions=[check], allow_impersonation=True)
    try:
        authorize(spec, principal)
    except NotPermitted:
        return False
    return True


@every_call
@pytest.mark.parametrize(
    ("check", "plain", "impersonated"),
    [
        (WrapperNamesIt(), True, False),
        (OnlyTheWrappedNamesIt(), True, True),
        (AllOf(NoImpersonator()), True, False),
        (AnyOf(NoImpersonator()), True, False),
        (NoneOf(NoImpersonator()), False, True),
    ],
    ids=[
        "wrapper-names-it",
        "only-the-wrapped-names-it",
        "all-of",
        "any-of",
        "none-of",
    ],
)
def test_a_prompt_or_view_answers_a_check_as_the_kernel_does(
    call: Any, check: PermissionCheck, plain: bool, impersonated: bool, settings: Any
) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    server = _server(check)
    for principal, admitted in ((CUSTOMER, plain), (Impersonating(STAFF, CUSTOMER), impersonated)):
        assert _kernel_admits(check, principal) is admitted
        answer = call(_ctx(server, principal))
        if admitted:
            assert not isinstance(answer, JsonRpcError), answer
        else:
            _refused(answer)
