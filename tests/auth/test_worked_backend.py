from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory
from django.urls import reverse
from django_service_specs import Impersonating

from django_spec_mcp.auth import TokenInfo
from django_spec_mcp.auth.types.mcp_auth_backend import MCPAuthBackend

_PAGE = Path(__file__).resolve().parents[2] / "docs" / "auth.md"
_RESOURCE = "https://example.test/mcp/"


def _worked_backend_class() -> type:
    """Execute the page's fence that defines ``BearerBackend``."""
    fences = _PAGE.read_text().split("```python\n")[1:]
    (source,) = [f.split("```")[0] for f in fences if "class BearerBackend" in f]
    namespace: dict[str, Any] = {}
    exec(compile(source, str(_PAGE), "exec"), namespace)
    return namespace["BearerBackend"]


def _backend(audience: str | list[str] | None) -> Any:
    info = TokenInfo(user=AnonymousUser(), scopes=("orders:read",), audience=audience)
    return _worked_backend_class()(
        resource_url=_RESOURCE,
        authorization_server="https://idp.example.test",
        scopes_supported=["orders:read"],
        verify=lambda raw: info if raw == "good" else None,
    )


def _request(authorization: str | None) -> Any:
    extra = {} if authorization is None else {"HTTP_AUTHORIZATION": authorization}
    return RequestFactory().get("/mcp/", **extra)


def test_the_worked_backend_satisfies_the_protocol() -> None:
    assert isinstance(_backend(_RESOURCE), MCPAuthBackend)


def test_a_token_bound_to_this_server_authenticates() -> None:
    info = _backend(_RESOURCE).authenticate(_request("Bearer good"))

    assert info is not None
    assert info.audience == _RESOURCE
    assert info.scopes == ("orders:read",)


def test_a_token_bound_to_another_resource_is_refused() -> None:
    """It verifies, and the audience comparison is what still turns it away."""
    backend = _backend("https://example.test/mcp-admin/")

    assert backend.authenticate(_request("Bearer good")) is None


def test_a_token_bound_to_no_resource_is_refused() -> None:
    assert _backend(None).authenticate(_request("Bearer good")) is None


def test_a_token_naming_several_resources_authenticates_when_this_server_is_one() -> None:
    """The verifier hands the token's list on as it is, as django-oauth-toolkit stores it."""
    audience = ["https://example.test/other/", _RESOURCE]

    info = _backend(audience).authenticate(_request("Bearer good"))

    assert info is not None
    assert info.audience == audience


def test_a_token_naming_an_empty_list_of_resources_is_refused() -> None:
    assert _backend([]).authenticate(_request("Bearer good")) is None


@pytest.mark.parametrize("header", [None, "", "Bearer", "Basic good", "Bearer bad"])
def test_a_request_without_a_verifying_bearer_token_is_refused(header: str | None) -> None:
    assert _backend(_RESOURCE).authenticate(_request(header)) is None


def test_the_challenge_points_at_the_route_the_server_mounts_its_metadata_on() -> None:
    """Derived from the resource URL, and equal to what ``reverse`` answers at the mount."""
    pointer = "https://example.test" + reverse("mcp:protected-resource-metadata")

    assert (
        _backend(_RESOURCE).www_authenticate_challenge(
            scopes=["orders:read"], error="invalid_token"
        )
        == f'Bearer realm="mcp", resource_metadata="{pointer}", '
        'error="invalid_token", scope="orders:read"'
    )


def test_the_metadata_names_the_resource_and_its_authorization_server() -> None:
    assert _backend(_RESOURCE).protected_resource_metadata().to_dict() == {
        "resource": _RESOURCE,
        "authorization_servers": ["https://idp.example.test"],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["orders:read"],
    }


def _two_people(claims: dict[str, Any]) -> Any:
    """Run the page's ``token_info`` fence on ``claims``."""
    fences = _PAGE.read_text().split("```python\n")[1:]
    (source,) = [f.split("```")[0] for f in fences if "def token_info" in f]
    namespace: dict[str, Any] = {}
    exec(compile(source, str(_PAGE), "exec"), namespace)
    return namespace["token_info"](claims)


@pytest.mark.django_db
def test_the_two_people_example_names_both() -> None:
    staff, customer = (User.objects.create(username=name) for name in ("staff", "customer"))

    info = _two_people({"sub": customer.pk, "act": {"sub": staff.pk}})

    assert info.user == Impersonating(actor=staff, subject=customer)


@pytest.mark.django_db
@pytest.mark.parametrize("gone", ["sub", "act"])
def test_the_two_people_example_refuses_a_token_naming_a_deleted_user(gone: str) -> None:
    kept = User.objects.create(username="kept").pk
    claims = {"sub": kept, "act": {"sub": kept}}
    claims[gone] = 0 if gone == "sub" else {"sub": 0}

    assert _two_people(claims) is None
