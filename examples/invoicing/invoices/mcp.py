"""MCP server factory for the invoicing example.

All registrations live in one place so the wire surface is easy to
read in a single pass. Real projects can split this across multiple
modules (one per app) and combine them into a single ``MCPServer``.

Every operation is a ``django_service_specs`` spec: what it takes
(a ``Validator`` or ``reads``), who may run it (``permissions``), what it
returns (a ``Presenter``). The server only mounts them, so the same specs
could be served by any other transport the kernel has.
"""

from __future__ import annotations

import csv
import io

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


def _invoice_already_sent(exc: Exception) -> ToolResult:
    return build_error_tool_result(str(exc), error_type="invoice_already_sent")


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
        # A mounted server has no default backend. This one knows two
        # hard-coded tokens (invoices/auth.py) and is a demo of the seam: a
        # request without one of them is a 401 whose challenge points at the
        # metadata document. Production verifies its own authorization
        # server's tokens instead (docs/auth.md).
        auth_backend=DemoTokenBackend(),
        # Fine for single-process dev. The default DjangoCacheSessionStore
        # works across workers.
        session_store=InMemorySessionStore(),
        # What every spec on this mount may read without it being a tool
        # argument: here a fixed currency, which ``invoices.outstanding``
        # reads. A real project resolves it per caller, e.g.
        # ``currency=lambda *, user: user.organisation.currency``. A
        # registered name is reserved, so a client cannot send its own.
        pool_seeds=DEFAULT_POOL_SEEDS.extend(currency=lambda: "EUR"),
        # The sentences this server writes for the model, rather than any one
        # tool. Each field left alone keeps the package's wording; this one
        # tells a model that left out an invoice's number where to find it,
        # so ``invoices.set_amount`` called without ``number`` says so.
        conventions=AgentConventions(
            missing_arguments=(
                "Missing required argument(s): {names}. "
                "Look the invoice up with `invoices.list` if you do not have it."
            ),
        ),
        # How a tool answers an exception of the project's own. Without an entry
        # ``InvoiceAlreadySent`` would be a ``-32603``, which tells a model nothing it
        # can act on; with one it is a tool result the model can read.
        exception_map={InvoiceAlreadySent: _invoice_already_sent},
        # Who may see the money: the token's scope becomes one entry the
        # filters, the gate and the cut read (invoices/filters.py).
        call_context_base=caller_entries,
        tool_gate=gate,
        result_cut=cut,
    )

    # ----- Service tools (mutations) -----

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
            # The target is looked up by number: the tool's ``inputSchema``
            # advertises the lookup's ``number`` beside ``amount_cents``.
            instance_selector_spec=BY_NUMBER,
            reads=Parameters([Parameter("amount_cents", "integer", required=True, minimum=0)]),
            # No output re-read: the service's own return is presented.
            presenter=INVOICE,
            # Setting an amount twice is setting it once, so the tool lists
            # ``idempotentHint: true`` and a client may retry it freely.
            idempotent=True,
            permissions=OPEN,
        ),
        name="invoices.set_amount",
        description="Set the amount of the invoice with the given number.",
    )

    server.register_tool(
        ServiceSpec(
            service=apply_credit,
            # No Validator: ``credit_cents`` is one of the spec's ``reads``, so
            # the ``inputSchema`` lists it beside the lookup's ``number``. Under
            # the default ``unknown_arguments=REJECT`` that set is closed
            # (``additionalProperties: false``), and a call naming anything
            # else is a ``validation_error`` rather than an argument dropped
            # unread.
            instance_selector_spec=BY_NUMBER,
            reads=Parameters([Parameter("credit_cents", "integer", required=True)]),
            # Nothing is re-read: the service's own return is presented, and a
            # credit that settles the invoice returns ``None``.
            # ``allow_none=True`` says so, and that call is served as ``{}``.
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
            # Declares ``reason`` to a call over MCP alone. The listing reads it
            # under the same ``mcp`` stamp the call dispatches under, so the
            # ``inputSchema`` lists it and a client following the schema sends it.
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
            # A refusal that depends on the row, not on a scope the token could
            # gain. ``DENIALS_AS_TOOL_ERRORS`` (invoicing/settings.py) answers it
            # as a ``permission_denied`` result carrying this check's message,
            # which the model reads, rather than a 403 a client takes for auth.
            permissions=[VoidRule()],
        ),
        name="invoices.void",
        description="Void (delete) an invoice by number. A sent one needs invoices:amounts.",
    )

    # ----- Selector tools (reads) -----

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=list_invoices,
            # Its filters are reads: the kernel reads each one as a Parameter,
            # so the ``inputSchema`` lists them and the closed argument set
            # admits them. Ordering is a filter like any other, declared on
            # the FilterSet rather than as a registration knob.
            filter_set=InvoiceFilterSet,
            # Field selection, which shapes what the presenter renders rather
            # than which rows are read, so it is a ``shape``: it never reaches
            # the selector or the FilterSet. Because the tool pages, the
            # advertised description gains a sentence saying the selection
            # applies to each item, never to the envelope; a selection that
            # names the envelope anyway comes back as a ``validation_error``
            # rather than as a page of empty rows, refused by the declaration's
            # ``choices`` before the selector runs.
            shapes=Parameters([FIELDS]),
            presenter=SelectableInvoicePresenter(),
            permissions=OPEN,
        ),
        name="invoices.list",
        description="List invoices, optionally filtered / ordered / paginated.",
        paginate=True,
    )

    # An argument the mount answers itself. ``sent`` is the selector's own
    # read; binding it here takes it out of the tool's ``inputSchema`` and
    # drops a client's value for it before anything reads it.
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
            # A miss is an answer, not an error: the call succeeds with
            # ``structuredContent: {}``.
            allow_none=True,
            permissions=OPEN,
        ),
        name="invoices.find",
        description="Find an invoice by number; an empty object when there is none.",
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            # Reads ``currency`` from the server's ``pool_seeds``.
            selector=outstanding_total,
            presenter=DataclassPresenter(OutstandingTotal),
            permissions=OPEN,
        ),
        name="invoices.outstanding",
        description="The total of unsent invoices, in the account's currency.",
    )

    # ----- Resource (single invoice by PK via URI template) -----

    # A resource is as reachable as a tool, so it declares its permissions
    # the same way. Its URI template's ``pk`` is the spec's read.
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

    # ----- Resource (an invoice's receipt as a file) -----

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

    # ----- Interactive view (a document a host draws inline) -----

    server.register_ui_resource(
        name="invoices-table",
        uri="ui://invoices/table.html",
        html="<table id='invoices'></table>",
        description="Invoices, as a table a host draws inline.",
        ui=UIResourceMeta(permissions=(UIPermission.CLIPBOARD_WRITE,)),
    )

    # ----- Many tool over a collection (reprice a set of unsent invoices) -----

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

    # ----- Prompt (renders an email body for an invoice) -----

    def compose_invoice_email(*, pk: str) -> list[PromptMessage]:
        """Render an email body for a single invoice — illustrates a
        prompt that pulls live data from the database."""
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
        # A prompt reads the database here, so it is gated like everything
        # else on this server, by the same kernel checks a spec takes: each is
        # asked has_permission(principal, binding). Deliberately open, as the
        # specs are; swap Unrestricted() for the real check in anything real.
        permissions=[Unrestricted()],
        # The scope gate, asked before the checks: a token without
        # ``invoices:email`` is refused with a 403 whose challenge names the
        # scope, so a client knows what to ask its authorization server for.
        scopes="invoices:email",
    )

    return server
