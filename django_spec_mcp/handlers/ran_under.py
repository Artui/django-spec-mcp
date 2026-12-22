from __future__ import annotations

from typing import Any, cast

from django_service_specs import (
    DispatchResult,
    PresentationContext,
)


def ran_under(result: DispatchResult) -> dict[str, Any]:
    """The context a dispatched ``result``'s call ran under, what the spec's ``build`` added too."""
    return cast(PresentationContext, result.context).call_context


__all__ = ["ran_under"]
