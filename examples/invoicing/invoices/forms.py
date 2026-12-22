from __future__ import annotations

from django import forms


class InvoiceForm(forms.Form):
    """``invoices.create``'s arguments: a form, for its ``max_length`` and ``min_value`` rules."""

    number = forms.CharField(max_length=32)
    amount_cents = forms.IntegerField(min_value=0)
