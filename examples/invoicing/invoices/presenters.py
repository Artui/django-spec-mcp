from __future__ import annotations

import dataclasses
from typing import Any

from django_service_specs import DataclassPresenter, Parameter, PresentationContext

from invoices.shapes import InvoiceOutput

FIELDS = Parameter(
    "fields",
    "array",
    items="string",
    # Every name the presenter can render, so the shape check refuses any other
    # before the selector runs: ``fields: ["items"]`` names the page envelope,
    # and no invoice has an ``items`` field.
    choices=tuple(field.name for field in dataclasses.fields(InvoiceOutput)),
    help="Invoice fields to return, e.g. id and number",
)
"""The ``fields`` shape ``invoices.list`` declares and this presenter reads."""


class SelectableInvoicePresenter(DataclassPresenter):
    """``InvoiceOutput``, narrowed row by row to the call's ``fields`` shape."""

    def __init__(self) -> None:
        super().__init__(InvoiceOutput)

    def presented(self, value: Any, context: PresentationContext | None) -> Any:
        data = self.present(value)
        wanted = context.shapes.get("fields") if context is not None else None
        if not wanted:
            return data
        return {name: data[name] for name in wanted}
