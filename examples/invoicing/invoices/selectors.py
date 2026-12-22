from __future__ import annotations

from django.db.models import QuerySet, Sum

from invoices.models import Invoice
from invoices.shapes import OutstandingTotal


def list_invoices() -> QuerySet[Invoice]:
    """Unscoped, so every caller sees the demo data; scope to the caller in a real project."""
    return Invoice.objects.all()


def get_invoice(*, pk: int) -> QuerySet[Invoice]:
    """A queryset, so a URI naming no invoice is the kernel's not-found."""
    return Invoice.objects.filter(pk=pk)


def invoice_by_number(*, number: str) -> QuerySet[Invoice]:
    """The target ``BY_NUMBER`` looks up for the tools acting on one invoice."""
    return Invoice.objects.filter(number=number)


def find_invoice(*, number: str) -> QuerySet[Invoice]:
    """Backs ``invoices.find``, which may find nothing (``allow_none=True``)."""
    return Invoice.objects.filter(number=number)


def outstanding_total(*, currency: str) -> OutstandingTotal:
    """``currency`` is the mount's pool seed, not a tool argument."""
    total = Invoice.objects.filter(sent=False).aggregate(total=Sum("amount_cents"))["total"]
    return OutstandingTotal(amount_cents=total or 0, currency=currency)


def invoices_by_sent(*, sent: bool) -> QuerySet[Invoice]:
    """``sent`` is bound by the tool's ``server_arguments=``, never the client's."""
    return Invoice.objects.filter(sent=sent).order_by("number")


def unsent_invoices_numbered(*, prefix: str) -> QuerySet[Invoice]:
    """Backs ``invoices.bulk_reprice``'s collection: the unsent invoices whose number starts so."""
    return Invoice.objects.filter(sent=False, number__startswith=prefix).order_by("number")


def invoice_receipt(invoice: Invoice) -> bytes:
    """The ``invoice-receipt`` resource's file: one invoice as a CSV row under a header."""
    return f"number,amount_cents\r\n{invoice.number},{invoice.amount_cents}\r\n".encode()
