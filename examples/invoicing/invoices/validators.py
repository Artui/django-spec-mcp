from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_service_specs import (
    Parameter,
    Parameters,
    ValidationContext,
    Validator,
    call_transport,
)

from django_spec_mcp import MCP_TRANSPORT


class WriteOffValidator(Validator):
    """``reason`` is asked of an MCP caller, whom nobody can ask afterwards.
    Read ``call_transport``, not the request, which is ``None`` on a listing.
    """

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        declared = [Parameter("number", "string", required=True)]
        if call_context is not None and call_transport(call_context) == MCP_TRANSPORT:
            declared.append(Parameter("reason", "string", required=True))
        return Parameters(declared)

    def validate(self, arguments: Mapping[str, Any], context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)
