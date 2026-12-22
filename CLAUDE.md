# django-spec-mcp

`django-service-specs` specs (the kernel's) served over MCP: a tool or a resource is a kernel
`ServiceSpec`, `SelectorSpec` or `SpecSource`, registered on an `MCPServer`. It depends on Django
and the kernel, never on DRF.

Dispatch, authorization, argument checks and presentation are the kernel's. This package maps
them onto JSON-RPC. What it does around a call, and which helper each step goes through, is in
[`.claude/rules/handlers.md`](.claude/rules/handlers.md): read it before changing `handlers/`,
`tasks/`, `subscriptions/` or a call in `transport/`.

## Commands

- What CI checks, except the version matrix, the lowest declared versions, the install without
  extras and the scan of the history for secrets:
  `make lint format-check test docs-build docs-check && uv run pre-commit run --all-files`
- One test file: `uv run pytest tests/server/test_mcp_server.py --no-cov`. Without `--no-cov` it
  fails the 100% coverage gate, which counts the whole package.
- A real client against a real server, as `upstream-drift.yml` runs it:
  `uv run --with 'pydantic-ai-slim[mcp]' --with httpx python scripts/interop_pydantic_ai.py`
- After a change to what a tool advertises: `make tool-schemas`, and commit the dump.

Style, layering, comment length and the like are checks, in `pyproject.toml` and
`.pre-commit-config.yaml`; their messages say what to do.

## Where code goes

- A helper two modules need gets a module of its own, or goes in the subpackage's `utils.py`.
  One that a single module needs stays there, with a leading underscore.
- Types and functionality are apart: a dataclass or a Protocol goes in the `types/` of its
  subpackage, and what works on it goes beside that directory. No check holds this.
- An enum, or a constant that is part of no one subpackage's work, goes in the root `types/`, one
  per file, and into the `__all__` of `types/__init__.py`. Any other constant stays in its
  subpackage, in a file of its own such as `handlers/kernel_denials.py` or beside the function
  that reads it. The package root re-exports only the public ones.
- `server/` composes everything, and `transport/` never imports it. A view gets its
  collaborators from `MCPServer`, through `as_view(...)`, and never looks one up itself.
- A module that only re-exports, such as `handlers/kernel_utils.py`, is the old path of a name
  that moved. It stays, and `tests/test_old_import_paths.py` imports every name from it. The
  package never imports from one, and nothing new goes in it.
- An optional dependency never breaks an import of the package: `resolve_async_redis` in
  `_compat/utils.py` answers `None` without it, and the class that needs it raises an
  `ImportError` saying what to install when it is built.

## What the package does not do

- **It never reads a project's views, URLconf or routers.** The unit of registration is a spec,
  so a project with no views can serve MCP. The two bindings that hold a bare selector are an MCP
  Apps UI resource (`register_ui_resource`) and a `ResourceBinding` built by hand.
- **Its endpoints are plain Django views.** A DRF view would let a project's `REST_FRAMEWORK`
  settings decide what the endpoint answers. Each view does for itself what DRF would: the `406`,
  `Allow` on a `405`, the CSRF and login-required exemptions, and the token's principal on
  `request.user` (`transport/utils.py`).
- **It copies nothing the kernel does.** Read the schema, the server-owned keys and the filled
  keys from the kernel's readers; a local answer drifts from what `dispatch` does. What the
  kernel's root does not export, or its `present` does not give, is asked for upstream.
- **It keeps no mutable state on a module or a class**: no registry, no cache, no "warned
  already" flag. State is on an instance, so that two servers, or two tests, do not share it.
  A warning is raised each time, and the project filters it.

## Decisions that look like mistakes

- **A DRF `PermissionDenied` is a fault, not a denial.** A denial is Django's
  (`is_raised_denial` in `transport/utils.py`).
- **A service's failure is a tool result with `isError: true`**, not a JSON-RPC error, and so is
  a refused argument. On `tools/call`, `-32602` is left to an unknown tool and to a request that
  is not a valid `CallToolRequest`.
- **`handlers/dispatch.py` and `handlers/adispatch.py` route JSON-RPC methods.** They are not the
  kernel's `dispatch` and `adispatch`, which run a spec.
- **The JSON-only POST works under WSGI.** Do not make `StreamableHttpView` async: streaming is
  `AsyncStreamableHttpView`'s.
- **A request with no `Origin` passes, and a foreign one is refused** unless `ALLOWED_ORIGINS`
  names it: a client that is not a browser sends none.
- **The loggers of a moved function keep their old name**, because operators filter on it.

## Tests

- `tests/` mirrors the package: `django_spec_mcp/foo/bar.py` is tested in
  `tests/foo/test_bar.py`. The sample server and its app are in `tests/testapp/`; a test that
  needs another configuration builds its own server.
- `tests/testapp/tool_schemas.json` is what `tools/list` answers, because deployed agents depend
  on it. A new schema feature earns a tool in that server. When a new kernel or `django-filter`
  release changes the dump, raise that floor in the same pull request, or the
  lowest-versions job and the newest matrix cell need different dumps.
- A database test on the async path takes `@pytest.mark.django_db(transaction=True)`.
- When several checks can refuse the same input, choose one that only the check under test
  refuses, and assert its message.
- Restructure code that no test reaches rather than mark it `# pragma: no cover`.
- Coverage sees `if a and b` as one branch. Have a test that fails without each condition.

## Types

- `Any` only where the type is `Any`: a user, a queryset's items, raw arguments, a spec's opaque
  collaborators. A frozen dataclass rather than a `dict[str, Any]`, except where the value is
  about to be serialised or has just come off the wire.
- `ty` checks the package only. Where it cannot see an attribute, `# ty: ignore[<rule>]` names
  the rule.

## Releasing

- A merge to `main` publishes only when the version in `version.py` has no tag yet, or when an
  earlier run failed part way: re-running the failed job finishes the release from any step.
- A release is a PR from `release/X.Y.Z` whose last commit is `make release-bump VERSION=X.Y.Z`.
  It needs a clean tree. It replaces exact strings in `CHANGELOG.md`, so a missing compare link
  in the footer makes it fail or write a wrong one.
- PyPI trusts the workflow file `release.yml` and the environment `pypi` by name. Renaming
  either breaks the next release, and no check here fails first.
