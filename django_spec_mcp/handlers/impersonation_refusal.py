from __future__ import annotations

from typing import Any

from django_service_specs import (
    DispatchError,
    Impersonating,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
    authorize,
)

from django_spec_mcp.handlers.kernel_denials import KERNEL_DENIALS

# Anyone may run it, so all ``authorize`` can refuse an impersonation for is the two
# people and the policy.
_OPEN_TO_ALL = SelectorSpec(
    kind=SelectorKind.LIST, selector=lambda: [], permissions=[Unrestricted()]
)


def impersonation_refusal(user: Any) -> DispatchError | None:
    """Why ``user`` may not run at all as an impersonation, or ``None``, as for anyone else."""
    if not isinstance(user, Impersonating):
        return None
    try:
        authorize(_OPEN_TO_ALL, user)
    except KERNEL_DENIALS as refusal:
        return refusal
    return None


__all__ = ["impersonation_refusal"]
