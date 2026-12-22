from __future__ import annotations

from typing import Any

from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.elicitation.fingerprint_request import fingerprint_request
from django_spec_mcp.elicitation.read_elicit_answer import read_elicit_answer
from django_spec_mcp.elicitation.types.elicit_answer import ElicitAnswer
from django_spec_mcp.elicitation.types.request_state import RequestState
from django_spec_mcp.elicitation.types.resolved_input import ResolvedInput
from django_spec_mcp.elicitation.verify_request_state import verify_request_state
from django_spec_mcp.handlers.tools_call_method import TOOLS_CALL_METHOD
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.types.elicit_action import ElicitAction


def resolve_prior_input(
    params: dict[str, Any],
    tool_name: str,
    arguments: dict[str, Any],
    context: MCPCallContext,
) -> ResolvedInput:
    """Fold any earlier round's answers into the arguments this call runs with."""
    fingerprint: str = fingerprint_request(
        TOOLS_CALL_METHOD, {"name": tool_name, "arguments": arguments}
    )
    state: RequestState | None = verify_request_state(
        params.get("requestState"),
        principal=principal_for_token(context.token),
        fingerprint=fingerprint,
        max_age=context.config.input_request_ttl_seconds,
    )
    answer: ElicitAnswer | None = read_elicit_answer(params)

    if answer is not None and answer.action is not ElicitAction.ACCEPT:
        return ResolvedInput(
            arguments=arguments,
            fingerprint=fingerprint,
            round=state.round if state else 0,
            refused_with=answer.action,
        )

    carried: dict[str, Any] = dict(state.answers) if state else {}
    if answer is not None:
        carried.update(answer.content)
    return ResolvedInput(
        arguments={**arguments, **carried},
        fingerprint=fingerprint,
        round=state.round if state else 0,
        carried=carried,
    )


__all__ = ["resolve_prior_input"]
