from __future__ import annotations

from typing import Any

from django_service_specs import Impersonating


def impersonator_of(user: Any) -> Any:
    """The kernel's ``impersonator`` entry, for a pool or a check no spec's dispatch fills."""
    return user.actor if isinstance(user, Impersonating) else None


__all__ = ["impersonator_of"]
