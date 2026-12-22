from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

import django_filters
import pytest
from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_service_specs import (
    DataclassPresenter,
    FieldMarking,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    Unrestricted,
    ValueFormatter,
    call_transport,
)

from django_spec_mcp import MCP_TRANSPORT, MCPServer
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.handle_tools_call_async import handle_tools_call_async
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from tests.testapp.kernel_shapes import InvoiceOutput
from tests.testapp.models import Invoice
from tests.utils import make_server


class _WithholdingFilterSet(django_filters.FilterSet):
    class Meta:
        model = Invoice
        fields = ["sent", "number"]

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
        """Every filter, less ``number`` when the call comes over MCP."""
        names = list(cls.base_filters)
        if call_transport(call_context) == MCP_TRANSPORT:
            names.remove("number")
        return names


def _server(server_arguments: ServerArguments | None = None) -> MCPServer:
    server = make_server(session_store=None)
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda: Invoice.objects.all(),
            filter_set=_WithholdingFilterSet,
            presenter=DataclassPresenter(InvoiceOutput),
            permissions=[Unrestricted()],
        ),
        name="invoices.list",
        paginate=True,
        server_arguments=server_arguments,
    )
    return server


async def _call(
    route: str, arguments: dict[str, Any], server_arguments: ServerArguments | None = None
) -> Any:
    server = _server(server_arguments)
    context = MCPCallContext(
        http_request=HttpRequest(),
        token=TokenInfo(user=None),
        tools=server.tools,
        resources=server.resources,
        prompts=server.prompts,
        protocol_version="2025-11-25",
        conventions=server.conventions,
    )
    handler: Any = handle_tools_call_async if route == "async" else sync_to_async(handle_tools_call)
    return await handler({"name": "invoices.list", "arguments": arguments}, context)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["sync", "async"])
async def test_a_withheld_filter_is_refused_as_unknown(route: str) -> None:
    refused = await _call(route, {"number": "A-1"})
    assert refused.get("isError") is True, refused
    assert "Unknown argument" in str(refused)
    assert "number" in str(refused)

    admitted = await _call(route, {"sent": True})
    assert not admitted.get("isError"), admitted


def test_a_withheld_filter_is_missing_from_the_listed_schema() -> None:
    listed: Any = _server().list_tools(user=None)
    properties = listed["tools"][0]["inputSchema"]["properties"]
    assert "sent" in properties
    assert "number" not in properties


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["sync", "async"])
async def test_a_bound_filter_withheld_from_a_caller_fails_closed(route: str) -> None:
    await sync_to_async(Invoice.objects.create)(number="A-1")
    bound = ServerArguments(values={"number": "A-1"})

    answered: list[Any] = []
    with pytest.raises(ImproperlyConfigured, match="Unknown argument"):
        answered.append(await _call(route, {}, bound))
    assert answered == []


class _OfferedToARequest(django_filters.FilterSet):
    page = django_filters.NumberFilter(field_name="pk")
    raw_values = django_filters.NumberFilter(field_name="pk")

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
        return [] if call_context["request"] is None else list(cls.base_filters)


class _Misnamed(django_filters.FilterSet):
    ref = django_filters.CharFilter(field_name="number")

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> list[str]:
        return ["nowhere"]


@dataclass
class _Row:
    number: Annotated[
        str, FieldMarking.formatted(ValueFormatter(str, produces="string", raw_on_request=True))
    ]


def _binding(filter_set: Any, output: Any, *, paginate: bool) -> KernelToolBinding:
    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: Invoice.objects.all(),
        filter_set=filter_set,
        presenter=DataclassPresenter(output),
        permissions=[Unrestricted()],
    )
    return KernelToolBinding(name="rows", description="d", spec=spec, paginate=paginate)


@pytest.mark.parametrize(
    ("name", "output", "paginate"), [("page", InvoiceOutput, True), ("raw_values", _Row, False)]
)
@pytest.mark.parametrize("by_hand", [True, False], ids=["by-hand", "register_tool"])
def test_a_filter_offered_only_to_a_request_may_not_take_the_tool_s_own_name(
    name: str, output: Any, paginate: bool, by_hand: bool
) -> None:
    server = make_server()
    binding = _binding(_OfferedToARequest, output, paginate=paginate)

    with pytest.raises(ImproperlyConfigured, match=rf"'rows'.*\['{name}'\]"):
        if by_hand:
            server.tools.register(binding)
        else:
            server.register_tool(binding.spec, name="rows", description="d", paginate=paginate)
    assert "rows" not in server.tools


def test_a_spec_s_own_fault_is_not_blamed_on_the_tool_s_options() -> None:
    server = make_server()

    with pytest.raises(ImproperlyConfigured, match="'rows'.*nowhere") as raised:
        server.tools.register(_binding(_Misnamed, _Row, paginate=False))
    assert "raw_on_request" not in str(raised.value)
    assert "server_arguments" not in str(raised.value)
