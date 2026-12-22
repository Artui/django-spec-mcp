from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import ActingFor, Impersonating

from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.auth.types.token_info import TokenInfo

# --- an authenticated caller with no primary key -----------------------------


class _Nameless:
    """A resolved principal a backend might plausibly return: no ``pk``."""

    is_authenticated = True


class _Undeclared:
    """Declares neither ``pk`` nor ``is_authenticated`` — the ambiguous case."""


def test_an_authenticated_caller_with_no_pk_is_refused() -> None:
    """The security content of this function."""
    with pytest.raises(ImproperlyConfigured) as excinfo:
        principal_for_token(TokenInfo(user=_Nameless(), scopes=()))

    message = str(excinfo.value)
    assert "_Nameless" in message
    assert "pk" in message
    assert "AnonymousUser" in message


def test_a_user_declaring_neither_is_refused_too() -> None:
    """Ambiguity resolves to refusal, not to sharing."""
    with pytest.raises(ImproperlyConfigured):
        principal_for_token(TokenInfo(user=_Undeclared(), scopes=()))


def test_a_deliberately_anonymous_caller_still_shares_the_principal() -> None:
    """Sharing is correct when nobody was identified."""
    assert principal_for_token(TokenInfo(user=AnonymousUser(), scopes=())) == "anonymous"


def test_a_token_with_no_user_at_all_is_anonymous() -> None:
    assert principal_for_token(TokenInfo(user=None, scopes=())) == "anonymous"


# --- a token naming two people or more ---------------------------------------


@dataclass(frozen=True)
class _Client:
    """An API client: no user model, and a key a user may hold too."""

    pk: Any
    is_authenticated: bool = True


def _key(user: Any) -> str:
    return principal_for_token(TokenInfo(user=user))


def test_a_plain_users_key_is_the_one_stored_sessions_carry() -> None:
    assert _key(User(pk=7)) == "user:7"


def test_an_impersonation_names_both_people_the_actor_first() -> None:
    assert _key(Impersonating(User(pk=7), User(pk=8))) == (
        'impersonating:[["auth.user","7"],["auth.user","8"]]'
    )


def test_a_chain_names_every_link_in_order() -> None:
    assert _key(ActingFor((User(pk=7), User(pk=8), User(pk=9)))) == (
        'acting-for:[["auth.user","7"],["auth.user","8"],["auth.user","9"]]'
    )


def test_no_two_callers_share_a_key() -> None:
    """Order, kind of caller, kind of person, how many, and a pk forging a separator."""
    a, b, c = User(pk=7), User(pk=8), User(pk=9)
    forged = '7"],["auth.user","8'
    callers = [
        a,
        b,
        Impersonating(a, b),
        Impersonating(b, a),
        ActingFor((a, b)),
        ActingFor((b, a)),
        ActingFor((a, b, c)),
        ActingFor((a, a, b)),
        ActingFor((a, AnonymousUser())),
        Impersonating(a, AnonymousUser()),
        Impersonating(_Client(7), b),
        ActingFor((_Client(7), b)),
        ActingFor((a, _Client(8))),
        ActingFor((_Client(forged), c)),
        Impersonating(_Client(forged), c),
        _Client('impersonating:[["auth.user","7"],["auth.user","8"]]'),
        AnonymousUser(),
    ]
    assert len({_key(caller) for caller in callers}) == len(callers)


def test_a_proxy_of_a_model_is_the_same_person() -> None:
    class ProxiedUser(User):
        class Meta:
            app_label = "testapp"
            proxy = True

    assert _key(Impersonating(ProxiedUser(pk=7), User(pk=8))) == (
        _key(Impersonating(User(pk=7), User(pk=8)))
    )


@pytest.mark.parametrize(
    "user",
    [
        Impersonating(_Nameless(), User(pk=8)),
        Impersonating(User(pk=7), _Nameless()),
        ActingFor((_Nameless(), User(pk=8), User(pk=9))),
        ActingFor((User(pk=7), _Nameless(), User(pk=9))),
        ActingFor((User(pk=7), User(pk=8), _Nameless())),
    ],
    ids=["actor", "subject", "first-link", "middle-link", "last-link"],
)
def test_anyone_named_with_no_pk_is_refused(user: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="_Nameless"):
        _key(user)


def test_two_kinds_of_one_name_from_two_modules_do_not_share_a_key() -> None:
    crm, billing = (
        type("Client", (), {"__module__": module, "pk": 7})() for module in ("crm", "billing")
    )

    assert _key(ActingFor((User(pk=8), crm))) != _key(ActingFor((User(pk=8), billing)))
