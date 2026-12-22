from __future__ import annotations

from django_service_specs import (
    ContextRowNotFound,
)

from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission


def found_no_row(admission: KernelAdmission) -> bool:
    """Whether the admission's ``build`` found no row, which the run would only find again."""
    return isinstance(admission.refusal, ContextRowNotFound)


__all__ = ["found_no_row"]
