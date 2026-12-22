from __future__ import annotations

import logging

from django.db.models import QuerySet
from django_service_specs import ServiceError, ServiceValidationError

from invoices.models import Invoice
from invoices.shapes import RepriceRow

logger = logging.getLogger(__name__)


class InvoiceAlreadySent(Exception):
    """A project's own exception; ``exception_map=`` turns it into the model's answer."""


def create_invoice(*, number: str, amount_cents: int) -> Invoice:
    """Create a new invoice. Returns the created instance for presenting."""
    return Invoice.objects.create(number=number, amount_cents=amount_cents)


def mark_invoice_sent(*, pk: int) -> Invoice:
    """``ServiceError`` is answered as an ``isError`` tool result the model can act on."""
    try:
        invoice: Invoice = Invoice.objects.get(pk=pk)
    except Invoice.DoesNotExist as exc:
        raise ServiceError(f"Invoice {pk} not found") from exc
    if invoice.sent:
        raise ServiceError(f"Invoice {pk} is already sent")
    invoice.sent = True
    invoice.save(update_fields=["sent"])
    return invoice


def set_invoice_amount(*, instance: Invoice, amount_cents: int) -> Invoice:
    """A sent invoice's amount is fixed; ``exception_map=`` answers the refusal."""
    if instance.sent:
        raise InvoiceAlreadySent(f"Invoice {instance.number} is already sent")
    instance.amount_cents = amount_cents
    instance.save(update_fields=["amount_cents"])
    return instance


def write_off_invoice(*, number: str, reason: str = "") -> None:
    """``reason`` is asked of MCP callers alone, so elsewhere the default stands."""
    deleted, _ = Invoice.objects.filter(number=number).delete()
    if not deleted:
        raise ServiceError(f"Invoice {number} not found")
    logger.info("Wrote off invoice %s: %s", number, reason)


def void_invoice(*, instance: Invoice) -> None:
    """Delete the invoice ``invoice_by_number`` found; who may is the spec's ``VoidRule``."""
    instance.delete()


def apply_credit(*, instance: Invoice, credit_cents: int) -> Invoice | None:
    """A credit covering the whole amount deletes the invoice and returns ``None``."""
    if credit_cents <= 0:
        raise ServiceValidationError({"credit_cents": ["A credit must be positive."]})
    if credit_cents >= instance.amount_cents:
        instance.delete()
        return None
    instance.amount_cents -= credit_cents
    instance.save(update_fields=["amount_cents"])
    return instance


def reprice_invoices(*, collection: QuerySet[Invoice], data: list[RepriceRow]) -> list[Invoice]:
    """Set the amount of each invoice in ``collection`` that a row in ``data`` names."""
    amounts = {row.number: row.amount_cents for row in data}
    repriced = [invoice for invoice in collection if invoice.number in amounts]
    for invoice in repriced:
        invoice.amount_cents = amounts[invoice.number]
        invoice.save(update_fields=["amount_cents"])
    return repriced
