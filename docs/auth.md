# Authentication

`django-spec-mcp` is a **resource server**: it validates bearer tokens
that someone else issued. The library does not implement a token issuer (that's
the job of an Authorization Server / IDP), and it does not verify a token for
you: how a token is verified depends on the authorization server a project
runs, so that backend is the project's to write. What ships is the seam: the
`MCPAuthBackend` protocol, the `bearer_challenge` helper that builds the 401
challenge, the exact audience comparison, the RFC 9728 metadata view clients use
to discover your authorization server, and `AllowAnyBackend` for development.

## The pieces

| Surface | Protocol | Default |
| --- | --- | --- |
| `MCPAuthBackend` | Authenticate request → `TokenInfo`, build `WWW-Authenticate`, supply PRM payload | **none**: `auth_backend=` is required to mount, and `urls` / `async_urls` refuse without one |
| The spec's `permissions` | Kernel `PermissionCheck`s guarding a tool or resource | required: a spec with none is refused at registration |
| `scopes=` | OAuth scopes a binding's caller must carry | `None` (no scope gate) |
| `permissions=` on a prompt or view | Kernel `PermissionCheck`s, each handed the binding as the spec | `None` (no checks; `[]` is refused, as on a spec); a prompt with neither these nor `scopes=` is refused |
| `.well-known/oauth-protected-resource` under the mount, and `server.well_known_urls()` at the origin | RFC 9728 metadata | served from backend's `protected_resource_metadata()`; the origin's route only when the root URLconf adds it |

The transport flow on every request:

1. Validate `Origin`, `MCP-Protocol-Version`, `MCP-Session-Id` (where required).
2. `backend.authenticate(request)` → `TokenInfo | None`. `None`, the answer
   for a caller the backend cannot authenticate, → 401 with the challenge from
   `backend.www_authenticate_challenge(error=...)`: `error="invalid_token"`
   when the request sent an `Authorization` header, `error=None` when it sent
   none (RFC 6750 3.1: a request with no credentials gets no error code). A backend that raises instead is
   not answered as MCP: a `PermissionDenied` or `Http404` renders as Django's
   own HTML 403 or 404, and anything else is a 500. From here on
   `request.user` and `request.auser()` are the token's principal.
3. The binding's scope gate and its spec's permissions are asked; a denial →
   403. A missing scope is named in the challenge; any other denial sends none,
   or is a `permission_denied` result on a tool that
   [answers denials as tool errors](#denial-as-a-tool-error).
4. Handler dispatched.

## `AllowAnyBackend` (dev only)

Authenticates every request as anonymous. The metadata payload is intentionally
minimal and includes a `_warning`. Don't ship this to production.

Pass it when you build the server:

```python
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend

server = MCPServer(name="dev", auth_backend=AllowAnyBackend())
```

## Writing your own backend

A mounted server has no default backend. Every request to its endpoint reaches
`authenticate()`, and a package default would either verify against an
authorization server you may not run or answer every caller, so
`server.urls` and `server.async_urls` raise `ImproperlyConfigured` when
`auth_backend=` was not given. A server used purely in process (`call_tool`,
`list_tools`) never authenticates and needs no backend.

A backend implements `MCPAuthBackend`:

| Method | Answers |
| --- | --- |
| `authenticate(request)` | A `TokenInfo` for a request carrying a valid token, `None` for one that does not (the transport answers 401) |
| `protected_resource_metadata()` | The RFC 9728 document served at `.well-known/oauth-protected-resource` under the mount and, through `well_known_urls()`, at the origin: the resource's URL and the authorization servers that issue tokens for it |
| `www_authenticate_challenge(scopes=, error=)` | The `WWW-Authenticate` value of a 401 or an insufficient-scope 403. A 401 passes `error="invalid_token"` when the request sent an `Authorization` header and `error=None` when it did not; a 403 passes `error="insufficient_scope"` with the scopes |

This one verifies tokens with a function the project supplies (a JWKS check, an
introspection call, a database lookup) and binds each token to this server's
URL:

```python
from django.http import HttpRequest

from django_spec_mcp.auth import TokenInfo, bearer_challenge
from django_spec_mcp.auth.audience_matches import audience_matches
from django_spec_mcp.auth.types.protected_resource_metadata import ProtectedResourceMetadata


class BearerBackend:
    """Verifies tokens an outside authorization server issued for this server."""

    def __init__(self, *, resource_url, authorization_server, scopes_supported, verify):
        self._resource_url = resource_url
        self._authorization_server = authorization_server
        self._scopes_supported = scopes_supported
        self._verify = verify  # raw token -> TokenInfo, or None when it does not verify

    def authenticate(self, request: HttpRequest) -> TokenInfo | None:
        scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not raw:
            return None
        info = self._verify(raw)
        # The audience MUST: a token issued for another resource on the same
        # authorization server verifies fine and must still be refused here.
        # ``info.audience`` is the token's as it carries it, one URL or a list.
        if info is None or not audience_matches(info.audience, self._resource_url):
            return None
        return info

    def protected_resource_metadata(self) -> ProtectedResourceMetadata:
        return ProtectedResourceMetadata(
            resource=self._resource_url,
            authorization_servers=[self._authorization_server],
            scopes_supported=list(self._scopes_supported),
        )

    def www_authenticate_challenge(self, *, scopes=None, error=None) -> str:
        # The server mounts its metadata view under its own URL, so the pointer
        # a client follows to find the authorization server is derived from it.
        return bearer_challenge(
            resource_metadata_url=(
                f"{self._resource_url.rstrip('/')}/.well-known/oauth-protected-resource"
            ),
            scopes=scopes,
            error=error,
        )
```

```python
from django_spec_mcp import MCPServer

server = MCPServer(
    name="internal-mcp",
    auth_backend=BearerBackend(
        resource_url="https://example.com/internal/mcp/",
        authorization_server="https://idp.example.com",
        scopes_supported=["invoices:read", "invoices:write"],
        verify=verify_access_token,
    ),
)
```

`bearer_challenge(resource_metadata_url=, scopes=, error=)` is where the header
is formatted, once: the realm, then `resource_metadata`, `error` and `scope` in
the order a client reads them. `resource_metadata_url` has no default on
purpose. It is the URL a client follows to find your authorization server, and a
challenge without it leaves the client no way to start the flow, with no error
on either side. Pass the URL the server's `protected-resource-metadata` route
answers at (`https://example.com/internal/mcp/.well-known/oauth-protected-resource`
for a server whose resource URL is `https://example.com/internal/mcp/`), or
`None` when the backend publishes no metadata.

The token's `user` decides who owns each session and task. An authenticated user
with a primary key becomes the principal `user:<pk>`. An authenticated user with no
`pk` is refused with `ImproperlyConfigured`, because every such caller would
otherwise share one principal and could present the others' session ids and read
their task results. A `None` user, or one that reports `is_authenticated` as false,
maps to the shared `"anonymous"` principal, so return `AnonymousUser` only for a
caller who is genuinely unauthenticated.

### Acting once the caller is known { #acting-once-the-caller-is-known }

A project that needs a context variable set for the caller, a tenant for its database
router say, can wrap `authenticate()`. Set the variable on **every** call, also when there
is no token:

```python
from contextvars import ContextVar

current_tenant: ContextVar[str | None] = ContextVar("current_tenant", default=None)


class TenantBackend(BearerBackend):
    def authenticate(self, request: HttpRequest) -> TokenInfo | None:
        info = super().authenticate(request)
        current_tenant.set((info.raw or {}).get("tenant") if info is not None else None)
        return info
```

On the sync view under WSGI the variable stays set after the request: the worker thread
serves the next one in the same context. A backend that sets it only when a token verifies leaves the
last caller's tenant to a request whose token does not, and to whatever else that thread
runs. A task's worker never calls `authenticate()`, so the variable is not set there.

Data about the caller that a check, a filter set or a Validator reads belongs in
[`call_context_base=`](concepts.md#call-context-base) instead. It is asked once per request
and its answer ends with the request, so there is nothing to clear.

### A token that names two people { #a-token-that-names-two-people }

`TokenInfo.user` may be one of the kernel's two principals that name several people:

| | `Impersonating(actor=staff, subject=customer)` | `ActingFor((staff, customer))` |
| --- | --- | --- |
| Means | the staff member is logged in as the customer | the staff member acts for the customer |
| Allowed to run | what the customer may, once the project's policy admits the pair | what every one of them may |
| `user` in a spec, a prompt, a view or a completion | the customer | the whole chain |
| `request.user` and `request.auser()` | the customer | the whole chain, so code that expects one user fails rather than answer for the wrong one |
| `impersonator`, for code that names it | the staff member | `None` |

A token says who is behind it in the `act` claim of
[RFC 8693](https://www.rfc-editor.org/rfc/rfc8693#section-4.1): `sub` is whom the token
is for, and `act.sub` is who is really using it. A backend that verifies such a token
reads both and decides which of the two it means. This package issues no such token and
ships no token exchange:

```python
from django.contrib.auth import get_user_model
from django_service_specs import Impersonating

from django_spec_mcp.auth import TokenInfo


def token_info(claims) -> TokenInfo | None:
    """What ``verify`` answers for the claims of a token it has verified."""
    users = get_user_model().objects
    user = users.filter(pk=claims["sub"]).first()
    if user is None:
        return None
    if "act" in claims:
        actor = users.filter(pk=claims["act"]["sub"]).first()
        if actor is None:
            return None
        user = Impersonating(actor=actor, subject=user)
    return TokenInfo(
        user=user,
        scopes=tuple(claims.get("scope", "").split()),
        audience=claims.get("aud"),
        raw=claims,
    )
```

An actor may have an `act` claim of its own. RFC 8693 keeps those for the record, so do
not read them as people who may act: only the outermost one is the current actor.

**An impersonation is refused until the project says who may.** The kernel's setting
`SERVICE_SPECS_IMPERSONATION_POLICY` names a function taking `(actor, subject)`. Every
request asks it as soon as the backend answers, before the subject is on the request and
before any `call_context_base=` or `tool_gate=` runs. A token it refuses, or one whose
actor or subject is deactivated, is answered `-32006` "Insufficient permission" with HTTP
403 whatever the method, `initialize` and the listings included, with a warning in the
log. The call then asks it again, as the kernel does on every call, so it is asked
several times a request: keep it cheap. A spec declaring `allow_impersonation=False`
refuses an impersonated call that the policy admits.

In process, `call_tool` raises that refusal, `acall_tool`, `aread_resource`, `list_tools`
and `alist_tools` return the `-32006`, and `unavailable_tools` answers `{}`.

**What the caller stores belongs to the pair or the chain.** A session, a task, a watched
task and a pending question are owned by all the people together, in order, so the actor's
own token and the subject's own token are both answered as for an unknown id. Everyone
named needs a `pk`, as a plain user does. The rate limits that ship give a pair or a chain
a bucket of its own.

**A right withdrawn** stops the next request, and a queued task when its worker reaches
it: the task ends `failed`. A stream that is already open is not asked again, and closes
at `SUBSCRIPTION_MAX_SECONDS` or `SSE_STREAM_MAX_SECONDS`, as it does for a plain user
whose access is revoked. A call that is already running finishes.

A task looks its people up again in `AUTH_USER_MODEL`. When one of them is not a user, an
API client in a chain say, the call is refused with `ImproperlyConfigured` before a task
is created.

**Upgrade every worker before a backend starts answering a pair or a chain.** A 0.24.0
worker handed such a task fails to look the person up, or, where the user model has a
character `pk`, runs it as anonymous with the scopes of the pair's token.

### Where a client finds the metadata

A client looks for the RFC 9728 document in two places, in this order:

1. **The challenge's pointer.** A 401's `WWW-Authenticate` carries
   `resource_metadata`, the URL the backend passed to `bearer_challenge`. The
   route `server.urls` mounts answers it, under the mount:
   `/internal/mcp/.well-known/oauth-protected-resource`.
2. **The well-known location.** When a challenge carries no pointer, the MCP
   authorization spec has the client build the URL RFC 9728 3.1 defines: the
   server's origin, then `/.well-known/oauth-protected-resource`, then the
   resource's path. For `https://example.com/internal/mcp/` that is
   `/.well-known/oauth-protected-resource/internal/mcp/`.

The mount's own route cannot answer the second, because everything
`server.urls` mounts sits under the mount's prefix, and the well-known location
starts at the origin. `server.well_known_urls()` returns the patterns for it,
which go in the **root** URLconf, beside the mount:

```python
urlpatterns = [
    path("internal/mcp/", server.urls),
    *server.well_known_urls(),
]
```

Its route is built from the `resource` the backend's
`protected_resource_metadata()` names, not from the mount's prefix. A client
uses the document only when its `resource` is the identifier it built the URL
from (RFC 9728 3.3), so the location and the document agree by construction.
The resource URL is the server's public URL, so it is where the server is
mounted, and the challenge's pointer is built from it too. The route is built
from the resource's path percent-decoded, as Django resolves it, so
`https://example.com/caf%C3%A9/mcp/` answers at the encoded URL a client sends;
a path holding `<` or `>` (raw or encoded) is refused by name, since Django
would read it as a path converter, and so is one holding `$` (raw or encoded),
which `path()` matches literally but Django's URL check flags as a leftover
regex anchor when a route ends in one, and so is a path whose percent-encoding is
not valid UTF-8 (`%FF`), which no request could match. A resource whose path ends in a slash
answers with and without it (`/.well-known/oauth-protected-resource/internal/mcp/`
and `.../internal/mcp`), because the TypeScript SDK strips that slash when it
builds the URL, and a project without `CommonMiddleware` has no `APPEND_SLASH`
redirect to forgive it. A server
with no backend is refused, as mounting is, and so is a backend whose
`resource` is not an absolute `http(s)` URL: `AllowAnyBackend` publishes none,
so a development server has no document to place there. The percent-decoding
turns `%2F` into `/`, as Django's `path_info` does, so
`https://example.com/a%2Fb/mcp/` is routed at `.well-known/oauth-protected-resource/a/b/mcp/`;
front servers differ on `%2F` (some reject it, some keep it encoded), so a
resource path holding one is fragile. The patterns are unnamed, so several
servers' patterns sit in one root URLconf without colliding by name, but a
route is a route: two servers whose resources differ only by a trailing slash
(`https://example.com/mcp/` mounted first, `https://example.com/mcp` second)
share the slash-stripped route, the first one in the URLconf answers it, and
the second server's client must discard that document (RFC 9728 3.3: its
`resource` is not the identifier the URL was built from). Give two servers
distinct paths. A project served under a path prefix (`SCRIPT_NAME`) has its
well-known location outside Django's reach, at the origin's root, and routes it
at the front server instead.

Mounting is where a backend becomes load-bearing, so a backend may check itself
there: one that implements `check_configuration()` (the `SelfChecking`
protocol) is asked when `server.urls`, `server.async_urls` or
`server.well_known_urls()` is read, before anything else reads the backend, and
raising `ImproperlyConfigured` from it surfaces while the URLconf is imported,
which `manage.py check` reaches, rather than as a 500 on the first request. A
backend that needs no setup implements nothing and is left alone.

!!! note "`name` and `version` belong on the server"
    `SERVER_INFO["name"]` / `["version"]` are the **fallback** for a server
    built without `name=` / `version=`. Prefer the constructor — it is the only
    way to give two servers in one project distinct identities:

    ```python
    MCPServer(name="internal", version="2.0.0", url_namespace="internal-mcp")
    ```

## Who may call a tool

A tool or resource is guarded by its spec's `permissions`: a list of kernel
[`PermissionCheck`][django_service_specs.PermissionCheck] instances, the same
checks every other transport on the kernel asks. Each is asked through the
kernel's `dispatch` of the principal the backend resolved, `TokenInfo.user`,
before any rate limit is charged, the target is looked up or the service runs.

Registering a spec that declares no `permissions` at all is **refused**:
`ImproperlyConfigured` at registration. `[Unrestricted()]` is the honest choice
for an operation open to every caller, because it says so out loud. Set
`SPEC_MCP["REQUIRE_TOOL_PERMISSIONS"] = False` to downgrade the refusal to an
`UnguardedToolWarning`; a spec declaring `permissions=None` then runs each call
under a kernel `Grant` built for that spec and that caller, so it is called
with no permission check. A `scopes=` gate does not count as a guard either
way. See [Kernel specs](concepts.md#kernel-specs).

A check is a subclass with a `has_permission(principal, spec)` method. A Django
permission is a few lines:

```python
from django_service_specs import PermissionCheck, ServiceSpec


class HasDjangoPerm(PermissionCheck):
    def __init__(self, codename: str) -> None:
        self.codename = codename

    def has_permission(self, principal, spec) -> bool:
        return principal.has_perm(self.codename)


server.register_tool(
    ServiceSpec(service=refund_invoice, permissions=[HasDjangoPerm("invoices.refund_invoice")]),
    name="invoices.refund",
    description="Refund an invoice.",
    scopes=("invoices:write",),
)
```

A check refusing the caller is answered `-32006` "Insufficient permission"
with HTTP 403 and no `WWW-Authenticate`: a challenge asks the client for a scope,
and no scope it could obtain would change the answer. A tool can answer it as a
result instead, below.

**A check that depends on the token** rather than the user, a claim say, asks
for the call's context by declaring a keyword `call_context`. Over HTTP its
`"request"` is the Django `HttpRequest`, carrying the backend's `TokenInfo` as
`request.mcp_token`; `request.user` and `request.auser()` are the token's
principal from authentication on, whatever the session cookie names. An
in-process `call_tool` or `acall_tool` is not over HTTP: its `"request"` may be
`None`, or a request whose `mcp_token`, when it has one, carries the `scopes=`
the call passed and `raw=None`. So a check reading the token decides for itself
what an in-process call means, and never tells one apart by `request is None`:

```python
from django_service_specs import PermissionCheck


class HasClaim(PermissionCheck):
    def __init__(self, claim: str) -> None:
        self.claim = claim

    def has_permission(self, principal, spec, *, call_context) -> bool:
        request = call_context.get("request")
        token = getattr(request, "mcp_token", None)
        return token is not None and self.claim in (token.raw or {})
```

What the project works out about the caller beyond the token, a role it looks up say,
is computed once per request in [`call_context_base=`](concepts.md#call-context-base)
and read as an entry of the same `call_context`, by a check, a filter set or a Validator
alike. A check reads it with `.get` and refuses when it is missing.

A check may ask for the call's `arguments` the same way, and for a registered
pool seed by its name, handed the value the run receives. A check is **synchronous**: one declaring an `async def`
method is refused with `ImproperlyConfigured` when the spec is built, because an
un-awaited coroutine is truthy and would allow every call.

### The scope gate

`scopes=` on `register_tool`, `register_resource`, `register_prompt` and
`register_ui_resource` names the OAuth scopes the caller's token must carry, every one of them. A bare string is one scope:
`scopes="invoices:write"`. A token missing one is answered `-32006` with HTTP
403, every declared scope in `data.requiredScopes`, and a challenge carrying
`error="insufficient_scope"` and the scopes, so the client knows what to ask
for. `scopes=()` is refused, since it would read as a gate and admit every
caller.

The scope gate is a transport check, beside the spec's permissions rather than
in place of them: on a tool or resource it never satisfies
`REQUIRE_TOOL_PERMISSIONS`, which reads the spec's own `permissions`. A prompt
has no spec, so there either guard counts.

### A denial as a tool error { #denial-as-a-tool-error }

A `-32006` ends the attempt: a client reads it as a protocol fault, and its model never
learns why. A project whose model should tell its user why, and carry on with something
else, turns on `SPEC_MCP["DENIALS_AS_TOOL_ERRORS"]` (or `build_mcp_config(
denials_as_tool_errors=True)` for one server), or passes `denials_as_tool_errors=True` to
`register_tool` for one tool. The tool's own word wins either way: `False` keeps a tool on
`-32006` on a server that turned it on, and the keyword is taken from `register_tools`'
`overrides=` too.

On such a tool, every refusal after the scope gate is answered with HTTP 200 and an
`isError` result:

```json
{"error": {"type": "permission_denied", "message": "Writes are off for this group."}}
```

That covers the spec's checks at any stage (the class-level check, the target, the
scope), its grant and seeds, a `PermissionDenied` or `NotPermitted` its
[`ContextArguments.build`](concepts.md#context-arguments) raises, its preconditions, and
Django's `PermissionDenied` raised anywhere in the call. It holds on a plain call, a
streamed one, a retry carrying answers, and a call refused at its admission as a task, where
no task is created. An answer sent to `tasks/update` is judged the same way: a refusal it
leads to completes the task with this result. A refusal made at the call's admission (a
class-level check, `build`, a grant or a seed) is not charged to the rate limit; one made
while the call runs (a target check, a precondition, a raised denial) is charged once, as it
was before.
`call_tool` and `acall_tool` return the same result; with the option off, `call_tool`
raises the refusal and `acall_tool` returns the `-32006` error, as before.

The message is the refusal's own: a check's `message`, the text a `NotPermitted` or a
`PermissionDenied` was raised with, the kernel's default sentence for a `NotPermitted`
raised with none; an empty one is `"Insufficient permission"`. **The project chooses
what a message reveals.** `-32006` carries none of it; this result hands it to the caller
and its model. A row that does not exist is still the tool's `not_found` result, so the
answer tells no more about whether a row exists than `-32006` does. But a target check is
asked only of a row that was found, so its message reaches a caller who may not read that
row: a project that cares keeps target checks' messages generic, and the same goes for a
precondition or a raised denial whose text is computed from the row.

What stays `-32006`: a token missing a declared scope (with its `insufficient_scope`
challenge, since the client can act on it), a deactivated principal, an
[impersonation](#a-token-that-names-two-people) the project's policy refuses, and a resource read,
a prompt or a completion, which have no `isError` result. `exception_map=` still cannot
answer a denial: only this option reshapes one.

### Prompts and interactive views

A prompt and an interactive view are not specs, so they are gated where they
are registered: `register_prompt` and `register_ui_resource` take
`permissions=[...]`, a list of the same kernel `PermissionCheck`s a spec
declares, and `scopes=`, the scope gate above. The scope gate is asked first,
then a deactivated caller is refused, then each check in order, the first
refusal ending it. A check is asked `has_permission(principal, binding)`:
`principal` is the token's user, an `AnonymousUser` when it has none, and
`binding` is the prompt's or view's binding standing where a spec would, so a
check can read its `name`. For a token that
[names two people](#a-token-that-names-two-people), an `ActingFor` is asked about link by
link and the first refusal refuses it, and an `Impersonating` is asked about its subject,
after the policy.

```python
from django_service_specs import PermissionCheck


class IsStaff(PermissionCheck):
    message = "Staff only."

    def has_permission(self, principal, spec) -> bool:
        return bool(principal.is_staff)


server.register_prompt(
    name="summarise-ledger",
    render=render_summary,
    permissions=[IsStaff()],
    scopes="ledger:read",
)
```

The same judgement answers `prompts/get`, `resources/read`,
`completion/complete` and a subscription. With `FILTER_LISTINGS_BY_PERMISSIONS`
on, it answers `prompts/list` and `resources/list` too, so a caller is never
shown a prompt or view it would then be refused; with the setting off, the
default, the listings show every prompt and view. In a filtered listing a check
that raises hides its own prompt or view and no other, as a spec's check that
cannot decide without a call's arguments hides only its tool; an
`ImproperlyConfigured` still fails the listing, as it fails the call.

Registration holds the list to the kernel's rule for a spec's `permissions`,
through the kernel's own `check_permissions`: a bare string or anything else
that is not a sequence, a check class rather than an instance, an object that
is not a `PermissionCheck`, a check with an `async def` method, whose answer
would be a truthy coroutine nothing awaits, and an empty list, which reads as a
gate and admits everyone, are each refused. Leave `permissions=` out for no
checks, or declare `[Unrestricted()]`. A check that answers a coroutine anyway
at call time is refused there by the kernel's `sync_answer`. Only the
principal and the binding are passed, and `impersonator` to a check that names it: the keywords a spec's check may opt into,
such as `arguments` or `call_context`, are the kernel's to offer at dispatch,
so a check that requires one cannot gate a prompt.

A prompt with neither `permissions=` nor `scopes=` is refused like a tool. Interactive
**views** (`register_ui_resource`) are the one exemption, and a deliberate
one — a view is a template rendered with no context, a literal document, or a
zero-argument callable, none of which can read the caller's data.

That third source is caller-blind **because registration enforces it**: a
`render=` declaring any fillable parameter is refused, since the read path
resolves every binding's callable against a pool carrying `request` and
`user`. Without that refusal the exemption would be unsound for one of its
three cases — a caller-aware view registered unguarded, served into a document
hosts may cache across callers. If you want a view whose content depends on
who is asking, you want `register_resource`, where the declaration check
applies.

### Object-level permissions

A check's `has_object_permission(principal, spec, target)` runs against the
row the dispatch resolved: the target of a retrieve, or the instance an update
acts on. It allows by default, because most checks are class-level only.
`has_scope_permission(principal, spec, scope)` is the same question for a call
that resolves no single row: the set a bulk call acts on or a collection
reads, and `None` for a create. A kernel spec's checks are asked once on a
plain call and on a streamed one alike, when its arguments pass the kernel's
argument check: a streamed call is asked once, in its pre-flight, and runs under
that answer. A retry carrying answers is asked once too, on the arguments with the
answers merged in.

A resource read runs the same `dispatch`, so its spec's checks see the row the
URI names. `completion/complete` on a resource template names the template
rather than a URI, so the spec's checks are asked on no arguments, and a check
scoping by a URI variable refuses the completion, whether it answers no on the
missing arguments or raises on them. So does a check reading the context that the
spec's [`context_arguments`](concepts.md#context-arguments) build.

### Tools a caller may not know of

A refused call answers `-32006`, or a `permission_denied` result, which says the tool is there. Where its name is already
too much, the server's [`tool_gate=`](concepts.md#tool-gate) takes the tool out of every
listing for that caller and answers a call of it as an unknown name, before any check here
is asked.

### Field-level access

A check admits a call or refuses it. When two admitted callers may read different fields
of the same row, the server's [`result_cut=`](concepts.md#result-cut) takes out what this
one may not, on every tool route and on a spec's `resources/read`.

### Filtering listings by permissions

By default `tools/list`, `resources/list`, `resources/templates/list`,
and `prompts/list` return every registered binding regardless of whether
the current caller's permissions would let it invoke one. (A tool that an
operation-scope affordance refuses right now is the exception: `tools/list`
leaves it out either way, because that condition cannot depend on the
call's arguments — see
[Concepts](concepts.md#a-tool-that-cannot-run-now-is-not-listed).) Set
`SPEC_MCP["FILTER_LISTINGS_BY_PERMISSIONS"] = True` to drop
bindings whose permissions deny the caller before paginating.

This is **binding-level** gating. A binding's `scopes=` gate is evaluated
against the caller's token, and a prompt's or view's checks against its
principal, as a `prompts/get` or `resources/read` asks them. A tool or
resource is judged by its spec's own checks as well, asked through the
kernel's `authorize` with no arguments, because a listing has none; a create,
a service spec with no instance or collection selector, is also asked each
check's `has_scope_permission` of `None`, as every call to it is. Both
questions get the caller's principal, the server's pool seeds and a
`call_context` whose request carries the token, as a call does. A caller the
checks refuse is not shown the binding, and neither is a deactivated caller. A
spec declaring `permissions=None` is listed only where its call is granted, as
`register_tool` grants it with `REQUIRE_TOOL_PERMISSIONS` off.

A spec's check whose decision depends on the call arguments cannot answer at list time
and will conservatively deny: when asking it raises, that binding alone is
hidden and the rest of the listing is unaffected. Mark such a binding with
`always_listed=True` to keep it visible as a discovery aid; the check still
gates the actual invocation, and a server's
[`tool_gate=`](concepts.md#tool-gate) still hides it.

On a spec with [`context_arguments`](concepts.md#context-arguments), a check naming the
view, the request, `call_context` or a seed is such a check, because it is asked under the
context those arguments build. Its tool is hidden from everyone, and a call that names the
scope is still judged and may run. A call that leaves the scope out gets the
missing-argument error, not a denial, and so does one whose check names `arguments` and
cannot answer without them. A check naming none of these refuses the callers it refuses,
whatever was sent. `AllOf`, `AnyOf` and `NoneOf` count as one check, so a check that should
refuse a caller whatever was sent belongs beside the others in `permissions`, not inside
one of those.

An `ImproperlyConfigured` raised by a check is not a refusal: it is raised and fails the
listing, because the call raises it too.

## Audience binding (RFC 8707)

The audience check is **the backend's job**, because only the backend knows where
the audience lives (a JWT `aud` claim, an introspection response, a column on the
token row). `TokenInfo.audience` carries it out, and `audience_matches` is the
comparison, as the worked backend above calls it:

- A token may name **several** resources. A JWT's `aud` may be an array
  (RFC 7519 4.1.3), and django-oauth-toolkit stores `AccessToken.resource` as a
  list. `TokenInfo.audience` takes one URL or a sequence of them, so a backend
  hands the token's on as it is (`TokenInfo(audience=token.resource, ...)`),
  and `audience_matches` is true when `expected` is one of them.
- Each comparison is exact equality. Token audiences are URLs, not patterns,
  and a prefix or substring match is unsafe: a token bound to `…/mcp` would
  otherwise satisfy a server expecting `…/mcp-admin`.
- A token that carries **no** audience, `None` or an empty list, is rejected
  when an `expected` URL is given, which is the point of configuring one.
- `expected=None` disables the check, for a deployment whose gateway already
  binds the token upstream.

!!! danger "The MCP spec makes this a MUST"
    `2026-07-28` says a resource server **MUST** validate that access tokens were
    issued specifically for it. A backend that only verifies a signature leaves a
    conformance gap, and the failure mode is cross-resource token replay: a token
    minted for a different resource on the same authorization server is accepted
    here. Before you require it, check that the clients you serve send RFC 8707's
    `resource` parameter on the authorize and token requests, because a token that
    carries none is rejected.

**A verifier's own audience rule may be looser than the MUST.**
django-oauth-toolkit 3.4 is one: `AccessToken.allows_audience` treats a token
whose `resource` list is empty as unrestricted, allowed for any audience, and
the default `RESOURCE_SERVER_TOKEN_RESOURCE_VALIDATOR`,
`validate_resource_as_url_prefix`, matches by prefix, so a token bound to
`https://example.com/` passes for `https://example.com/mcp/`. A backend that
verifies through it still calls `audience_matches` afterwards, with the
token's `resource` list and the server's own URL, and that call is what refuses
both tokens.

Each server needs its **own** canonical URL. RFC 8707 binds a token to *a*
resource, and that binding is what stops a token issued for one resource being
replayed against another; two servers sharing one URL defeat it:

```python
# urls.py
common = {
    "authorization_server": "https://idp.example.com",
    "scopes_supported": ["invoices:read"],
    "verify": verify_access_token,
}
internal = MCPServer(
    name="internal-mcp",
    auth_backend=BearerBackend(resource_url="https://example.com/internal/mcp/", **common),
    url_namespace="internal-mcp",
)
public = MCPServer(
    name="public-mcp",
    auth_backend=BearerBackend(resource_url="https://example.com/public/mcp/", **common),
    url_namespace="public-mcp",
)

urlpatterns = [
    path("internal/mcp/", internal.urls),
    path("public/mcp/", public.urls),
    *internal.well_known_urls(),
    *public.well_known_urls(),
]
```

A token minted for `public-mcp` is now rejected by `internal-mcp`, each
server's `WWW-Authenticate` challenge points at **its own** metadata endpoint,
and each document answers at its own well-known location.

### If you are writing a resource server against the official `mcp` SDK

!!! danger "The SDK publishes the metadata for you and never validates the audience"
    This is the single easiest thing to get wrong in this area, and it is not
    specific to this package — it is worth knowing wherever you build an MCP
    resource server in Python.

    `mcp.shared.auth_utils` provides `resource_url_from_server_url()` and
    `check_resource_allowed()`, and in the shipped wheel they are called **only
    from client paths**. `AccessToken` carries a `resource` field, but
    `BearerAuthBackend.authenticate()` checks the bearer prefix, the verifier's
    verdict and `expires_at` — and nothing else.

    So a `TokenVerifier` that merely checks a signature is **non-compliant with
    the audience MUST, and cross-resource token replay works**: a token minted
    for another resource on the same authorization server is accepted. FastMCP's
    `JWTVerifier` does validate audience out of the box; the official SDK's
    verifiers do not. If you are writing your own verifier anywhere, validate the
    audience in it.

## Try it with mcp-inspector

```bash
npx @modelcontextprotocol/inspector --url http://localhost:8000/mcp/
```

Inspector reads the protected-resource metadata, hits your authorization server's metadata, walks the auth flow, and exercises
`tools/list` + `tools/call`. Common failure modes and where to look:

| Symptom | Likely cause |
| --- | --- |
| 401 with no `WWW-Authenticate` | The backend's `www_authenticate_challenge` returned an empty value. Return `bearer_challenge(...)`. |
| 401 with `WWW-Authenticate` but no `resource_metadata` | The backend passed `resource_metadata_url=None` to `bearer_challenge`. |
| 404 at `/.well-known/oauth-protected-resource/<path>` | The root URLconf does not add `*server.well_known_urls()`, or the backend's `resource` path is not the one the client built the URL from. A trailing slash on the client's URL is not the cause: both forms answer. |
| Token verifies but every call is still 401 | The backend's audience comparison fails: the token's audience is not the server's own resource URL (or the token carries none). |
| 403 with `error="insufficient_scope"` and `scope=` in the challenge | Token authenticated, missing one of the per-binding scopes. The body also carries JSON-RPC `-32006` with `data.requiredScopes`. |
| 403 with no `WWW-Authenticate` | A spec's permission check refused the caller, or a prompt's or view's own check. RFC 6750 defines no error code for that case, and no scope the client could obtain would change the answer, so no challenge is sent. |
| 403 with `INVALID_REQUEST` (`-32600`) in the body | Not a permission failure — `Origin` rejection. |
