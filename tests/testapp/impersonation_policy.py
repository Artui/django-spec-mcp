from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model


def staff_may_impersonate(actor: Any, subject: Any) -> bool:
    """Staff may be anyone who is not staff."""
    return bool(actor.is_staff and not subject.is_staff)


def staff_may_by_the_table(actor: Any, subject: Any) -> bool:
    """The same, after a query, which Django refuses on an event loop."""
    get_user_model().objects.exists()
    return staff_may_impersonate(actor, subject)


POLICY = f"{__name__}.{staff_may_impersonate.__name__}"
"""What ``SERVICE_SPECS_IMPERSONATION_POLICY`` names it by."""

QUERYING_POLICY = f"{__name__}.{staff_may_by_the_table.__name__}"
"""The policy that asks the database."""
