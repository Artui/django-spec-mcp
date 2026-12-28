from __future__ import annotations

from contextvars import ContextVar, copy_context
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django_service_specs import Impersonating

from django_spec_mcp import InMemorySessionStore, MCPServer
from django_spec_mcp.auth import TokenInfo
from django_spec_mcp.auth.types.mcp_auth_backend import MCPAuthBackend
from tests.testapp.urlconf_for import urlconf_for
from tests.transport.conftest import initialize_body

_PAGE = Path(__file__).resolve().parents[2] / "docs" / "auth.md"
_RESOURCE = "https://example.test/mcp/"


def _run_fence(naming: str, namespace: dict[str, Any]) -> dict[str, Any]:
    """Execute the page's one fence that holds ``naming``."""
    fences = _PAGE.read_text().split("```python\n")[1:]
    (source,) = [f.split("```")[0] for f in fences if naming in f]
    exec(compile(source, str(_PAGE), "exec"), namespace)
    return namespace


def _worked_backend_class() -> type:
    return _run_fence("class BearerBackend", {})["BearerBackend"]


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


def _tenant_page() -> tuple[Any, Any]:
    """The page's ``TenantBackend``, built, and the variable it sets."""
    page = _run_fence("class TenantBackend", _run_fence("class BearerBackend", {}))
    info = TokenInfo(user=AnonymousUser(), audience=_RESOURCE, raw={"tenant": "acme"})
    backend = page["TenantBackend"](
        resource_url=_RESOURCE,
        authorization_server="https://idp.example.test",
        scopes_supported=[],
        verify=lambda raw: info if raw == "good" else None,
    )
    return backend, page["current_tenant"]


def _posts(backend: Any, *authorizations: str | None) -> list[int]:
    """The status of a POST for each header, all on this thread, as one WSGI worker serves them."""
    server = MCPServer(name="tenants", auth_backend=backend, session_store=InMemorySessionStore())
    answered: list[int] = []
    with override_settings(ROOT_URLCONF=urlconf_for(server, is_async=False)):
        for authorization in authorizations:
            headers = {} if authorization is None else {"Authorization": authorization}
            response = Client().post(
                "/mcp/", data=initialize_body(), content_type="application/json", headers=headers
            )
            answered.append(response.status_code)
    return answered


def test_the_tenant_example_clears_the_variable_when_no_token_verifies() -> None:
    backend, current_tenant = _tenant_page()

    def run() -> list[str | None]:
        seen = []
        for authorization in ("Bearer good", None):
            _posts(backend, authorization)
            seen.append(current_tenant.get())
        return seen

    assert copy_context().run(run) == ["acme", None]


def test_a_variable_set_in_authenticate_outlives_a_request_on_the_sync_view() -> None:
    """What the page warns of: a backend that sets it only for a token that verifies."""
    current: ContextVar[str | None] = ContextVar("current", default=None)

    class SetsOnly(_worked_backend_class()):
        def authenticate(self, request: Any) -> Any:
            info = super().authenticate(request)
            if info is not None:
                current.set("acme")
            return info

    info = TokenInfo(user=AnonymousUser(), audience=_RESOURCE)
    backend = SetsOnly(
        resource_url=_RESOURCE,
        authorization_server="https://idp.example.test",
        scopes_supported=[],
        verify=lambda raw: info if raw == "good" else None,
    )

    def run() -> tuple[list[int], str | None]:
        return _posts(backend, "Bearer good", None), current.get()

    assert copy_context().run(run) == ([200, 401], "acme")


def _two_people(claims: dict[str, Any]) -> Any:
    """Run the page's ``token_info`` fence on ``claims``."""
    return _run_fence("def token_info", {})["token_info"](claims)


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
