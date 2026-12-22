from __future__ import annotations

import django_filters

from invoices.models import Invoice

# Each of these narrows or ranks by amount, so a caller who may not read amounts
# could binary-search them out of any one.
AMOUNT_FILTERS = frozenset({"min_amount", "max_amount", "ordering"})


class InvoiceFilterSet(django_filters.FilterSet):
    sent = django_filters.BooleanFilter()
    min_amount = django_filters.NumberFilter(field_name="amount_cents", lookup_expr="gte")
    max_amount = django_filters.NumberFilter(field_name="amount_cents", lookup_expr="lte")
    created_after = django_filters.DateTimeFilter(field_name="created_at", lookup_expr="gte")
    number = django_filters.CharFilter(lookup_expr="icontains")
    # Read as an array choosing among the public names on the right, each optionally
    # prefixed with ``-``, and never the ORM paths on the left.
    ordering = django_filters.OrderingFilter(
        fields=(("created_at", "created"), ("amount_cents", "amount")),
    )

    class Meta:
        model = Invoice
        fields = ["sent", "min_amount", "max_amount", "created_after", "number"]

    @classmethod
    def filters_for_call(cls, *, call_context):
        # ``.get``: registration and a caller the server cannot place carry no entry.
        if call_context.get("sees_amounts"):
            return tuple(cls.base_filters)
        return tuple(name for name in cls.base_filters if name not in AMOUNT_FILTERS)
