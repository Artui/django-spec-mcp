from __future__ import annotations

from typing import Any

from django_service_specs import (
    ActingFor,
    AllOf,
    Impersonating,
    PermissionCheck,
    Unrestricted,
    is_deactivated,
    sync_answer,
)

from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.handlers.impersonation_refusal import impersonation_refusal
from django_spec_mcp.handlers.impersonator_of import impersonator_of
from django_spec_mcp.handlers.principal_of import principal_of
from django_spec_mcp.handlers.utils import scope_verdict
from django_spec_mcp.registry.types.prompt_binding import PromptBinding
from django_spec_mcp.registry.types.resource_binding import ResourceBinding


def judge_binding(
    binding: PromptBinding | ResourceBinding, token: TokenInfo
) -> tuple[bool, list[str]]:
    """Whether the caller may use a prompt or a view; standing in for the kernel's ``authorize``."""
    allowed, required = scope_verdict(binding.scopes, token)
    if not allowed:
        return allowed, required
    principal: Any = principal_of(token.user)
    if is_deactivated(principal) or impersonation_refusal(principal) is not None:
        return False, []
    for person in _asked_about(principal):
        for check in binding.permissions:
            if not _answers(check, person, binding, impersonator_of(principal)):
                return False, []
    return True, []


def _asked_about(principal: Any) -> tuple[Any, ...]:
    """Whom a check is asked about: each link of a chain, or an impersonation's subject."""
    if isinstance(principal, ActingFor):
        return principal.chain
    return (principal.subject if isinstance(principal, Impersonating) else principal,)


def _answers(check: PermissionCheck, person: Any, binding: Any, actor: Any) -> Any:
    """The kernel's ``AllOf`` offers ``impersonator``; it refuses to hold ``Unrestricted``."""
    if isinstance(check, Unrestricted):
        asked = f"{type(check).__name__}.has_permission"
        return sync_answer(check.has_permission(person, binding), asked=asked)
    return AllOf(check).has_permission(person, binding, impersonator=actor)


__all__ = ["judge_binding"]
