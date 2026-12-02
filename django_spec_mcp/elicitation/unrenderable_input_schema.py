from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured


class UnrenderableInputSchema(ImproperlyConfigured):
    """An ``AdditionalInputRequired`` field no elicitation form can render: the call degrades."""


__all__ = ["UnrenderableInputSchema"]
