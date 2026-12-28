from __future__ import annotations

import csv
import io
from collections.abc import Mapping
from typing import Any

from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    DataclassPresenter,
    DataclassValidator,
    FilePresenter,
    FileResult,
    FormValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import (
    AgentConventions,
    InMemorySessionStore,
    MCPServer,
    PromptArgument,
    PromptMessage,
    UIPermission,
    UIResourceMeta,
)
from django_spec_mcp.output import build_error_tool_result
from django_spec_mcp.protocol import ToolResult
from invoices.auth import AMOUNTS_SCOPE, DemoTokenBackend
from invoices.filters import InvoiceFilterSet
from invoices.forms import InvoiceForm
from invoices.models import Invoice
from invoices.presenters import FIELDS, SelectableInvoicePresenter
from invoices.selectors import (
    find_invoice,
    get_invoice,
    invoice_by_number,
    invoice_receipt,
    invoices_by_sent,
    list_invoices,
    outstanding_total,
    unsent_invoices_numbered,
)
from invoices.services import (
    InvoiceAlreadySent,
    apply_credit,
    create_invoice,
    mark_invoice_sent,
    reprice_invoices,
    set_invoice_amount,
    void_invoice,
    write_off_invoice,
)
from invoices.shapes import InvoiceOutput, OutstandingTotal, RepriceRow
from invoices.validators import WriteOffValidator

# Permissions are **required**: a spec declaring none is refused at
# registration, so an omission is an error rather than an open tool.
# ``Unrestricted()`` is the honest choice for a demo: it says "deliberately
# open" out loud, which is the whole point of the strict default. Swap it for
# a real ``PermissionCheck`` in anything real.
OPEN = [Unrestricted()]

# The target several tools act on, looked up by its number. Its ``reads`` are
# the lookup's arguments, so a tool with this as its ``instance_selector_spec``
# advertises ``number`` in its ``inputSchema``, required because the read says
# so, and a call without it is refused before the lookup runs.
BY_NUMBER = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=invoice_by_number,
    reads=Parameters([Parameter("number", "string", required=True)]),
)

INVOICE = DataclassPresenter(InvoiceOutput)


class VoidRule(PermissionCheck):
    """Anyone may void an unsent invoice; a sent one only a caller who sees the amounts."""

    message = "Only a caller holding invoices:amounts may void a sent invoice."

    def has_permission(self, principal, spec):
        return True

    def has_object_permission(self, principal, spec, target, *, call_context):
        return not target.sent or call_context.get("sees_amounts", False)


def _invoice_already_sent(exc: Exception, *, arguments: Mapping[str, Any]) -> ToolResult:
    """``arguments`` is named, so the handler is given what the caller sent."""
    asked = arguments.get("amount_cents")
    return build_error_tool_result(
        f"{exc}, so its amount was not set to {asked}", error_type="invoice_already_sent"
    )


# ----- What each caller may know of, and read ----------------------------------
# The clerk's token carries ``invoices:amounts`` and the intern's does not. The
# hook turns the token into one entry, and everything else reads it with
# ``.get``: registration and an in-process call carry none, and read as narrow.

# Both hand an amount over: the total, and a credit that deletes the invoice
# when it covers the amount, which a caller could probe for it.
MONEY_TOOLS = frozenset({"invoices.outstanding", "invoices.apply_credit"})


def caller_entries(request, token):
    return {"sees_amounts": token.has_scope(AMOUNTS_SCOPE)}


def gate(binding, call_context):
    return binding.name not in MONEY_TOOLS or call_context.get("sees_amounts", False)


def cut(binding, payload, call_context):
    if call_context.get("sees_amounts"):
        return payload
    if isinstance(payload, FileResult):
        return _receipt_without_amounts(payload)
    # A list tool's payload is its rows; any other is one row (or ``{}``).
    for row in payload if isinstance(payload, list) else [payload]:
        row.pop("amount_cents", None)
    return payload


def _receipt_without_amounts(receipt: FileResult) -> FileResult:
    rows = list(csv.reader(io.StringIO(receipt.read().decode())))
    keep = [at for at, column in enumerate(rows[0]) if column != "amount_cents"]
    out = io.StringIO()
    csv.writer(out).writerows([[row[at] for at in keep] for row in rows])
    return FileResult(out.getvalue().encode(), receipt.filename, receipt.content_type)


def build_server() -> MCPServer:
    """Construct and populate the example MCP server."""
    server = MCPServer(
        name="invoicing-example",
        version="0.0.1",
        description="Demo invoicing MCP surface",
        auth_backend=DemoTokenBackend(),
        session_store=InMemorySessionStore(),
        pool_seeds=DEFAULT_POOL_SEEDS.extend(currency=lambda: "EUR"),
        conventions=AgentConventions(
            missing_arguments=(
                "Missing required argument(s): {names}. "
                "Look the invoice up with `invoices.list` if you do not have it."
            ),
        ),
        exception_map={InvoiceAlreadySent: _invoice_already_sent},
        call_context_base=caller_entries,
        tool_gate=gate,
        result_cut=cut,
    )

    server.register_tool(
        ServiceSpec(
            service=create_invoice,
            validator=FormValidator(InvoiceForm),
            presenter=INVOICE,
            permissions=OPEN,
        ),
        name="invoices.create",
        description="Create a new invoice with a unique number and a positive amount.",
    )

    server.register_tool(
        ServiceSpec(
            service=mark_invoice_sent,
            reads=Parameters([Parameter("pk", "integer", required=True, minimum=1)]),
            presenter=INVOICE,
            permissions=OPEN,
        ),
        name="invoices.mark_sent",
        description="Flip an invoice's ``sent`` flag.",
    )

    server.register_tool(
        ServiceSpec(
            service=set_invoice_amount,
            instance_selector_spec=BY_NUMBER,
            reads=Parameters([Parameter("amount_cents", "integer", required=True, minimum=0)]),
            presenter=INVOICE,
            idempotent=True,
            permissions=OPEN,
        ),
        name="invoices.set_amount",
        description="Set the amount of the invoice with the given number.",
    )

    server.register_tool(
        ServiceSpec(
            service=apply_credit,
            instance_selector_spec=BY_NUMBER,
            reads=Parameters([Parameter("credit_cents", "integer", required=True)]),
            presenter=INVOICE,
            allow_none=True,
            permissions=OPEN,
        ),
        name="invoices.apply_credit",
        description=(
            "Take a credit off the invoice with the given number; "
            "an empty object when the credit settles it."
        ),
    )

    server.register_tool(
        ServiceSpec(
            service=write_off_invoice,
            validator=WriteOffValidator(),
            presenter=INVOICE,
            allow_none=True,
            permissions=OPEN,
        ),
        name="invoices.write_off",
        description="Delete the invoice with the given number, saying why.",
    )

    server.register_tool(
        ServiceSpec(
            service=void_invoice,
            instance_selector_spec=BY_NUMBER,
            presenter=INVOICE,
            allow_none=True,
            permissions=[VoidRule()],
        ),
        name="invoices.void",
        description="Void (delete) an invoice by number. A sent one needs invoices:amounts.",
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=list_invoices,
            filter_set=InvoiceFilterSet,
            shapes=Parameters([FIELDS]),
            presenter=SelectableInvoicePresenter(),
            permissions=OPEN,
        ),
        name="invoices.list",
        description="List invoices, optionally filtered / ordered / paginated.",
        paginate=True,
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=invoices_by_sent,
            reads=Parameters([Parameter("sent", "boolean", required=True)]),
            presenter=INVOICE,
            permissions=OPEN,
        ),
        name="invoices.unsent",
        description="Invoices not sent yet.",
        paginate=True,
        server_arguments=ServerArguments(values={"sent": False}),
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=find_invoice,
            reads=Parameters([Parameter("number", "string", required=True)]),
            presenter=INVOICE,
            allow_none=True,
            permissions=OPEN,
        ),
        name="invoices.find",
        description="Find an invoice by number; an empty object when there is none.",
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=outstanding_total,
            presenter=DataclassPresenter(OutstandingTotal),
            permissions=OPEN,
        ),
        name="invoices.outstanding",
        description="The total of unsent invoices, in the account's currency.",
    )

    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=get_invoice,
            reads=Parameters([Parameter("pk", "integer", required=True)]),
            presenter=INVOICE,
            permissions=OPEN,
        ),
        name="invoice",
        uri_template="invoices://{pk}",
        description="A single invoice by primary key.",
    )

    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=get_invoice,
            reads=Parameters([Parameter("pk", "integer", required=True)]),
            presenter=FilePresenter(
                "text/csv",
                render=invoice_receipt,
                filename=lambda invoice: f"{invoice.number}.csv",
            ),
            permissions=OPEN,
        ),
        name="invoice-receipt",
        uri_template="invoices://{pk}/receipt",
        description="An invoice's receipt, as a CSV file.",
        max_result_bytes=1_048_576,
    )

    server.register_ui_resource(
        name="invoices-table",
        uri="ui://invoices/table.html",
        html="<table id='invoices'></table>",
        description="Invoices, as a table a host draws inline.",
        ui=UIResourceMeta(permissions=(UIPermission.CLIPBOARD_WRITE,)),
    )

    server.register_tool(
        ServiceSpec(
            service=reprice_invoices,
            validator=DataclassValidator(RepriceRow),
            many=True,
            collection_selector_spec=SelectorSpec(
                kind=SelectorKind.LIST,
                selector=unsent_invoices_numbered,
                reads=Parameters([Parameter("prefix", "string", required=True)]),
            ),
            presenter=INVOICE,
            permissions=OPEN,
        ),
        name="invoices.bulk_reprice",
        description="Set the amounts of the unsent invoices whose number has a prefix.",
    )

    def compose_invoice_email(*, pk: str) -> list[PromptMessage]:
        """A prompt that pulls live data from the database."""
        invoice = Invoice.objects.get(pk=int(pk))
        body: str = (
            f"Hello,\n\n"
            f"Invoice {invoice.number} for ${invoice.amount_cents / 100:.2f} "
            f"is now ready. Please remit at your convenience.\n\n"
            f"— Accounting"
        )
        return [PromptMessage.text(role="user", text=body)]

    server.register_prompt(
        name="compose_invoice_email",
        render=compose_invoice_email,
        description="Render a customer email body for an invoice.",
        arguments=[
            PromptArgument(name="pk", description="Invoice primary key", required=True),
        ],
        permissions=[Unrestricted()],
        scopes="invoices:email",
    )

    return server
