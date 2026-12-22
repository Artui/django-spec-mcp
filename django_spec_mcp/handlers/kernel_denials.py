from __future__ import annotations

from django_service_specs import (
    DispatchError,
    NotPermitted,
    PrincipalUnavailable,
)

# The two refusals the kernel's prelude answers before the call is anyone's to
# charge: a principal its checks refuse, and one with no active account. Both
# are ``-32006`` in ``KERNEL_REFUSALS``. One arc to coverage at every
# ``except``: ``PrincipalUnavailable`` is held by
# ``test_a_deactivated_principal_is_not_charged`` and
# ``test_a_deactivated_reader_is_not_charged``, ``NotPermitted`` by
# ``test_a_caller_the_spec_refuses_is_not_charged``.
KERNEL_DENIALS: tuple[type[DispatchError], ...] = (NotPermitted, PrincipalUnavailable)


__all__ = ["KERNEL_DENIALS"]
