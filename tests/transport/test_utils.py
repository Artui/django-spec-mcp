from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.handlers.utils import forbidden
from django_spec_mcp.transport.utils import challenged_error_response


def test_user_with_pk_maps_to_user_principal() -> None:
    token = TokenInfo(user=SimpleNamespace(pk=42))
    assert principal_for_token(token) == "user:42"


def test_anonymous_user_maps_to_shared_anonymous_principal() -> None:
    token = TokenInfo(user=AnonymousUser())
    assert principal_for_token(token) == "anonymous"


def test_none_user_maps_to_anonymous() -> None:
    assert principal_for_token(TokenInfo(user=None)) == "anonymous"


@pytest.mark.parametrize(
    ("scopes", "status", "challenged"),
    [(["invoices:write"], 403, True), ([], 403, False), (["invoices:write"], 200, False)],
    ids=["scoped-403", "unscoped-403", "scoped-200"],
)
def test_only_a_403_naming_scopes_carries_their_challenge(
    scopes: list[str], status: int, challenged: bool
) -> None:
    error = forbidden(scopes)

    response = challenged_error_response(
        error, request_id=1, status=status, backend=AllowAnyBackend()
    )

    assert ("WWW-Authenticate" in response) is challenged
    if challenged:
        assert 'error="insufficient_scope"' in response["WWW-Authenticate"]
        assert 'scope="invoices:write"' in response["WWW-Authenticate"]
