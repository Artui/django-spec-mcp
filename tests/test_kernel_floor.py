from __future__ import annotations

import json
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    DataclassPresenter,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from tests.testapp.auth_backend import HeaderAuthBackend
from tests.testapp.kernel_shapes import AgentInvoiceOutput
from tests.testapp.services import invoice_by_pk, list_invoices, record_invoice

OPEN = [Unrestricted()]


def _seat(kind: SelectorKind, selector: Any) -> SelectorSpec:
    return SelectorSpec(kind=kind, selector=selector, permissions=OPEN)


@pytest.mark.parametrize(
    ("seat", "kind", "selector"),
    [
        ("instance_selector_spec", SelectorKind.RETRIEVE, invoice_by_pk),
        ("collection_selector_spec", SelectorKind.LIST, list_invoices),
        ("output_selector_spec", SelectorKind.RETRIEVE, invoice_by_pk),
    ],
)
def test_a_nested_selector_seat_declaring_permissions_is_refused_when_built(
    seat: str, kind: SelectorKind, selector: Any
) -> None:
    # 0.22.0: ``Unrestricted()`` is refused as any check is, and the message
    with pytest.raises(ImproperlyConfigured, match=seat):
        ServiceSpec(service=record_invoice, permissions=OPEN, **{seat: _seat(kind, selector)})


def test_a_precondition_naming_a_seed_nothing_fills_is_refused_at_registration() -> None:
    # 0.23.0: ``check_seeds`` reads a precondition's signature, so ``frozen``,
    def _check(*, frozen: bool) -> None:
        return None

    spec = ServiceSpec(service=record_invoice, permissions=OPEN, preconditions=[_check])
    server = MCPServer(name="t", auth_backend=HeaderAuthBackend())

    with pytest.raises(ImproperlyConfigured, match=r"preconditions\[0\].*frozen"):
        server.register_tool(spec, name="things.do")


class _PresentsATuple(DataclassPresenter):
    def present(self, value: Any) -> Any:
        return tuple(map(super().present, value))


@pytest.mark.django_db
def test_a_hidden_field_in_a_tuple_of_rows_is_withheld() -> None:
    # 0.45.0: a tuple of rows is projected as a list is.
    server = MCPServer(name="t", auth_backend=HeaderAuthBackend())
    server.register_tool(
        ServiceSpec(
            service=lambda: [AgentInvoiceOutput(id=1, number="A-1", amount_cents=5, sent=True)],
            presenter=_PresentsATuple(AgentInvoiceOutput),
            permissions=OPEN,
        ),
        name="invoices.issue",
        description="Issue the invoices due.",
        include_output_schema=False,
    )

    result = server.call_tool("invoices.issue", user=None)

    (row,) = json.loads(result.content[0].text)["items"]
    assert row == {"id": 1, "number": "A-1", "amount_cents": 5, "status": "PENDING_REVIEW"}
