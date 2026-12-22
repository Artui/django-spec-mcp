from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser, User
from django.http import HttpRequest
from django_service_specs import ActingFor, Impersonating

from django_spec_mcp.auth.rate_limits.utils import default_key
from django_spec_mcp.auth.types.token_info import TokenInfo

STAFF = User(pk=7)
CUSTOMER = User(pk=8)


def _bucket(user: Any) -> str:
    request = HttpRequest()
    request.META["REMOTE_ADDR"] = "10.0.0.1"
    return default_key(request, TokenInfo(user=user))


def test_a_plain_caller_keeps_its_bucket() -> None:
    assert _bucket(STAFF) == "u:7"
    assert _bucket(AnonymousUser()) == "ip:10.0.0.1"


def test_a_caller_naming_two_people_has_a_bucket_of_its_own() -> None:
    """Neither the address's, which anonymous callers spend, nor either person's."""
    callers = [
        STAFF,
        CUSTOMER,
        AnonymousUser(),
        Impersonating(STAFF, CUSTOMER),
        ActingFor((STAFF, CUSTOMER)),
    ]
    assert len({_bucket(caller) for caller in callers}) == len(callers)
