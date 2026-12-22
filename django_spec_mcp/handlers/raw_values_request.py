from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_service_specs import (
    AudienceProjection,
    InvalidArguments,
    split_raw_values,
)

from django_spec_mcp.handlers.types.kernel_admission import KernelAdmission
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding


def raw_values_request(
    binding: KernelToolBinding, arguments: dict[str, Any], admission: KernelAdmission
) -> tuple[Mapping[str, Any], AudienceProjection]:
    """``split_raw_values``, a wrong value refused after what the admission was refused with."""
    try:
        return split_raw_values(arguments, binding.audience_projection)
    except InvalidArguments:
        if admission.refusal is not None:
            raise admission.refusal from None
        raise


__all__ = ["raw_values_request"]
