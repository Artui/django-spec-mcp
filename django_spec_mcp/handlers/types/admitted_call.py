from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission


@dataclass(frozen=True)
class AdmittedCall:
    """A ``tools/call`` admitted before it is handled, on the ``arguments`` it is to run with."""

    prior: ResolvedInput
    arguments: dict[str, Any]
    admission: KernelAdmission


__all__ = ["AdmittedCall"]
