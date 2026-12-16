from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from django_service_specs import FieldMarking, ValueFormatter


@dataclass
class InvoiceInput:
    """An invoice as the caller sends it."""

    number: str
    amount_cents: int = 0


@dataclass
class InvoiceOutput:
    """An invoice as the service presents it."""

    id: int
    number: str
    amount_cents: int
    sent: bool


@dataclass
class AgentInvoiceOutput:
    """An invoice presented with audience markings in ``Annotated`` extras."""

    id: Annotated[int, FieldMarking.handle("Invoice handle.")]
    number: Annotated[str, FieldMarking.label()]
    amount_cents: int
    sent: Annotated[bool, FieldMarking.hidden()]
    status: Literal["PENDING_REVIEW", "PAID"] = "PENDING_REVIEW"


@dataclass
class FormattedInvoiceOutput:
    """An invoice formatted for a reader, in fields a caller may ask for raw and one it may not."""

    id: Annotated[int, FieldMarking.handle()]
    amount_cents: Annotated[
        int,
        FieldMarking.formatted(
            ValueFormatter(
                lambda cents: f"EUR {cents / 100:.2f}",
                produces="string",
                schema={"description": "Euros.", "examples": ["EUR 12.40"]},
                raw_on_request=True,
            ),
            description="What the customer owes.",
        ),
    ]
    number: Annotated[
        str, FieldMarking.formatted(ValueFormatter(lambda number: number[-4:], produces="string"))
    ]
    due: Annotated[date | None, FieldMarking.timestamp("%d %b %Y", raw_on_request=True)] = None
