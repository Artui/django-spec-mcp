from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Any

import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404
from django_service_specs import (
    AdditionalInputRequired,
    ContextArguments,
    DataclassPresenter,
    FieldAudience,
    FieldMarking,
    NotPermitted,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceNotFound,
    ServiceSpec,
    SpecRegistry,
    Unrestricted,
    ValidationContext,
    Validator,
    ValueFormatter,
)

from django_spec_mcp import MCPServer, TaskPolicy
from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.server.utils import UnboundedListWarning
from django_spec_mcp.subscriptions.in_memory_subscription_broker import InMemorySubscriptionBroker
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.testing import assert_tool_result_conforms
from tests.tasks.conftest import RecordingExecutor
from tests.utils import make_server, rpc

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.filterwarnings(f"ignore::{UnboundedListWarning.__module__}.UnboundedListWarning"),
]

EUROS = ValueFormatter(
    lambda amount: f"EUR {amount}",
    produces="string",
    schema={"description": "Euros."},
    raw_on_request=True,
)
CENTS = ValueFormatter(lambda cents: f"{cents} ct", produces="string", raw_on_request=True)
MASK = ValueFormatter(lambda number: f"**** {number[-4:]}", produces="string")
HIDDEN_EUROS = FieldMarking(audience=FieldAudience.HIDDEN, formatter=EUROS)


@dataclass
class _Line:
    ref: Annotated[str, FieldMarking.handle()] = "L-1"
    net: Annotated[Decimal, FieldMarking.formatted(EUROS)] = Decimal("1000.25")
    card: Annotated[str, FieldMarking.formatted(MASK)] = "5555555555554444"
    cost: Annotated[Decimal, HIDDEN_EUROS] = Decimal("9.99")


@dataclass
class _Invoice:
    id: Annotated[int, FieldMarking.handle()] = 7
    total: Annotated[Decimal, FieldMarking.formatted(EUROS)] = Decimal("1240.50")
    tax: Annotated[int, FieldMarking.formatted(CENTS)] = 4200
    due: Annotated[date, FieldMarking.timestamp("%d %b %Y", raw_on_request=True)] = date(2027, 2, 1)
    card: Annotated[str, FieldMarking.formatted(MASK)] = "4242424242424242"
    margin: Annotated[Decimal, HIDDEN_EUROS] = Decimal("99.99")
    lines: list[_Line] = field(default_factory=lambda: [_Line()])


@dataclass
class _Plain:
    """Formats a field and offers none of them raw."""

    id: int = 7
    card: Annotated[str, FieldMarking.formatted(MASK)] = "4242424242424242"


FORMATTED = {
    "id": 7,
    "total": "EUR 1240.50",
    "tax": "4200 ct",
    "due": "01 Feb 2027",
    "card": "**** 4242",
    "lines": [{"ref": "L-1", "net": "EUR 1000.25", "card": "**** 4444"}],
}
RAW = {
    "id": 7,
    "total": "1240.50",
    "tax": 4200,
    "due": "2027-02-01",
    "card": "**** 4242",
    "lines": [{"ref": "L-1", "net": "1000.25", "card": "**** 4444"}],
}


def _paged(row: dict[str, Any]) -> dict[str, Any]:
    return {"items": [row], "page": 1, "totalPages": 1, "hasNext": False}


class _Told(PermissionCheck):
    """Answers with what it was built with, keeping the arguments it was asked about."""

    def __init__(self, answer: bool | Exception = True) -> None:
        self.answer = answer
        self.asked: list[dict[str, Any]] = []

    def has_permission(self, principal: Any, spec: Any, *, arguments: Any) -> bool:
        self.asked.append(dict(arguments))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class _World:
    """One operation served as a page, a list and one object, each inline and as a task."""

    def __init__(self, *checks: PermissionCheck, output: type = _Invoice, **options: Any) -> None:
        self.ran: list[int | None] = []
        self.output = output
        self.checks = checks or [Unrestricted()]
        store = InMemoryTaskStore()
        self.server: MCPServer = make_server(
            task_store=store,
            task_executor=RecordingExecutor(store),
            subscription_broker=InMemorySubscriptionBroker(),
            **options,
        )
        for suffix, policy in (("", TaskPolicy.FORBIDDEN), ("_task", TaskPolicy.REQUIRED)):
            self._register("page", suffix, self.listing(), paginate=True, task_policy=policy)
            self._register("list", suffix, self.listing(), paginate=False, task_policy=policy)
            self._register("one", suffix, self.service(), task_policy=policy)

    def _register(self, name: str, suffix: str, spec: Any, **knobs: Any) -> None:
        self.server.register_tool(spec, name=name + suffix, description="d", **knobs)

    def _one(self, *, pk: int | None = None) -> Any:
        self.ran.append(pk)
        return self.output()

    def _rows(self, *, pk: int | None = None) -> list[Any]:
        return [self._one(pk=pk)]

    def listing(self) -> SelectorSpec:
        return SelectorSpec(
            kind=SelectorKind.LIST,
            selector=self._rows,
            reads=Parameters.of(Parameter("pk", "integer")),
            presenter=DataclassPresenter(self.output),
            permissions=self.checks,
        )

    def service(self) -> ServiceSpec:
        return ServiceSpec(
            service=self._one,
            reads=Parameters.of(Parameter("pk", "integer")),
            presenter=DataclassPresenter(self.output),
            permissions=self.checks,
            atomic=False,
        )

    def listed(self) -> dict[str, dict[str, Any]]:
        answer = rpc(self.server, False, "tools/list", {})
        return {tool["name"]: tool for tool in answer["result"]["tools"]}


def _wire(server: MCPServer, name: str, arguments: Any, is_async: bool, **meta: Any) -> Any:
    answer = rpc(server, is_async, "tools/call", {"name": name, "arguments": arguments}, **meta)
    return answer.get("result", answer.get("error"))


def _sync(server: MCPServer, name: str, arguments: Any) -> Any:
    return _wire(server, name, arguments, False)


def _async(server: MCPServer, name: str, arguments: Any) -> Any:
    return _wire(server, name, arguments, True)


def _streamed(server: MCPServer, name: str, arguments: Any) -> Any:
    return _wire(server, name, arguments, True, progressToken="p")


def _in_process(server: MCPServer, name: str, arguments: Any) -> Any:
    try:
        return server.call_tool(name, arguments, user=None).to_dict()
    except NotPermitted:
        return {"code": -32006, "message": "Insufficient permission"}


def _in_process_async(server: MCPServer, name: str, arguments: Any) -> Any:
    answer: Any = async_to_sync(server.acall_tool)(name, arguments, user=None)
    return answer if isinstance(answer, dict) else answer.to_dict()


def _as_task(server: MCPServer, name: str, arguments: Any, is_async: bool) -> Any:
    handle = _wire(server, f"{name}_task", arguments, is_async)
    if "taskId" not in handle:
        return handle
    server.run_task(handle["taskId"])
    return server.task_store.get(handle["taskId"]).task.result


def _task(server: MCPServer, name: str, arguments: Any) -> Any:
    return _as_task(server, name, arguments, False)


def _task_async(server: MCPServer, name: str, arguments: Any) -> Any:
    return _as_task(server, name, arguments, True)


Route = Callable[[MCPServer, str, Any], Any]
_ALL: list[Route] = [
    _sync,
    _async,
    _streamed,
    _in_process,
    _in_process_async,
    _task,
    _task_async,
]
_ROUTES = pytest.mark.parametrize("route", _ALL, ids=lambda route: route.__name__.strip("_"))
_SHAPES = pytest.mark.parametrize(
    ("name", "shaped"),
    [("page", _paged), ("list", lambda row: {"items": [row]}), ("one", lambda row: row)],
    ids=["page", "list", "one"],
)


# ---------- what each kind of call is sent ----------


@_ROUTES
@_SHAPES
@pytest.mark.parametrize(
    ("asked", "row"),
    [({"raw_values": True}, RAW), ({"raw_values": False}, FORMATTED), ({}, FORMATTED)],
    ids=["raw", "false", "absent"],
)
def test_a_call_is_sent_what_it_asked_for(
    route: Route, name: str, shaped: Any, asked: dict[str, Any], row: dict[str, Any]
) -> None:
    world = _World()

    result = route(world.server, name, {"pk": 3, **asked})

    sent = shaped(row)
    assert json.dumps(result.get("structuredContent")) == json.dumps(sent), result
    (block,) = result["content"]
    assert block == {"type": "text", "text": json.dumps(sent, indent=2, sort_keys=True)}
    assert world.ran == [3]


@_SHAPES
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_one_listed_output_schema_is_true_for_both_calls(
    name: str, shaped: Any, is_async: bool
) -> None:
    world = _World()
    tool = world.listed()[name]

    raw = _wire(world.server, name, {"raw_values": True}, is_async)
    read = _wire(world.server, name, {}, is_async)

    assert raw.get("structuredContent") == shaped(RAW), raw
    assert read["structuredContent"] == shaped(FORMATTED)
    assert_tool_result_conforms(tool, raw)
    assert_tool_result_conforms(tool, read)
    wrong = json.loads(json.dumps(raw).replace(": 4200", ": 42.5"))
    with pytest.raises(AssertionError, match="tax"):
        assert_tool_result_conforms(tool, wrong)


# ---------- what a tool lists ----------


def test_the_argument_is_listed_with_the_fields_it_changes() -> None:
    for tool in _World().listed().values():
        schema = tool["inputSchema"]
        assert list(schema["properties"])[-1] == "raw_values"
        assert schema["properties"]["raw_values"]["type"] == "boolean"
        said = schema["properties"]["raw_values"]["description"]
        assert "Fields it changes: total (Euros); tax; due; lines.net (Euros)." in said
        assert "raw_values" not in schema.get("required", [])


@_ROUTES
def test_a_tool_offering_none_lists_and_answers_as_before(route: Route) -> None:
    world = _World(output=_Plain)

    result = route(world.server, "one", {"raw_values": True})

    assert result["isError"] is True
    assert "Unknown argument" in result["content"][0]["text"], result
    assert world.ran == []
    tool = world.listed()["one"]
    assert list(tool["inputSchema"]["properties"]) == ["pk"]
    assert tool["outputSchema"] == {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "card": {"type": "string"}},
        "required": ["id", "card"],
    }


# ---------- a value that is no boolean ----------


def _without_echo(answer: Any) -> str:
    """The answer less the arguments it repeats, so two calls' answers can be compared."""
    if not answer.get("isError"):
        return json.dumps(answer)
    return json.dumps({**json.loads(answer["content"][0]["text"])["error"], "value": None})


_MALFORMED = pytest.mark.parametrize("sent", ["yes", 1, 0, "", [], {}], ids=repr)


@_ROUTES
@_SHAPES
def test_a_malformed_value_is_refused_before_the_service_runs(
    route: Route, name: str, shaped: Any
) -> None:
    check = _Told()
    world = _World(check)

    result = route(world.server, name, {"pk": 3, "raw_values": "yes"})

    error = json.loads(result["content"][0]["text"])["error"]
    assert error["type"] == "validation_error"
    assert list(error["detail"]) == ["raw_values"], error
    assert world.ran == []
    # Every check was asked, of the arguments the spec declares.
    assert check.asked
    assert all(asked == {"pk": 3} for asked in check.asked)


@_MALFORMED
def test_nothing_but_a_boolean_or_null_is_taken(sent: Any) -> None:
    world = _World()

    assert _sync(world.server, "one", {"raw_values": sent})["isError"] is True
    assert world.ran == []
    read = _sync(world.server, "one", {"raw_values": None})
    assert read["structuredContent"] == FORMATTED


class _Suspended(Exception):
    """A project's own exception, which ``exception_map=`` answers."""


_REFUSALS = pytest.mark.parametrize(
    "answer",
    [False, NotPermitted(), ServiceNotFound("No such tenant."), _Suspended("Suspended.")],
    ids=["false", "not_permitted", "service_error", "mapped"],
)


@_ROUTES
@_REFUSALS
def test_a_refused_caller_gets_the_answer_of_a_call_without_the_argument(
    route: Route, answer: bool | Exception
) -> None:
    mapped = {_Suspended: lambda exc: build_error_tool_result(str(exc), error_type="suspended")}
    world = _World(_Told(answer), exception_map=mapped)

    without = route(world.server, "one", {})

    for value in ("yes", True):
        result = route(world.server, "one", {"raw_values": value})
        assert _without_echo(result) == _without_echo(without), result
    assert world.ran == []


@_ROUTES
def test_another_wrong_argument_is_answered_first(route: Route) -> None:
    world = _World()

    result = route(world.server, "one", {"pk": "x", "raw_values": "yes"})

    assert list(json.loads(result["content"][0]["text"])["error"]["detail"]) == ["pk"], result
    assert world.ran == []


# ---------- beside arguments that name the scope ----------


class _OfTenant(PermissionCheck):
    """Reads what ``build`` made of the caller's context argument."""

    def has_permission(self, principal: Any, spec: Any, *, view: Any) -> bool:
        return view.kwargs["tenant"] == 1


class _NoOne(PermissionCheck):
    """Refuses everyone, reading nothing of the call."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


class _Scoped(_World):
    """The same tools, their checks reading the tenant the caller names."""

    def __init__(self, *checks: PermissionCheck) -> None:
        self.built: list[dict[str, Any]] = []
        self.provided: list[dict[str, Any]] = []
        self.finds = True
        super().__init__(*(checks or (_OfTenant(),)))

    def build(self, *, arguments: Any) -> dict[str, Any]:
        self.built.append(dict(arguments))
        if not self.finds:
            raise Http404()
        return {"view": SimpleNamespace(kwargs=dict(arguments))}

    @property
    def context_arguments(self) -> ContextArguments:
        return ContextArguments(
            parameters=Parameters.of(Parameter("tenant", "integer", required=True)),
            build=self.build,
        )

    def provide(self, **handed: Any) -> dict[str, Any]:
        self.provided.append(handed)
        return {}

    def listing(self) -> SelectorSpec:
        return (
            super().listing().derive(context_arguments=self.context_arguments, kwargs=self.provide)
        )

    def service(self) -> ServiceSpec:
        return (
            super().service().derive(context_arguments=self.context_arguments, kwargs=self.provide)
        )


@_ROUTES
@_SHAPES
def test_neither_build_nor_a_provider_is_handed_the_argument(
    route: Route, name: str, shaped: Any
) -> None:
    world = _Scoped()

    result = route(world.server, name, {"pk": 3, "tenant": 1, "raw_values": True})

    assert result.get("structuredContent") == shaped(RAW), result
    assert world.built
    assert all(handed == {"tenant": 1} for handed in world.built)
    (handed,) = world.provided
    assert handed["pk"] == 3
    assert "raw_values" not in handed


@_ROUTES
def test_a_malformed_value_where_a_check_reads_the_built_context(route: Route) -> None:
    world = _Scoped()

    permitted = route(world.server, "one", {"tenant": 1, "raw_values": "yes"})
    refused = route(world.server, "one", {"tenant": 2, "raw_values": "yes"})

    assert "raw_values" in permitted["content"][0]["text"], permitted
    assert refused["code"] == -32006, refused
    assert world.ran == []
    assert all("raw_values" not in handed for handed in world.built)


@_ROUTES
def test_a_malformed_value_beside_a_missing_context_argument(route: Route) -> None:
    world = _Scoped()

    result = route(world.server, "one", {"raw_values": "yes"})

    assert "Missing required argument(s): `tenant`" in result["content"][0]["text"], result
    assert world.built == []
    assert world.ran == []


@_ROUTES
def test_a_malformed_value_where_build_finds_no_row_is_the_tools_not_found(route: Route) -> None:
    world = _Scoped()
    world.finds = False

    result = route(world.server, "one", {"tenant": 1, "raw_values": "yes"})

    error = json.loads(result["content"][0]["text"])["error"]
    assert error["type"] == "not_found", result
    assert world.ran == []
    assert len(world.built) == 1


@_ROUTES
def test_a_refused_caller_is_refused_whatever_else_is_wrong(route: Route) -> None:
    world = _Scoped(_OfTenant(), _NoOne())

    result = route(world.server, "one", {"raw_values": "yes"})

    assert result["code"] == -32006, result


# ---------- what registration refuses ----------


class _ToThisServer(Validator):
    """Declares ``raw_values`` to a call of this server, and nothing to anybody else."""

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        return Parameters.of(*([Parameter("raw_values", "any")] if call_context else []))

    def validate(self, arguments: Any, context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


def _echo(**named: Any) -> Any:
    return _Plain(id=named.get("raw_values", 0))


def _from_view(*, view: Any) -> dict[str, Any]:
    return {"raw_values": view}


_NAMED = Parameters.of(Parameter("raw_values", "integer"))
_TAKES_IT: dict[str, Any] = {
    "a service's read": ServiceSpec(service=_echo, reads=_NAMED),
    "a selector's read": SelectorSpec(kind=SelectorKind.RETRIEVE, selector=_echo, reads=_NAMED),
    "a context argument": ServiceSpec(
        service=_echo,
        kwargs=_from_view,
        context_arguments=ContextArguments(
            parameters=_NAMED, build=lambda *, arguments: {"view": arguments["raw_values"]}
        ),
    ),
    "a validator's field": ServiceSpec(service=_echo, validator=_ToThisServer()),
}


@pytest.mark.parametrize("spec", _TAKES_IT.values(), ids=_TAKES_IT.keys())
def test_a_spec_taking_the_name_is_refused_where_the_tool_offers_it(spec: Any) -> None:
    server = make_server()
    offering = spec.derive(presenter=DataclassPresenter(_Invoice), permissions=[Unrestricted()])
    registry = SpecRegistry()
    registry.register("taken", offering)

    with pytest.raises(ImproperlyConfigured, match="'taken'.*'raw_values'.*Rename"):
        server.register_tool(offering, name="taken", description="d")
    with pytest.raises(ImproperlyConfigured, match="'taken'.*'raw_values'.*Rename"):
        server.register_tools(registry)
    assert len(server.tools) == 0


@pytest.mark.parametrize("spec", _TAKES_IT.values(), ids=_TAKES_IT.keys())
def test_a_binding_built_by_hand_taking_the_name_is_refused_too(spec: Any) -> None:
    server = make_server()
    offering = spec.derive(presenter=DataclassPresenter(_Invoice), permissions=[Unrestricted()])

    with pytest.raises(ImproperlyConfigured, match="'taken'.*'raw_values'.*raw_on_request"):
        server.tools.register(KernelToolBinding(name="taken", description="d", spec=offering))
    assert len(server.tools) == 0


@pytest.mark.parametrize("spec", _TAKES_IT.values(), ids=_TAKES_IT.keys())
def test_a_spec_taking_the_name_is_served_where_the_tool_does_not_offer_it(spec: Any) -> None:
    check = _Told()
    server = make_server()
    server.register_tool(
        spec.derive(presenter=DataclassPresenter(_Plain), permissions=[check]),
        name="own",
        description="d",
    )

    result = _sync(server, "own", {"raw_values": 5})

    assert not result.get("isError"), result
    assert result["structuredContent"]["id"] == 5
    if spec.context_arguments is None:
        assert check.asked == [{"raw_values": 5}]


@pytest.mark.parametrize("name", ["raw_values", "page"])
@pytest.mark.parametrize(
    "bound",
    [lambda name: {"values": {name: True}}, lambda name: {"withheld": {name}}],
    ids=["bound", "withheld"],
)
def test_the_server_answers_for_neither_it_nor_a_page(name: str, bound: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match=f"'more'.*{name}"):
        _World()._register(
            "more",
            "",
            _World().listing(),
            paginate=True,
            server_arguments=ServerArguments(**bound(name)),
        )


# ---------- what reads the values a call sends ----------


@_ROUTES
def test_a_cut_reads_the_values_the_call_sends(route: Route) -> None:
    totals: list[Any] = []

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        totals.append(payload["total"])
        return payload

    world = _World(result_cut=cut)

    route(world.server, "one", {})
    route(world.server, "one", {"raw_values": True})

    assert totals == ["EUR 1240.50", "1240.50"]


class _Heard(InMemorySubscriptionBroker):
    """Keeps every address announced on it."""

    def __init__(self) -> None:
        super().__init__()
        self.heard: list[str] = []

    async def publish(self, topic: str, payload: Any) -> int:
        self.heard.append(payload["params"]["uri"])
        return await super().publish(topic, payload)


@pytest.mark.parametrize("route", [_sync, _async, _streamed], ids=lambda r: r.__name__.strip("_"))
@pytest.mark.parametrize("reveals", [False, True])
def test_an_address_built_on_a_handle_is_the_same_in_both_modes(
    route: Route, reveals: bool
) -> None:
    broker = _Heard()
    server = make_server(subscription_broker=broker)
    server.register_tool(
        _World().service(),
        name="one",
        description="d",
        invalidates=("invoices://{id}", "taxes://{tax}"),
        invalidates_may_reveal_cut_fields=reveals,
    )

    heard = []
    for asked in ({}, {"raw_values": True}):
        broker.heard.clear()
        assert "structuredContent" in route(server, "one", asked)
        heard.append(list(broker.heard))

    assert heard == [
        ["invoices://7", "taxes://4200 ct"],
        ["invoices://7", "taxes://4200"],
    ]


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_an_answered_task_is_resumed_with_what_its_call_asked_for(is_async: bool) -> None:
    store = InMemoryTaskStore()
    server = make_server(task_store=store, task_executor=RecordingExecutor(store))

    def asks(*, sure: bool = False) -> _Invoice:
        if not sure:
            raise AdditionalInputRequired("Sure?", schema={"sure": {"type": "boolean"}})
        return _Invoice()

    server.register_tool(
        ServiceSpec(
            service=asks,
            reads=Parameters.of(Parameter("sure", "boolean")),
            presenter=DataclassPresenter(_Invoice),
            permissions=[Unrestricted()],
            atomic=False,
        ),
        name="one",
        description="d",
        task_policy=TaskPolicy.REQUIRED,
    )
    task_id = _wire(server, "one", {"raw_values": True}, is_async)["taskId"]
    server.run_task(task_id)
    asked = rpc(server, is_async, "tasks/get", {"taskId": task_id})["result"]
    ((key, _request),) = asked["inputRequests"].items()

    answer = {"action": "accept", "content": {"sure": True}}
    params = {"taskId": task_id, "inputResponses": {key: answer}}
    assert "error" not in rpc(server, is_async, "tasks/update", params)
    server.run_task(task_id)

    assert store.get(task_id).arguments == {"raw_values": True, "sure": True}
    assert store.get(task_id).task.result["structuredContent"] == RAW
