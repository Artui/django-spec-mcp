from __future__ import annotations

import json
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db.models import Model
from django_service_specs import ActingFor, Impersonating

from django_spec_mcp.auth.types.token_info import TokenInfo


def principal_for_token(token: TokenInfo) -> str:
    """Derive the stable principal id that owns a session or a task."""
    user: Any = token.user
    if isinstance(user, Impersonating):
        return _joint_key("impersonating", (user.actor, user.subject))
    if isinstance(user, ActingFor):
        return _joint_key("acting-for", user.chain)
    pk = _pk_of(user)
    return "anonymous" if pk is None else f"user:{pk}"


def _joint_key(joined: str, people: tuple[Any, ...]) -> str:
    """One key for ``people`` in order, as JSON, so no ``pk`` can forge another key's shape."""
    named = [None if _pk_of(person) is None else _named(person) for person in people]
    return f"{joined}:{json.dumps(named, separators=(',', ':'))}"


def _named(person: Any) -> list[str]:
    """A person's kind and ``pk``, which kinds may share; no model's label has a colon."""
    kind = person.__class__
    if isinstance(person, Model):
        return [kind._meta.concrete_model._meta.label_lower, str(person.pk)]
    return [f"{kind.__module__}:{kind.__qualname__}", str(person.pk)]


def _pk_of(person: Any) -> Any:
    """``person``'s ``pk``, ``None`` for nobody; an authenticated person with none is refused."""
    pk: Any = getattr(person, "pk", None)
    if pk is not None:
        return pk
    if person is None or getattr(person, "is_authenticated", None) is False:
        return None
    raise ImproperlyConfigured(
        f"The auth backend resolved an authenticated caller to {type(person).__name__}, "
        "which has no 'pk'. Sessions and tasks are owned by a principal id derived "
        "from that primary key, so every such caller would share one principal — "
        "each able to present the others' session ids and read their task results. "
        "Give the resolved user a 'pk', or return AnonymousUser if the caller is "
        "genuinely unauthenticated."
    )


__all__ = ["principal_for_token"]
