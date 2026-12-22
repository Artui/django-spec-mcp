from __future__ import annotations

from typing import Any

from django_spec_mcp.output.build_error_tool_result import build_error_tool_result
from django_spec_mcp.types.elicit_action import ElicitAction


def refusal_result(action: ElicitAction) -> dict[str, Any]:
    """The tool result for a user who was asked and did not answer."""
    declined: bool = action is ElicitAction.DECLINE
    message: str = (
        "The user declined to provide the input this tool asked for."
        if declined
        else "The user dismissed the request for input without answering."
    )
    return build_error_tool_result(
        message,
        error_type="input_declined" if declined else "input_cancelled",
        detail={"action": action.value},
    ).to_dict()


__all__ = ["refusal_result"]
