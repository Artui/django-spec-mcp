from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import ActingFor, Impersonating


def carried_principal(user: Any) -> Any:
    """What a record holds of ``user``: a ``pk``, or the pairs the kernel resolves people from."""
    if isinstance(user, Impersonating):
        return {"actor": _pair(user.actor), "subject": _pair(user.subject)}
    if isinstance(user, ActingFor):
        return {"acting_for": [_pair(link) for link in user.chain]}
    return getattr(user, "pk", None)


def _pair(person: Any) -> list[Any]:
    """``person`` as the kernel's ``(kind, id)``; ``user`` is the one kind a worker can look up."""
    if not isinstance(person, get_user_model()):
        raise ImproperlyConfigured(
            f"The token's {type(person).__name__} is not of AUTH_USER_MODEL, so a worker could "
            "not look it up again. A caller naming two people or more runs a task only when "
            "each is a user; call the tool without a task."
        )
    return ["user", person.pk]


__all__ = ["carried_principal"]
