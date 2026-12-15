from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

import django_filters
import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    DataclassPresenter,
    DataclassValidator,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
    ValidationContext,
    Validator,
    filter_set_parameters,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.handle_tools_call_async import handle_tools_call_async
from django_spec_mcp.handlers.utils import apply_tool_server_arguments
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.types.elicitation_key import ELICITATION_KEY
from tests.testapp.kernel_shapes import InvoiceOutput
from tests.testapp.models import Invoice
from tests.utils import call_context, make_server


@dataclass
class _Card:
    project: int
    draw: int


@dataclass
class _Note:
    project: int
    note: str


def _card(*, project: int, draw: int = 0) -> _Card:
    return _Card(project=project, draw=draw)


def _selector() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=_card,
        reads=Parameters(
            [
                Parameter("project", "integer", required=True),
                Parameter("draw", "integer", required=False),
            ]
        ),
        presenter=DataclassPresenter(_Card),
        permissions=[Unrestricted()],
    )


def _service() -> ServiceSpec:
    return ServiceSpec(
        service=lambda *, project, note: _Note(project=project, note=note),
        validator=DataclassValidator(_Note),
        presenter=DataclassPresenter(_Note),
        permissions=[Unrestricted()],
    )


def _schema(server: MCPServer, name: str) -> dict[str, Any]:
    listed: Any = server.list_tools(user=None)
    return next(tool for tool in listed["tools"] if tool["name"] == name)["inputSchema"]


_SCOPED = ServerArguments(values={"project": 7}, withheld=frozenset({"draw"}))


def test_the_bound_and_withheld_names_leave_the_listing() -> None:
    server = make_server()
    server.register_tool(_selector(), name="card", description="d", server_arguments=_SCOPED)
    schema = _schema(server, "card")
    assert "project" not in schema.get("properties", {})
    assert "draw" not in schema.get("properties", {})
    assert "project" not in schema.get("required", [])


def test_a_binding_fills_a_required_read() -> None:
    server = make_server()
    server.register_tool(_selector(), name="card", description="d", server_arguments=_SCOPED)
    result = server.call_tool("card", {}, user=None)
    assert result.structured_content == {"project": 7, "draw": 0}


def test_a_tool_binding_nothing_never_reaches_the_kernels_rule() -> None:
    # The arguments come back as the same object, unread by the kernel's rule.
    server = make_server()
    server.register_tool(_selector(), name="card", description="d")
    binding = server.tools.get("card")
    assert binding is not None
    arguments: dict[str, Any] = {"project": 1}
    assert apply_tool_server_arguments(binding, arguments, dispatch_context={}) is arguments


def test_the_bound_value_wins_and_the_withheld_one_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = make_server()
    server.register_tool(_selector(), name="card", description="d", server_arguments=_SCOPED)
    with caplog.at_level(logging.WARNING, logger="django_spec_mcp"):
        result = server.call_tool("card", {"project": 99, "draw": 3}, user=None)
    # Both are dropped rather than refused: the bound project wins over the
    assert result.is_error is False
    assert result.structured_content == {"project": 7, "draw": 0}
    (message,) = _dropped(caplog)
    assert "draw" in message
    assert "project" in message


def _optional_reads(selector: Any, *names: str) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=selector,
        reads=Parameters([Parameter(name, "integer") for name in names]),
        presenter=DataclassPresenter(_Card),
        permissions=[Unrestricted()],
    )


def test_an_optional_read_the_server_binds_registers_and_is_filled() -> None:
    # An optional read over a keyword with no default is refused at
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    server.register_tool(
        _optional_reads(_card, "project", "draw"),
        name="card",
        description="d",
        server_arguments=bind,
    )
    result = server.call_tool("card", {}, user=None)
    assert result.structured_content == {"project": 7, "draw": 0}


def test_a_bound_read_declaring_a_default_registers_and_takes_the_bound_value() -> None:
    # A read declaring a default is not demanded either, so the derived copy
    server = make_server()
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_card,
            reads=Parameters([Parameter("project", "integer", default=3)]),
            presenter=DataclassPresenter(_Card),
            permissions=[Unrestricted()],
        ),
        name="card",
        description="d",
        server_arguments=ServerArguments(values={"project": 7}),
    )
    result = server.call_tool("card", {}, user=None)
    assert result.structured_content == {"project": 7, "draw": 0}


def _card_for(*, project: int, owner: int) -> _Card:
    return _Card(project=project, draw=owner)


def test_an_optional_read_the_server_does_not_bind_is_still_refused() -> None:
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    with pytest.raises(
        ImproperlyConfigured, match=r"MCP tool 'card': .*\['owner'\], declared as optional"
    ):
        server.register_tool(
            _optional_reads(_card_for, "project", "owner"),
            name="card",
            description="d",
            server_arguments=bind,
        )
    assert "card" not in server.tools


@pytest.mark.parametrize("seat", ["instance_selector_spec", "collection_selector_spec"])
def test_an_optional_lookup_read_the_server_binds_registers_and_is_filled(seat: str) -> None:
    # The binding reaches the target selector's reads too, which are the
    lookup = SelectorSpec(
        kind=SelectorKind.RETRIEVE if seat == "instance_selector_spec" else SelectorKind.LIST,
        selector=lambda *, project: _Card(project=project, draw=0),
        reads=Parameters([Parameter("project", "integer")]),
    )
    target = "instance" if seat == "instance_selector_spec" else "collection"
    spec = ServiceSpec(
        service=lambda **pool: pool[target],
        permissions=[Unrestricted()],
        atomic=False,
        **{seat: lookup},
    )
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    server.register_tool(spec, name="act", description="d", server_arguments=bind)
    result = server.call_tool("act", {}, user=None)
    assert result.is_error is False, result.to_dict()


@pytest.mark.django_db
def test_a_service_tools_schema_subtracts_the_bound_field() -> None:
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    server.register_tool(_service(), name="note", description="d", server_arguments=bind)
    schema = _schema(server, "note")
    assert set(schema["properties"]) == {"note"}
    result = server.call_tool("note", {"note": "hi"}, user=None)
    assert result.structured_content == {"project": 7, "note": "hi"}


def test_withholding_a_name_no_call_can_do_without_is_refused() -> None:
    server = make_server()
    bind = ServerArguments(withheld=frozenset({"project"}))
    with pytest.raises(ImproperlyConfigured, match="'card'"):
        server.register_tool(_selector(), name="card", description="d", server_arguments=bind)
    assert "card" not in server.tools


class _ProjectOnlyToACall(Validator):
    """Declares ``project`` to a call, and nothing to no call."""

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        if call_context is None:
            return Parameters([])
        return Parameters.of(Parameter("project", "integer"))

    def validate(self, arguments: Mapping[str, Any], context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


def test_a_name_a_validator_declares_only_to_a_call_is_refused_at_registration() -> None:
    """Registration reads the declaration made to no call."""
    spec = ServiceSpec(
        service=lambda **_: {}, validator=_ProjectOnlyToACall(), permissions=[Unrestricted()]
    )
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    with pytest.raises(ImproperlyConfigured, match=r"MCP tool 'only'.*project"):
        server.register_tool(spec, name="only", description="d", server_arguments=bind)
    assert "only" not in server.tools


def test_a_binding_built_by_hand_is_checked_when_it_is_registered() -> None:
    server = make_server()
    binding = KernelToolBinding(
        name="card",
        description="d",
        spec=_selector(),
        server_arguments=ServerArguments(values={"tenant": 1}),
    )
    with pytest.raises(ImproperlyConfigured, match=r"MCP tool 'card'.*tenant"):
        server.tools.register(binding)
    assert "card" not in server.tools


def test_a_registered_seed_is_refused_with_the_servers_own_seeds() -> None:
    """The check reads the seeds this server dispatches with, not the defaults."""
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda *, tenant: _Card(project=1, draw=0),
        reads=Parameters([Parameter("tenant", "string", required=True, reflected=True)]),
        presenter=DataclassPresenter(_Card),
        permissions=[Unrestricted()],
    )
    bind = ServerArguments(values={"tenant": "acme"})
    make_server().register_tool(spec, name="plain", description="d", server_arguments=bind)
    seeded = make_server(pool_seeds=DEFAULT_POOL_SEEDS.extend(tenant=lambda: "acme"))
    with pytest.raises(ImproperlyConfigured, match="'plain'"):
        seeded.register_tool(spec, name="plain", description="d", server_arguments=bind)


def test_no_binding_leaves_the_tool_as_it_was() -> None:
    server = make_server()
    server.register_tool(_selector(), name="card", description="d")
    assert set(_schema(server, "card")["properties"]) == {"project", "draw"}
    result = server.call_tool("card", {"project": 3}, user=None)
    assert result.structured_content == {"project": 3, "draw": 0}


def _dropped(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in caplog.records if "dropped the caller's value" in r.getMessage()
    ]


def test_a_caller_restating_a_bound_value_with_another_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Held by the ``repr(...) != repr(...)`` conjunct of ``apply_tool_server_arguments``."""
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    server.register_tool(_selector(), name="rows", description="d", server_arguments=bind)

    with caplog.at_level(logging.WARNING, logger="django_spec_mcp"):
        server.call_tool("rows", {"project": 9}, user=None)
        server.call_tool("rows", {"project": 7}, user=None)

    (message,) = _dropped(caplog)
    assert "MCP tool 'rows'" in message
    assert "project" in message
    assert "9" not in message


@pytest.mark.django_db
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_an_answer_cannot_replace_a_bound_value(is_async: bool) -> None:
    """A retry's ``inputResponses`` merge over the arguments with no limit on their keys."""
    server = make_server()
    bind = ServerArguments(values={"project": 7})
    server.register_tool(_service(), name="note", description="d", server_arguments=bind)
    params = {
        "name": "note",
        "arguments": {"note": "hi"},
        "inputResponses": {ELICITATION_KEY: {"action": "accept", "content": {"project": 8}}},
    }
    context = call_context(server, client_capabilities={"elicitation": {}})

    if is_async:
        result = async_to_sync(handle_tools_call_async)(params, context)
    else:
        result = handle_tools_call(params, context)

    assert not result.get("isError"), result
    assert result["structuredContent"] == {"project": 7, "note": "hi"}


class _NumberFilterSet(django_filters.FilterSet):
    number = django_filters.CharFilter()

    class Meta:
        model = Invoice
        fields = ["number"]


def _invoice_list(**spec: Any) -> SelectorSpec:
    return SelectorSpec(
        **{
            "kind": SelectorKind.LIST,
            "selector": lambda: Invoice.objects.order_by("pk"),
            "filter_set": _NumberFilterSet,
            "presenter": DataclassPresenter(InvoiceOutput),
            "permissions": [Unrestricted()],
            **spec,
        }
    )


def _numbers(result: Any) -> list[str]:
    assert not result.get("isError"), result
    return [row["number"] for row in result["structuredContent"]["items"]]


def _call_tool(server: MCPServer, name: str, arguments: dict[str, Any], *, is_async: bool) -> Any:
    params = {"name": name, "arguments": arguments}
    if is_async:
        return async_to_sync(handle_tools_call_async)(params, call_context(server))
    return handle_tools_call(params, call_context(server))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_list_tool_binds_one_of_its_filters_and_returns_only_its_rows(is_async: bool) -> None:
    for number in ("a", "b", "a"):
        Invoice.objects.create(number=number)
    server = make_server()
    server.register_tool(
        _invoice_list(),
        name="rows",
        description="d",
        paginate=True,
        server_arguments=ServerArguments(values={"number": "a"}),
    )

    assert "number" not in _schema(server, "rows").get("properties", {})
    assert _numbers(_call_tool(server, "rows", {}, is_async=is_async)) == ["a", "a"]
    assert _numbers(_call_tool(server, "rows", {"number": "b"}, is_async=is_async)) == ["a", "a"]


def _bind(**values: Any) -> ServerArguments:
    return ServerArguments(values=values)


def _owned_rows(*, owner: int) -> Any:
    return Invoice.objects.filter(amount_cents=owner).order_by("pk")


@pytest.mark.django_db(transaction=True)
def test_a_read_the_author_declared_beside_a_bound_filter_is_still_demanded() -> None:
    spec = _invoice_list(
        selector=_owned_rows, reads=Parameters([Parameter("owner", "integer", required=False)])
    )

    with pytest.raises(ImproperlyConfigured, match="owner"):
        make_server().register_tool(
            spec, name="rows", description="d", paginate=True, server_arguments=_bind(number="a")
        )

    server = make_server()
    server.register_tool(
        spec,
        name="rows",
        description="d",
        paginate=True,
        server_arguments=_bind(number="a", owner=5),
    )
    Invoice.objects.create(number="a", amount_cents=5)
    Invoice.objects.create(number="a", amount_cents=6)
    assert _numbers(_call_tool(server, "rows", {}, is_async=False)) == ["a"]


@pytest.mark.django_db(transaction=True)
def test_a_filter_the_author_relabelled_is_bound_like_any_other() -> None:
    class _StatusFilterSet(django_filters.FilterSet):
        number = django_filters.ChoiceFilter(choices=[("a", "A"), ("b", "B")])

        class Meta:
            model = Invoice
            fields = ["number"]

    (built,) = filter_set_parameters(_StatusFilterSet)
    relabelled = replace(built, choice_labels={"a": "Open", "b": "Closed"})
    for number in ("a", "b"):
        Invoice.objects.create(number=number)
    server = make_server()
    server.register_tool(
        _invoice_list(filter_set=_StatusFilterSet, reads=Parameters([relabelled])),
        name="rows",
        description="d",
        paginate=True,
        server_arguments=_bind(number="a"),
    )

    assert "number" not in _schema(server, "rows").get("properties", {})
    assert _numbers(_call_tool(server, "rows", {}, is_async=False)) == ["a"]


class _AmountFilterSet(django_filters.FilterSet):
    amount = django_filters.RangeFilter(field_name="amount_cents")

    class Meta:
        model = Invoice
        fields = ["amount"]


def _amounts(result: Any) -> list[int]:
    assert not result.get("isError"), result
    return [row["amount_cents"] for row in result["structuredContent"]["items"]]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_a_range_filters_bounds_are_bound_like_any_other(is_async: bool) -> None:
    for cents in (3, 5, 9):
        Invoice.objects.create(number="n", amount_cents=cents)
    server = make_server()
    server.register_tool(
        _invoice_list(filter_set=_AmountFilterSet),
        name="rows",
        description="d",
        paginate=True,
        server_arguments=_bind(amount_min=5),
    )

    assert "amount_min" not in _schema(server, "rows").get("properties", {})
    assert "amount_max" in _schema(server, "rows").get("properties", {})
    assert _amounts(_call_tool(server, "rows", {}, is_async=is_async)) == [5, 9]
    assert _amounts(_call_tool(server, "rows", {"amount_min": 0}, is_async=is_async)) == [5, 9]
    assert _amounts(_call_tool(server, "rows", {"amount_max": 5}, is_async=is_async)) == [5]


@pytest.mark.django_db(transaction=True)
def test_a_resource_template_variable_named_like_a_filter_is_filled_from_the_uri() -> None:
    for number in ("a", "b"):
        Invoice.objects.create(number=number)
    server = make_server()
    server.register_resource(
        _invoice_list(kind=SelectorKind.RETRIEVE), name="invoice", uri_template="inv://{number}"
    )

    answer = async_to_sync(server.aread_resource)("inv://b", user=None)

    assert json.loads(answer["contents"][0]["text"])["number"] == "b"
