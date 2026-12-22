from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser


def principal_of(user: Any) -> Any:
    """The principal a kernel dispatch runs for: ``user``, or an ``AnonymousUser``."""
    return AnonymousUser() if user is None else user


__all__ = ["principal_of"]
