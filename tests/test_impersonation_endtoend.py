from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser, User
from django.http import HttpRequest
from django.test import AsyncClient, Client, override_settings
from django_service_specs import (
    ActingFor,
    Affordance,
    Impersonating,
    NotPermitted,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.auth.rate_limits.fixed_window_rate_limit import FixedWindowRateLimit
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.prompt_argument import PromptArgument
from django_spec_mcp.registry.types.resource_binding import ResourceBinding
from django_spec_mcp.transport.in_memory_session_store import InMemorySessionStore
from django_spec_mcp.types.resource_encoding import ResourceEncoding
from tests.testapp.impersonation_policy import POLICY, QUERYING_POLICY
from tests.testapp.urlconf_for import urlconf_for

STAFF = User(pk=7, username="staff", is_staff=True)
CUSTOMER = User(pk=8, username="customer")
MODERN = "2026-07-28"
LEGACY = "2025-11-25"

CALLERS: dict[str, Any] = {
    "staff": STAFF,
    "customer": CUSTOMER,
    "staff-as-customer": Impersonating(STAFF, CUSTOMER),
    "customer-as-staff": Impersonating(CUSTOMER, STAFF),
    "staff-for-customer": ActingFor((STAFF, CUSTOMER)),
    "nobody": None,
}


class TokenBackend(AllowAnyBackend):
    """The bearer token names a caller in ``CALLERS``; the request it was asked with is kept."""

    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []

    def authenticate(self, request: HttpRequest) -> TokenInfo | None:
        self.requests.append(request)
        name = request.headers["Authorization"].removeprefix("Bearer ")
        return TokenInfo(user=CALLERS[name])


class IsCustomer(PermissionCheck):
    """Admits the customer, and nobody else."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return getattr(principal, "username", None) == "customer"


def _name(person: Any) -> str:
    if isinstance(person, ActingFor):
        return "+".join(link.username for link in person.chain)
    return getattr(person, "username", "") or type(person).__name__


def _who(*, user: Any, request: Any, impersonator: Any) -> str:
    """Who the code was told is asking: the pool's user, the request's two readers, the actor."""
    aread = async_to_sync(request.auser)()
    names = [_name(person) for person in (user, request.user, aread)]
    return "/".join([*names, "-" if impersonator is None else _name(impersonator)])


AS_CUSTOMER = "customer/customer/customer/staff"
PLAIN_CUSTOMER = "customer/customer/customer/-"
CHAIN = "+".join(["staff", "customer"])
AS_CHAIN = f"{CHAIN}/{CHAIN}/{CHAIN}/-"


def _row(*, user: Any, request: Any, impersonator: Any) -> dict[str, str]:
    return {"who": _who(user=user, request=request, impersonator=impersonator)}


def _customer_only(*, user: Any) -> bool:
    return getattr(user, "username", None) == "customer"


def build_server(backend: Any = None, **options: Any) -> MCPServer:
    server = MCPServer(
        name="two-people",
        auth_backend=backend or TokenBackend(),
        session_store=InMemorySessionStore(),
        **options,
    )
    server.register_tool(
        SelectorSpec(kind=SelectorKind.RETRIEVE, selector=_row, permissions=[Unrestricted()]),
        name="who",
    )
    server.register_tool(
        ServiceSpec(
            service=lambda *, user: {"who": _name(user)},
            permissions=[IsCustomer()],
            atomic=False,
        ),
        name="customer_only",
    )
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_row,
            permissions=[Unrestricted()],
            allow_impersonation=False,
        ),
        name="never_impersonated",
    )
    server.register_tool(
        ServiceSpec(
            service=lambda *, user: {"who": _name(user)},
            permissions=[Unrestricted()],
            atomic=False,
            affordances=[Affordance(code="customers", reason="Customers.", when=_customer_only)],
        ),
        name="offered_to_customers",
    )
    server.register_resource(
        SelectorSpec(kind=SelectorKind.RETRIEVE, selector=_row, permissions=[Unrestricted()]),
        name="who",
        uri_template="who://spec",
    )
    server.resources.register(
        ResourceBinding(
            name="view",
            uri_template="who://view/{impersonator}",
            description=None,
            selector=lambda *, user, request, impersonator: _who(
                user=user, request=request, impersonator=impersonator
            ),
            mime_type="text/plain",
            encoding=ResourceEncoding.TEXT,
        )
    )
    server.register_prompt(
        name="who",
        render=_who,
        arguments=[PromptArgument(name="topic")],
        completions={
            "topic": lambda user, request, impersonator: [
                _who(user=user, request=request, impersonator=impersonator)
            ]
        },
        permissions=[Unrestricted()],
    )
    return server


class Wire:
    """One mounted endpoint, asked as any caller."""

    def __init__(self, server: MCPServer, *, is_async: bool, era: str) -> None:
        self.is_async = is_async
        self.era = era
        self.client: Any = AsyncClient() if is_async else Client()
        self.urlconf = urlconf_for(server, is_async=is_async)

    def send(self, caller: str, method: str, params: dict[str, Any], **headers: str) -> Any:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        sent = {"Authorization": f"Bearer {caller}", "Mcp-Protocol-Version": self.era, **headers}
        with override_settings(ROOT_URLCONF=self.urlconf):
            asked = self.client.post(
                "/mcp/", data=json.dumps(body), content_type="application/json", headers=sent
            )
            return async_to_sync(_awaited)(asked) if self.is_async else asked

    def ask(self, caller: str, method: str, params: dict[str, Any]) -> Any:
        """The response of ``method``, inside whatever the era needs around it."""
        if self.era == LEGACY:
            opened = self.send(caller, "initialize", _INITIALIZE)
            if opened.status_code != 200:
                return opened
            return self.send(caller, method, params, **{"Mcp-Session-Id": opened["Mcp-Session-Id"]})
        named = params.get("name", params.get("uri"))
        return self.send(
            caller,
            method,
            {**params, "_meta": _META},
            **{"Mcp-Method": method, **({} if named is None else {"Mcp-Name": named})},
        )

    def result(self, caller: str, method: str, params: dict[str, Any]) -> Any:
        response = self.ask(caller, method, params)
        assert response.status_code == 200, response.content
        return json.loads(response.content)["result"]


async def _awaited(response: Any) -> Any:
    return await response


_INITIALIZE = {
    "protocolVersion": LEGACY,
    "capabilities": {},
    "clientInfo": {"name": "pytest", "version": "0"},
}
_META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "pytest", "version": "0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


@pytest.fixture(
    params=[(False, LEGACY), (False, MODERN), (True, LEGACY), (True, MODERN)],
    ids=["sync-legacy", "sync-modern", "async-legacy", "async-modern"],
)
def mount(request: pytest.FixtureRequest) -> Iterator[Any]:
    is_async, era = request.param
    yield lambda server: Wire(server, is_async=is_async, era=era)


@pytest.fixture
def allowed(settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY


def _said(wire: Wire, caller: str) -> dict[str, str]:
    """What each kind of code answers when it is asked who is asking."""
    tool = wire.result(caller, "tools/call", {"name": "who", "arguments": {}})
    resource = wire.result(caller, "resources/read", {"uri": "who://spec"})
    view = wire.result(caller, "resources/read", {"uri": "who://view/forged"})
    prompt = wire.result(
        caller, "prompts/get", {"name": "who", "arguments": {"impersonator": "forged"}}
    )
    completed = wire.result(
        caller,
        "completion/complete",
        {
            "ref": {"type": "ref/prompt", "name": "who"},
            "argument": {"name": "topic", "value": ""},
            "context": {"arguments": {"impersonator": "forged"}},
        },
    )
    return {
        "tool": tool["structuredContent"]["who"],
        "resource": json.loads(resource["contents"][0]["text"])["who"],
        "view": view["contents"][0]["text"],
        "prompt": prompt["messages"][0]["content"]["text"],
        "completion": completed["completion"]["values"][0],
    }


def _everywhere(answer: str) -> dict[str, str]:
    return dict.fromkeys(["tool", "resource", "view", "prompt", "completion"], answer)


@pytest.mark.usefixtures("allowed")
def test_an_impersonated_token_is_answered_as_the_subject(mount: Any) -> None:
    assert _said(mount(build_server()), "staff-as-customer") == _everywhere(AS_CUSTOMER)


@pytest.mark.django_db(transaction=True)
def test_a_policy_may_query_on_either_transport(mount: Any, settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = QUERYING_POLICY
    server = build_server(config=build_mcp_config(filter_listings_by_permissions=True))
    wire = mount(server)
    assert _said(wire, "staff-as-customer") == _everywhere(AS_CUSTOMER)
    assert "who" in _listed(wire, "staff-as-customer")
    assert wire.ask("customer-as-staff", "tools/list", {}).status_code == 403
    called: Any = async_to_sync(server.acall_tool)("who", user=PAIR)
    listed: Any = async_to_sync(server.alist_tools)(user=PAIR)
    assert called["structuredContent"] == {"who": AS_CUSTOMER}
    assert "who" in [tool["name"] for tool in listed["tools"]]


def test_a_plain_token_is_answered_as_its_user(mount: Any) -> None:
    assert _said(mount(build_server()), "customer") == _everywhere(PLAIN_CUSTOMER)


def test_a_chain_is_handed_whole(mount: Any) -> None:
    assert _said(mount(build_server()), "staff-for-customer") == _everywhere(AS_CHAIN)


@pytest.mark.usefixtures("allowed")
def test_the_checks_judge_the_subject_and_every_link_of_a_chain(mount: Any) -> None:
    wire = mount(build_server())
    call = {"name": "customer_only", "arguments": {}}
    answer = wire.result("staff-as-customer", "tools/call", call)
    assert answer["structuredContent"] == {"who": "customer"}
    assert wire.ask("staff", "tools/call", call).status_code == 403
    assert wire.ask("staff-for-customer", "tools/call", call).status_code == 403


@pytest.mark.usefixtures("allowed")
def test_a_spec_may_refuse_an_impersonated_call(mount: Any) -> None:
    wire = mount(build_server())
    call = {"name": "never_impersonated", "arguments": {}}
    assert wire.ask("staff-as-customer", "tools/call", call).status_code == 403
    assert wire.ask("customer", "tools/call", call).status_code == 200


def _listed(wire: Wire, caller: str) -> list[str]:
    return [tool["name"] for tool in wire.result(caller, "tools/list", {})["tools"]]


@pytest.mark.usefixtures("allowed")
def test_a_filtered_listing_holds_what_the_caller_may_call(mount: Any) -> None:
    config = build_mcp_config(filter_listings_by_permissions=True)
    wire = mount(build_server(config=config))
    assert _listed(wire, "staff-as-customer") == ["who", "customer_only", "offered_to_customers"]
    assert _listed(wire, "staff-for-customer") == ["who", "never_impersonated"]


# ---------- a refused impersonation ----------

METHODS: dict[str, tuple[str, dict[str, Any]]] = {
    "tools/list": ("tools/list", {}),
    "tools/call": ("tools/call", {"name": "who", "arguments": {}}),
    "an-unknown-tool": ("tools/call", {"name": "no-such-tool", "arguments": {}}),
    "resources/list": ("resources/list", {}),
    "resources/read": ("resources/read", {"uri": "who://spec"}),
    "prompts/get": ("prompts/get", {"name": "who"}),
}


@pytest.mark.parametrize("policy", [None, POLICY], ids=["no-policy", "the-policy-says-no"])
@pytest.mark.parametrize("asked", METHODS.values(), ids=METHODS)
def test_a_refused_impersonation_is_refused_before_anyone_is_seated(
    mount: Any, asked: tuple[str, dict[str, Any]], policy: str | None, settings: Any, caplog: Any
) -> None:
    """One answer whatever was asked, and none of the project's code ran as the subject."""
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = policy
    told: list[str] = []

    def base(request: Any, token: Any) -> dict[str, Any]:
        told.append(_name(request.user))
        return {}

    def gate(binding: Any, call_context: Any) -> bool:
        told.append(binding.name)
        return True

    backend = TokenBackend()
    wire = mount(build_server(backend, call_context_base=base, tool_gate=gate))
    response = wire.ask("customer-as-staff", *asked)

    warned = [r for r in caplog.records if r.getMessage().startswith("Impersonation refused")]
    assert [(r.levelname, r.getMessage()) for r in warned] == [
        ("WARNING", "Impersonation refused for /mcp/")
    ]
    assert "customer-as-staff" not in caplog.text
    assert response.status_code == 403, response.content
    assert json.loads(response.content) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32006, "message": "Insufficient permission"},
    }
    assert "WWW-Authenticate" not in response
    assert told == []
    assert isinstance(backend.requests[-1].user, AnonymousUser)
    assert not hasattr(backend.requests[-1], "mcp_token")


def test_a_right_withdrawn_ends_the_session_on_its_next_request(settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    wire = Wire(build_server(), is_async=False, era=LEGACY)
    opened = wire.send("staff-as-customer", "initialize", _INITIALIZE)
    session = {"Mcp-Session-Id": opened["Mcp-Session-Id"]}
    assert wire.send("staff-as-customer", "tools/list", {}, **session).status_code == 200
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
    assert wire.send("staff-as-customer", "tools/list", {}, **session).status_code == 403


@pytest.mark.usefixtures("allowed")
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_neither_person_alone_may_use_the_pairs_session(is_async: bool) -> None:
    wire = Wire(build_server(), is_async=is_async, era=LEGACY)
    opened = wire.send("staff-as-customer", "initialize", _INITIALIZE)
    session = {"Mcp-Session-Id": opened["Mcp-Session-Id"]}
    for caller in ("staff", "customer", "staff-for-customer", "nobody"):
        assert wire.send(caller, "ping", {}, **session).status_code == 404, caller
    assert wire.send("staff-as-customer", "ping", {}, **session).status_code == 200


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_ending_a_session_asks_the_policy_too(is_async: bool, settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    wire = Wire(build_server(), is_async=is_async, era=LEGACY)
    opened = wire.send("staff-as-customer", "initialize", _INITIALIZE)
    headers = {
        "Authorization": "Bearer staff-as-customer",
        "Mcp-Protocol-Version": LEGACY,
        "Mcp-Session-Id": opened["Mcp-Session-Id"],
    }

    def end() -> int:
        with override_settings(ROOT_URLCONF=wire.urlconf):
            asked = wire.client.delete("/mcp/", headers=headers)
            return (async_to_sync(_awaited)(asked) if is_async else asked).status_code

    settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
    assert end() == 403
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    assert end() == 204


def test_opening_a_stream_asks_the_policy_too(settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY
    wire = Wire(build_server(), is_async=True, era=LEGACY)
    opened = wire.send("staff-as-customer", "initialize", _INITIALIZE)
    headers = {
        "Authorization": "Bearer staff-as-customer",
        "Mcp-Protocol-Version": LEGACY,
        "Mcp-Session-Id": opened["Mcp-Session-Id"],
    }

    async def status() -> int:
        response = await wire.client.get("/mcp/", headers=headers)
        if response.streaming:
            await response.streaming_content.aclose()
        return response.status_code

    with override_settings(ROOT_URLCONF=wire.urlconf):
        assert async_to_sync(status)() == 200
        settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
        assert async_to_sync(status)() == 403


# ---------- in process ----------

PAIR = Impersonating(STAFF, CUSTOMER)
REFUSED = Impersonating(CUSTOMER, STAFF)


def _refusal(answer: Any) -> None:
    assert isinstance(answer, JsonRpcError), answer
    assert (answer.code, answer.message, answer.data) == (-32006, "Insufficient permission", None)


@pytest.mark.usefixtures("allowed")
def test_an_in_process_call_is_answered_as_the_subject() -> None:
    server = build_server()
    called = server.call_tool("who", user=PAIR).to_dict()
    awaited: Any = async_to_sync(server.acall_tool)("who", user=PAIR)
    read: Any = async_to_sync(server.aread_resource)("who://view/x", user=PAIR)
    assert called["structuredContent"] == {"who": AS_CUSTOMER}
    assert awaited["structuredContent"] == {"who": AS_CUSTOMER}
    assert read["contents"][0]["text"] == AS_CUSTOMER


@pytest.mark.usefixtures("allowed")
def test_an_operation_condition_is_asked_about_the_subject() -> None:
    server = build_server()
    assert server.unavailable_tools(user=PAIR) == {}
    assert list(server.unavailable_tools(user=STAFF)) == ["offered_to_customers"]
    listed: Any = server.list_tools(user=PAIR)
    assert "offered_to_customers" in [tool["name"] for tool in listed["tools"]]


@pytest.mark.usefixtures("allowed")
@pytest.mark.parametrize(
    ("caller", "seated"),
    [("staff-as-customer", "customer"), ("staff-for-customer", "staff-for-customer")],
)
def test_a_hook_reads_the_seated_user_from_the_request_and_everyone_from_the_token(
    mount: Any, caller: str, seated: str
) -> None:
    read: list[tuple[Any, Any, Any]] = []

    def record(request: Any, token: Any) -> None:
        read.append((request.user, token.user, getattr(token.user, "username", "the default")))

    def base(request: Any, token: Any) -> dict[str, Any]:
        record(request, token)
        return {}

    def key(request: Any, token: Any) -> str:
        record(request, token)
        return "one-bucket"

    server = build_server(call_context_base=base)
    server.register_tool(
        ServiceSpec(service=lambda: {}, permissions=[Unrestricted()], atomic=False),
        name="limited",
        rate_limits=[FixedWindowRateLimit(max_calls=10, per_seconds=60, key=key)],
    )
    wire = mount(server)

    wire.result(caller, "tools/call", {"name": "limited", "arguments": {}})
    server.call_tool("who", user=CALLERS[caller])

    expected = (CALLERS[seated], CALLERS[caller], "the default")
    assert len(read) == 3
    assert read == [expected] * 3


@pytest.mark.usefixtures("allowed")
def test_a_refused_impersonation_runs_no_hook_in_process() -> None:
    told: list[str] = []

    def base(request: Any, token: Any) -> dict[str, Any]:
        told.append(_name(request.user))
        return {}

    server = build_server(call_context_base=base, tool_gate=lambda binding, call_context: False)
    with pytest.raises(NotPermitted):
        server.call_tool("who", user=REFUSED)
    _refusal(async_to_sync(server.acall_tool)("who", user=REFUSED))
    _refusal(async_to_sync(server.aread_resource)("who://spec", user=REFUSED))
    _refusal(server.list_tools(user=REFUSED))
    _refusal(async_to_sync(server.alist_tools)(user=REFUSED))
    assert server.unavailable_tools(user=REFUSED) == {}
    assert async_to_sync(server.aunavailable_tools)(user=REFUSED) == {}
    assert told == []
