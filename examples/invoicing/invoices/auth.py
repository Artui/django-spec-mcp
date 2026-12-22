from __future__ import annotations

from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest

from django_spec_mcp.auth import TokenInfo, bearer_challenge
from django_spec_mcp.auth.types.protected_resource_metadata import ProtectedResourceMetadata

# Where ``manage.py runserver`` serves the mount, which is what a client is
# told this resource is.
RESOURCE_URL = "http://localhost:8000/mcp/"

# What a caller holding it may see of the money: ``invoices/mcp.py`` turns it into
# the one entry the filters, the tool gate and the result cut read.
AMOUNTS_SCOPE = "invoices:amounts"

# The demo's whole "authorization server": token to the scopes it carries.
# ``invoices:email`` is what the ``compose_invoice_email`` prompt asks for, so
# the clerk may render it and the intern is refused with a 403 naming it.
DEMO_TOKENS: dict[str, tuple[str, ...]] = {
    "demo-clerk": ("invoices:email", AMOUNTS_SCOPE),
    "demo-intern": (),
}


class DemoTokenBackend:
    """Authenticates the two demo tokens and nothing else; never deploy it."""

    def authenticate(self, request: HttpRequest) -> TokenInfo | None:
        scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or raw not in DEMO_TOKENS:
            return None
        # No user is resolved: every spec is ``Unrestricted()``, so only scopes decide.
        return TokenInfo(
            user=AnonymousUser(), scopes=DEMO_TOKENS[raw], audience=RESOURCE_URL, raw=raw
        )

    def protected_resource_metadata(self) -> ProtectedResourceMetadata:
        # No authorization server issues these tokens, so none is named.
        return ProtectedResourceMetadata(
            resource=RESOURCE_URL,
            authorization_servers=[],
            scopes_supported=["invoices:email", AMOUNTS_SCOPE],
        )

    def www_authenticate_challenge(
        self, *, scopes: list[str] | None = None, error: str | None = None
    ) -> str:
        # The server mounts the metadata view under its own URL.
        return bearer_challenge(
            resource_metadata_url=f"{RESOURCE_URL}.well-known/oauth-protected-resource",
            scopes=scopes,
            error=error,
        )
