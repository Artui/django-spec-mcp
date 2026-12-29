# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This package continues `djangorestframework-mcp-server`, whose history it
carries; releases up to 0.54.0 are in
[that package's changelog](https://github.com/Artui/djangorestframework-mcp-server/blob/main/CHANGELOG.md).

## [Unreleased]

## [0.26.0] — 2026-12-29

### Added

- **An `exception_map=` handler can read which tool failed and what it was sent.** A handler
  that names `tool` is handed the tool's name, and one that names `arguments` the arguments as
  the caller sent them, in a read-only mapping, on every route and in a task's worker. A value
  the server binds is never in it, and neither is a default or a seed; an argument the call
  goes on to drop or refuse still is. A handler that names neither is called with the exception
  alone, as before. **One that already has a parameter called `tool` or `arguments`, with a
  default or bound by `functools.partial`, is now handed the call's**: rename it. See
  [`exception_map=`](https://artui.github.io/django-spec-mcp/concepts/#exception-map).
- **`TaskRecord.sent_arguments`: what the caller of a task sent**, kept for a tool with
  `server_arguments`. `DjangoCacheTaskStore` stores it. A `TaskStore` of your own that writes
  the record field by field should add it: until it does, and for a task queued before the
  upgrade, a handler's `arguments` leaves out every name the tool binds.
- **A tool's view link is also listed under the flat `ui/resourceUri` key.** A tool registered
  with `ui=` now carries the same URI as `_meta.ui.resourceUri` and as
  `_meta["ui/resourceUri"]` on `tools/list`. The MCP Apps extension deprecates the flat key,
  and its reference SDK still writes both. An entry of that name in `meta=` replaces the one
  the link writes, and a tool with no `ui=` gets neither.

### Documentation

- **[Acting once the caller is known](https://artui.github.io/django-spec-mcp/auth/#acting-once-the-caller-is-known)**
  says why a context variable set in `authenticate()` must be set on every call, and what
  belongs in `call_context_base=` instead.

## [0.25.0] — 2026-12-22

### Added

- **A server can keep each tool's `outputSchema` between listings.**
  `SPEC_MCP["CACHE_OUTPUT_SCHEMA"]` (off by default), also
  `build_mcp_config(cache_output_schema=)`, asks a presenter for its `output()` once per
  active language instead of on every `tools/list`, and keeps the schema until the process
  restarts. Do not turn it on when a tool's fields or choices are read from the database or
  from settings: the listed schema would go stale, and a client may refuse a
  valid `structuredContent`. `inputSchema` is still described on every listing. See
  [Keeping `outputSchema` between listings](https://artui.github.io/django-spec-mcp/performance/#cache-output-schema).

- **A token may name two people.** An auth backend may answer the kernel's `Impersonating` or
  `ActingFor` as `TokenInfo.user`, for a token that says who is behind it, such as in the `act`
  claim of RFC 8693. For an `Impersonating`, `request.user` and `user` are the subject in a
  tool, a resource, a view, a prompt and a completion, and code that names `impersonator` is
  handed the actor. A prompt's or a view's permission check is offered `impersonator` by the
  kernel's rule, as a spec's check is, so one behind `functools.wraps` is handed what the
  wrapper takes. The kernel's `SERVICE_SPECS_IMPERSONATION_POLICY` is asked on every
  request before the subject is seated, and a refused token is `-32006` with HTTP 403 for
  every method. Sessions, tasks, watched tasks and pending questions belong to all the
  people named, so neither one's own token reaches them. A task looks each person up again,
  asks the policy again, and ends `failed` when one is gone or refused; it takes only people
  of `AUTH_USER_MODEL`. Such a caller has a rate-limit bucket of its own, keyed on a
  digest of everyone named. No token exchange ships, and a token with a plain user is
  answered as before. **Upgrade every worker before a backend starts answering a pair or a
  chain:** a 0.24.0 worker handed such a task fails to look the person up, or with a
  character `pk` runs it as anonymous with the pair's scopes.
  See
  [A token that names two people](https://artui.github.io/django-spec-mcp/auth/#a-token-that-names-two-people).

### Changed

- **The kernel floor is `django-service-specs>=0.50.0`**, up from 0.48.0, for `Impersonating`.
  The kernel hands the actor to a spec as `impersonator`, so it refuses a spec whose own
  parameter has that name.
- **`register_prompt` refuses an argument the server fills.** A `PromptArgument` or a
  completer named `request`, `user` or `impersonator` raises `ImproperlyConfigured`, since
  what a client sends under that name never arrives. `impersonator` is new among them. A
  render or completer that names one to receive it is unaffected.
- **A prompt or a view refuses at registration a permission check with an extra keyword named
  for what the kernel passes by position**: `principal` or `spec`, `target` on
  `has_object_permission`, `scope` on `has_scope_permission`. Rename the keyword.
- **One export per module, named for it.** Eighteen modules are renamed for what they export,
  such as `auth.audience` to `auth.audience_matches`, and ten that held several exports are
  split, such as `handlers.kernel_utils` and `transport.sse_response`. Every import path of
  0.24.0 still works, since the old modules re-export the same names. Logger
  names are unchanged. What moves is the place to patch in a test, which is the module that
  now defines the function reading the name.

### Fixed

- **A chain is asked about link by link on a prompt and a view.** For an `ActingFor`, a check
  was handed the whole chain instead of each person in it.
- **A task whose worker cannot build the call's context ends `failed`** instead of staying
  `working` until it expires. Its `statusMessage` is a fixed sentence that says nothing of
  the cause; the exception is logged and reaches the worker.

### Removed

- **Python 3.10.** `requires-python` is `>=3.11`; Python 3.10 reached its end of life in
  October 2026. 0.24.0 is the last release that supports it, and pip keeps an install on 3.10
  there. No supported Django version is dropped.

## [0.24.0] — 2026-12-22

### Changed

- **Registration asks the kernel whether an argument has two sources.** A context argument
  named in `server_arguments`, a `uri_template` variable the server fills, and a spec argument
  named `page` or `limit` on a paged tool, or `raw_values` on a tool that offers it, are
  refused by the kernel's `check_sources`, so the messages are its own, followed by what
  takes the name here. They are still `ImproperlyConfigured` naming the tool or resource. A
  `uri_template` variable that no read declares and a provider fills is now refused as
  undeclared alone.
- The `django-service-specs` floor is `>=0.48.0`, the first release with `check_sources`.

### Fixed

- **A binding built by hand is checked for the tool's own arguments.** `server.tools.register`
  accepted a `KernelToolBinding` with `paginate=True` whose spec takes `page` or `limit`, or
  one offering `raw_values` whose spec takes that name, and the spec never received the
  caller's value. It is refused, as `register_tool` refuses it.
- **A filter named `raw_values` that `filters_for_call` withholds from a call with no request
  is refused** on a tool that offers `raw_values`. It registered before, and the filter never
  received the caller's value.

## [0.23.0] — 2026-12-18

### Added

- **A denial can be a tool error.** `SPEC_MCP["DENIALS_AS_TOOL_ERRORS"]` (off by default),
  `build_mcp_config(denials_as_tool_errors=)` and `register_tool(denials_as_tool_errors=)`,
  where the tool's own word wins. On, a `tools/call` refused after its `scopes` check is
  answered with HTTP 200 and an `isError` result, `{"error": {"type": "permission_denied",
  "message": ...}}`, so a model can tell its user why and go on where `-32006` ends the
  attempt. That covers the spec's checks at any stage, its grant and seeds,
  `ContextArguments.build`, preconditions and Django's `PermissionDenied` raised in the call,
  on both views, a streamed call, a retry carrying answers and a task's admission. The message
  is the refusal's own, else `"Insufficient permission"`, and the project chooses what it
  reveals: a target check's message reaches a caller who may not read the row. `call_tool`
  and `acall_tool` return the result too. A missing scope, a deactivated principal, and a
  resource read, prompt or completion keep `-32006`. Off, a denial is answered as before.

### Changed

- **A call whose `ContextArguments.build` finds no row asks it once.** The answer is the tool's
  `not_found` result, as before, now taken from the admission rather than from a second
  `build` at the run. This holds on both views, a streamed call and `call_tool` /
  `acall_tool`. A task-augmented call whose `build` finds no row is answered `not_found` at
  once and is not queued; it used to be queued and answered `not_found` by its worker. A
  `resources/read` of a kernel resource asks it once too, and answers the same
  resource-not-found error. A `ServiceNotFound` raised by a check is answered as before.
- The `django-service-specs` floor is `>=0.47.0`, whose `ContextRowNotFound` names that case.

### Fixed

- **A `PermissionDenied` raised inside a streamed call answers `-32006`.** After the stream
  opens, with `DENIALS_AS_TOOL_ERRORS` off, it answered an in-stream `-32603` "Internal error"
  and logged a traceback, where every other route answers `-32006`. It now arrives as that
  `-32006` and logs nothing.
- **A `403` that names no scope carries no `WWW-Authenticate`.** A denial by a spec's check,
  a prompt's or a view's sent a bare `Bearer` challenge, which asks the client for a
  credential that would not change the answer. A missing scope keeps its
  `insufficient_scope` challenge.
- **A malformed `raw_values` beside a row `build` cannot find answers `not_found`**, where it
  answered `service_error` with the message `Not found.`. The service ran in neither case.

### Removed

- The listing's own filter for operation conditions taking `**kwargs` on a tool with context
  arguments. django-service-specs 0.47.0 leaves such a condition to the call itself, so the
  listing answers as before.

## [0.22.1] — 2026-12-16

### Changed

- **A streamed call that carries an answer is answered as the other two views answer it.** This
  is a `tools/call` with a `progressToken` on the async view, and an accepted answer in
  `inputResponses` or `requestState`. The sync view and a call without a `progressToken`
  answer as before. What a client sees change:
  - A check that refuses the arguments only once the answer is merged in gives a `403`, where
    the refusal was the last frame of a `200` stream. The JSON-RPC error is the same `-32006`,
    except where the check raises Django's `PermissionDenied`, which was a `-32603`.
  - A check that refuses the arguments as sent, and admits them with the answer merged in, now
    admits the call, which gave a `403`.
  - A check or a `build` that fails once the answer is merged in gives a `500`, where the same
    `-32603` was the last frame of a `200` stream.
- **`DISPATCH_TIMEOUT` covers the checks a streamed call is asked before its stream opens.**
  They and the `build` of its `context_arguments` ran for as long as they took, and the limit
  started after them. They now count toward the call's one limit, the tool's own
  `dispatch_timeout` where it has one. A streamed call that passes it gets the `timeout`
  result, as a call without a `progressToken` does, and one whose checks alone pass it no
  longer runs the tool. A call that becomes a task still waits for its checks.
- **A streamed call refused before any check is answered as one without a `progressToken`.**
  No stream opens, and the spec's checks, seeds and `build` are not asked. They were asked
  first, so a caller they refused got a `403` with `-32006` in place of these answers:
  - `arguments` that are not an object give a plain `200` with `-32602`, which was the last frame
    of a `200` stream.
  - A `TaskPolicy.REQUIRED` tool gives a client that did not declare the tasks extension a
    `400` with `-32021`, which was the last frame of a `200` stream.
  - On a server with no task store or executor, the same tool gives `-32603`, which was the
    last frame of a `200` stream. The status is still `200`.

### Fixed

- **A streamed call that answers a tool's question is admitted once.** It asked the spec's
  permission checks, the seeds they name and the `build` of its `context_arguments` twice: on
  the arguments as sent, then with the answer merged in. They are now asked once, before the
  stream opens, on the merged arguments, also when the call becomes a task.
- **A streamed call a check refuses logs the `server_arguments` value it dropped.** The warning
  was left out when the refusal came before the stream opened.

### Documentation

- **The concepts page says how often a check is asked.** It said twice for a call that streams
  progress, which is asked once.

## [0.22.0] — 2026-12-16

### Added

- **A tool's caller can name the scope its spec reads from the view.** A spec that reads
  `view.kwargs["id"]` had no view over MCP, so its tool listed no such argument. Register
  `replace(SPEC, context_arguments=...)`, the kernel's `ContextArguments`: the tool lists the
  arguments, and the checks, providers, seeds, presenter and `result_cut=` read what the
  spec's `build` made of them, on both views, in process, in a task's worker and on
  `resources/read`. [The concepts page](https://artui.github.io/django-spec-mcp/concepts/#context-arguments)
  has the example.
  - A permitted caller who leaves one out gets the missing-argument error, also when a
    permission check waits for the context they build: one naming the view, the request,
    `call_context` or a seed, or naming `arguments` and unable to answer without them. A
    check naming none of these still refuses whatever was sent; `AllOf`, `AnyOf` and
    `NoneOf` count as one check.
  - With `FILTER_LISTINGS_BY_PERMISSIONS` on, a tool with such a check is hidden unless it is
    registered with `always_listed=True`.
  - Registration refuses a context argument that the tool's `server_arguments` names, or
    that is named `page` or `limit` on a tool registered with `paginate=True`.

- **A caller can ask a tool for raw values on one call.** A formatted amount or date cannot
  be added or sorted. Where a formatter declares `raw_on_request=True`, the tool lists an
  optional boolean, `raw_values`, and a call sending `true` gets those fields unformatted, on
  both views, in process, in a task's worker and on a call that streams progress. Any other
  formatter still applies, a hidden field stays absent and a handle is unchanged. The one
  `outputSchema` describes both kinds of call. A tool with no such formatter lists and
  answers what it did. [The recipe](https://artui.github.io/django-spec-mcp/recipes/agent-audience/#raw-values)
  has the example.
  - A value that is no boolean is answered as an invalid argument, after the spec's
    permission checks and before the service runs.
  - `result_cut=` is handed the raw values on such a call, and an `invalidates=` address
    built on an opted-in field changes with them. Build addresses on handles.
  - Registration refuses a spec that takes an argument named `raw_values` on a tool that
    offers it.

### Changed

- **Requires `django-service-specs>=0.45.0`** (it was `>=0.41.0`). For the users of a
  server, the raise changes these answers:
  - A field marked `HIDDEN` no longer reaches a client in rows a presenter returns as a
    tuple, and those rows' formatters now run. The rows are sent as a list, as before.
  - A duration in ISO weeks (`P1W`) is accepted for a `timedelta` argument, which refused it
    with "Enter a valid duration."
  - A permission check wrapped with `functools.wraps`, whose wrapper names its positional
    parameters differently from the method it wraps, is no longer handed those names as
    keywords.

### Fixed

- **A subscription to a resource whose check finds no row is not granted.** A
  `ServiceNotFound` raised by the check failed `subscriptions/listen` with a `-32603`.

### Documentation

- **The README opens with what the package does and who should use something else.** The feature list follows the quick start.

## [0.21.0] — 2026-12-15

### Changed

- **A slow `call_context_base=` or `tool_gate=` hook no longer holds a listing open.** On the
  async transport only `tools/call` held them to `DISPATCH_TIMEOUT`, so a `tools/list` waited
  for a slow hook without limit. On a server given the hook that the method asks, these now
  answer past the setting with the JSON-RPC error `resources/read` gives (`-32000`):
  - `tools/list`, for either hook, and `resources/list` and `resources/templates/list`, for
    `call_context_base=`. The limit covers the whole request, slow permissions and conditions
    included, and the answer is never the entries found so far.
  - the opening of a `subscriptions/listen`, for `call_context_base=`. No stream opens. An open
    stream still ends by `SUBSCRIPTION_MAX_SECONDS` alone.
  - `tasks/update`, for either hook, whose limit covers the hooks alone. Nothing is written and
    the task stays `input_required`, so the client can send the same answer again. A slow gate
    is this error here and in `tools/list`, not a hidden tool.

  When upgrading: if you give a server either hook and a listing takes longer than
  `DISPATCH_TIMEOUT` (60 s by default), clients now get an error where they waited for a list.
  Make the hook or the check quicker, or raise the setting. A server with neither hook answers
  these methods as before, however slow a permission or a condition is, and so do the sync
  view and the in-process calls.

- **A request past `DISPATCH_TIMEOUT` is logged.** On the async transport an expired deadline
  answered the client and logged nothing, though the observability page promises a `WARNING` for
  every outbound bound that fires. Each expiry now logs one `WARNING` through the package's
  logger, naming the method (and the tool, for a registered one, on `tools/call`) and nothing
  the caller sent: `tools/list`, the listings, `subscriptions/listen`, `tasks/update`,
  `resources/read`, `prompts/get`, `completion/complete` and `tools/call`, for a slow dispatch
  or a slow `call_context_base=`. A slow `tool_gate=` on `tools/call` keeps its one `ERROR`
  record. The answers on the wire do not change.

### Documentation

- **What `DISPATCH_TIMEOUT` covers, and when its answer arrives.** The docs promised an answer
  at the limit. With middleware that runs a synchronous response step, Django's
  `CommonMiddleware` for one, the answer waits until the slow work ends. The behaviour is not
  new; [the performance page](https://artui.github.io/django-spec-mcp/performance/#when-the-timeout-answer-arrives)
  has the measurement and the remedy, a timeout on the slow work itself: a database statement
  timeout for a query, which does nothing for an HTTP call.

## [0.20.0] — 2026-12-15

### Added

- **`MCPServer(call_context_base=)` puts a project's own entries in the `call_context`.** A
  `FilterSet`'s `filters_for_call` and a Validator's `parameters` are handed the
  `call_context` and nothing else, so neither could tell one caller from another by
  anything the project knows. The hook takes the request and the caller's `TokenInfo` and
  returns a `Mapping`, the base of every context built for that caller: tool calls on both
  views and in process, tasks and their workers, resource reads, completions, resource
  watches, and the checks a listing asks. It is asked once per request, on first use, in a
  thread on the async view, and cannot replace `request`, `action` or the transport stamp.
  On an async `tools/call` it shares the dispatch deadline: the time it takes comes out of
  what the dispatch gets, and past `DISPATCH_TIMEOUT` the call gets the `timeout` result a
  slow dispatch gets, the same for a hidden name and, when the server has a `tool_gate=`, an
  unknown one; with no gate an unknown name is answered as unknown without asking the hook.
  Registration still describes a tool to no caller, and so do the schemas in `tools/list`
  unless `PER_CALLER_TOOL_SCHEMAS` is on, so read an entry with `.get` and let a missing
  one mean the narrow set; `token.raw` is `None` in a worker and in process. A hook that
  raises, or returns anything but a `Mapping`, fails the request with
  `ImproperlyConfigured`. A server given no hook builds the contexts it built before.
- **`MCPServer(tool_gate=)` decides which tools one caller may know of.** A permission
  refuses a call and so confirms the tool exists, and `always_listed` or an unfiltered
  listing named it anyway. The gate takes a tool's binding and the `call_context`, whose
  `action` is that tool's name, and returns a `bool`. A tool it refuses is in no listing,
  `always_listed=True` included, and a call of it answers exactly as an unknown name does:
  on both views, with a `progressToken`, in process and in a task's worker, where the task
  ends `failed`. A link to it names no tool. One that raises, or returns anything but a
  `bool`, hides the tool and logs why, and so does one that takes an async `tools/call` past
  `DISPATCH_TIMEOUT`, a deadline it shares with `call_context_base=` and the dispatch. It is
  asked about every tool on every listing, so read an entry of `call_context_base=` rather
  than query. Every `tools/list` page of a server with a gate is `private`. A server given
  no gate lists and answers as before.
- **`MCPServer(result_cut=)` decides which fields of a result one caller is sent.** Every
  tool sent every field its spec presents, whoever asked. The hook takes the binding, a
  copy of the presented payload and the `call_context`, and returns the payload to send.
  It runs on every tool route (both views, in process, a task's worker) and on
  `resources/read` of a spec, not on an interactive view. It sees a list tool's rows and
  keeps their count, and a file unread. A link in a row's `affordances` loses `tool` and
  `arguments` when the cut removed or changed a field it reads. A cut that raises, or
  answers with another shape, fails the request with `ImproperlyConfigured`, sends no row
  and closes the file. A stored task result keeps the cut of the run that made it until
  `TASK_TTL_MS`, and error text is not cut. With a cut, only a tool registered with
  `include_output_schema=True` advertises an `outputSchema`, since the schema requires
  every field. A server given no cut sends the results and schemas it sent before.
- **`register_tool(..., invalidates_may_reveal_cut_fields=True)` announces an address the cut
  took a field from.** `invalidates=` is rendered from the result as sent, so under a
  `result_cut` an address naming a withheld field is not announced and whoever watches it
  stays stale. That is still the default. A tool that opts in renders its addresses from the
  result before the cut, on both views, with a `progressToken`, in a task's worker and
  through `acall_tool`. Its answer, its errors and its stored task result are cut as before,
  but **a restricted caller can read the withheld value off the notification**, by watching
  addresses it guesses and calling the tool. A fixed address such as `customers://` needs no
  opt-in and reveals nothing. Refused on a tool with no `invalidates=`, and refused unless a
  real `bool`, so a string `"false"` cannot opt in.
- **`SPEC_MCP["PER_CALLER_TOOL_SCHEMAS"]` lists each caller the arguments its own calls
  take.** `tools/list` describes every `inputSchema` to no caller, so a filter or a field
  declared to some callers only was either never offered or offered to all and refused to
  most. With the setting on, also `build_mcp_config(per_caller_tool_schemas=)`, each tool
  is described under the `call_context` that caller's call of it runs under, on both views,
  `list_tools` and `alist_tools`. An argument missing from the schema a caller was listed
  is refused on its call, unless the tool ignores unknown ones. Every page is then `private`, the opt-in exception to 0.11.0's
  rule that a listing is the same for everyone. A `FilterSet` or Validator that raises for
  one caller fails the whole page for that caller. The `outputSchema` does not vary.
  Registration describes a tool to no caller either way. Off, the default, a listing is
  what it was, `cacheScope` included.

### Changed

- **Requires `django-service-specs>=0.41.0`.** Building a spec now emits that release's
  `UntypedProviderOverwriteWarning` when an untyped `kwargs` provider sits beside an
  optional read or a filter, so a suite that turns warnings into errors fails on one.
  Annotate the provider's return as a `TypedDict`, take the read by name, or ignore the
  category.

### Fixed

- **A filter that `filters_for_call` withholds is refused.** This package's 0.19.0 allowed
  and locked `django-service-specs` 0.40.0, which never asks a `FilterSet`'s
  `filters_for_call`, so a filter a project withheld from MCP was listed, accepted and
  run, with no warning. A call sending
  one now answers `Unknown argument`, and the filter is missing from the tool's
  `inputSchema`.
- **A tool can fix the value of a `FilterSet`'s filter.** `ServerArguments(values={"status":
  "open"})` on a LIST tool whose `filter_set` declares `status` was refused with
  `Parameters ['status'] are declared by two sources`, in 0.19.0 and before. The server marks
  each bound read required, and the marked copy of a filter no longer matched the one the
  kernel builds from the `FilterSet`, so the kernel added the filter a second time. A filter
  is now left as built: the tool registers, the filter is missing from its `inputSchema`,
  every call is filtered by the bound value and a caller's own value for it does not win.
  A range filter is bound by the names the kernel reads it under, `<name>_min` and
  `<name>_max`.
  The same holds for a resource's `uri_template` variable named like a filter. A read the
  author declared is marked and checked as before.

### Documentation

- **The invoicing example shows what one caller may know of and read.** Its clerk's token
  carries `invoices:amounts` and the intern's does not: `call_context_base=` turns that into
  one entry, a `FilterSet`'s `filters_for_call` withholds the amount filters,
  `tool_gate=` hides the money tools, `result_cut=` takes `amount_cents` out of rows and
  the receipt file, and `PER_CALLER_TOOL_SCHEMAS` lists each caller its own arguments.
  Its tools no longer advertise an `outputSchema`, which a cut withholds.

## [0.19.0] — 2026-12-01

### Added

- **A `SpecSource` registers as a tool.** `register_tool`, and `register_tools` for a
  `SpecRegistry` entry holding one, compile an object with `as_kernel_spec()` through the
  kernel's `kernel_spec` before any check, so the tool holds the compiled spec and answers
  `tools/call` as that spec registered directly would. The kernel caches the compiled spec
  per object, so one source under two names holds one spec, as one spec under two names
  does. Before, a source was refused with a `TypeError`; anything that is neither a spec
  nor a source still is, with the kernel's message.

### Changed

- **A question no elicitation form can render degrades instead of failing.** A service
  raising `AdditionalInputRequired` with a field outside the form subset (an object, a
  plain array, a value that is not a schema) answered a `-32603`; it now answers the
  `input_required` tool result carrying the schema, as a client without elicitation
  already got, so the caller sends the answer as an argument on its next call, as REST,
  agents and the CLI let it. A task created by a request that declared forms completes
  with that result too, where it failed with the `-32603`. A question for a name the tool
  does not take from a client is still a `-32603`, now judged for every name before any
  field's type, because its answer is lost on every transport.
- **Requires `django-service-specs>=0.40.0`.** A paginated list tool splits its page
  arguments off by the kernel's `PAGING_ARGUMENTS`, the names every transport now reads,
  where it spelled `page` and `limit` itself, and refuses a paginated list tool's read
  named like one by the same set.

### Removed

- **`django_spec_mcp.types.RESERVED_POST_FETCH_KEYS`.** It held the same two names as the
  kernel's `PAGING_ARGUMENTS`, which the package now reads; import that instead.

## [0.18.0] — 2026-12-01

### Added

- **`DOCSTRING_DESCRIPTIONS` describes an undescribed tool by its spec's docstring.** A new
  setting (default `False`), carried by `MCPConfig.docstring_descriptions` and
  `build_mcp_config(docstring_descriptions=)`. On, a tool registered through
  `register_tool` or `register_tools` with no `description`, or a blank one, takes the
  kernel's `spec_description(spec)` before the description check, so it neither warns
  `UndescribedToolWarning` nor is refused under `REQUIRE_TOOL_DESCRIPTIONS`. An explicit
  description wins, and a spec with no docstring is still undescribed. Off, nothing
  changes: a docstring is written for the next developer, not for a model, so a project
  turns it on where its docstrings are written for that reader.
- **Docs: a `view` seed stands in for a REST call's view.** The pool-seeds section says a
  DRF-backed project passes django-spec-rest's `offline_view(...)` as the `view` seed. The
  seed reaches every callable that declares `view`, a DRF permission check's included;
  the call context's `view` stays `None`.

### Changed

- **Tool output carries a choice's stored value; the display is in the output schema.** A
  choice field in a tool's `structuredContent` and text block now holds the value its
  spec stores (`"published"`), where it held the display (`"Published"`), and the tool's
  `outputSchema` names each value by its display as a `oneOf` of
  `{"const": value, "title": display}`. So a model that reads a choice from one tool can
  send it to another whose input takes the same choices; before, the display it read was
  refused there as not one of the available choices. This is the kernel's agent
  projection in `django-service-specs` 0.39.0, applied to every choice, marked or not.
- **The `django-service-specs` floor is `>=0.39.0`**, the release whose agent projection
  keeps a choice's value. The raise from `>=0.37.0` brings 0.38.0's changes as well, which
  reach MCP callers: a tool's `inputSchema` advertises `minLength` and `maxLength` from a
  `PydanticValidator` or `DataclassValidator` string, and a `DataclassValidator` field
  bounded by `MinLen`, `MaxLen` or `Len` on anything but a plain `str` is refused with
  `ImproperlyConfigured`. 0.39.0's `UntypedProviderWarning` warns when a spec is built
  with an untyped `kwargs` provider beside a required read. See the kernel's changelog.

## [0.17.0] — 2026-11-24

### Added

- **A paged LIST tool can report `total`.** `register_tool(..., include_total=)` and the
  new `INCLUDE_TOTAL` setting (default `False`) put `total`, the rows matched across every
  page, after `hasNext` on each page of a `paginate=True` tool, and list it in the tool's
  `outputSchema` `properties` and `required`. The count is the one the page already takes
  for `totalPages`, so it costs no query. A tool's `include_total` (`UNSET` by default)
  defers to the setting, which `MCPConfig.include_total` and
  `build_mcp_config(include_total=)` carry; `KernelToolBinding` gains the field and
  `register_tools` takes it in `overrides`. Given on a service tool, a `RETRIEVE` or a
  LIST without `paginate=True`, it is refused with `ImproperlyConfigured`. Off, every
  schema and payload is unchanged.
- **`PAGED_QUERY_PARAM_SCOPE_WITH_TOTAL`**, exported from `django_spec_mcp.schema`: the
  scope sentence with `total` last in its parenthesis. A tool sending `total` is served it
  in place of `PAGED_QUERY_PARAM_SCOPE`, in its `inputSchema` and in the render-time
  `validation_error`, while `conventions.query_param_on_pages` is the default; wording a
  project supplies stands. `PAGED_QUERY_PARAM_SCOPE` keeps its bytes.

### Changed

- **The `django-service-specs` floor is `>=0.37.0`**, the release whose `paginate_output`
  and `spec_output_schema` take `include_total`.

## [0.16.0] — 2026-11-23

### Added

- **`register_resource(max_result_bytes=)`.** A resource takes its own result ceiling, as
  a tool does: `UNSET` (the default) defers to `MAX_RESULT_BYTES`, `None` lifts it. It
  bounds the resource's whole answer, file or not, so a host can send one large file
  without raising the ceiling for every answer. `KernelResourceBinding` gains the field.

### Changed

- **A file over the result ceiling is described, not refused.** A `FileResult` a tool or a
  resource returns whose answer would be over `max_result_bytes` is now a successful
  answer: one text block on `tools/call`, a `text/plain` contents entry on
  `resources/read`, reading `[name] is a <type> file (<size>), over the <N>-byte limit for
  returning a file's contents once base64-encoded; it was described rather than sent.`
  The file is never truncated. Until now a tool answered `isError` with
  `result_too_large` and a resource `-32000`, both telling the caller to narrow a request
  that cannot shrink a file. The note follows django-spec-agents' over-limit note, so the
  two packages describe an oversized file the same way. A host or test that matched the
  old error text or code matches the note instead.

### Fixed

- **A file just under the ceiling no longer gets the list remedy.** The file was read up
  to three quarters of the ceiling, leaving no room for the answer around it, so a file
  in the last couple of hundred bytes below that was refused by the whole-answer check
  with "add or tighten a filter, lower 'limit'". The read is now budgeted against the
  answer built around an empty file, so every file is either sent whole or described.

## [0.15.1] — 2026-11-23

### Changed

- **A `kwargs=` key named like a Validator field is the caller's.** Adopting
  django-service-specs 0.35.0's namesake rule: a `ServiceSpec` whose typed `kwargs=`
  provider fills a key named like one of its Validator fields (or a `many` row's field)
  registers, where 0.34.1 refused it. The field stays in the tool's `inputSchema`,
  `properties` and `required`, and is validated into `data` from the caller's value; the
  service keyword of that name takes the provider's. Every route serves it the same way
  (`tools/call` on both transports, `call_tool`, `acall_tool`). A target lookup's typed
  `kwargs=` key named like a Validator field or one of the spec's `reads` is a namesake
  too, where 0.34.1 refused it: the caller sends it, and the provider's value reaches only
  the selector. A key the spec's own `kwargs=` fills named like one of its `reads`, and a
  key a typed `input_data=` always fills, stays server-owned, and a resource's
  `uri_template` variable is still refused when the server fills it. The
  `django-service-specs` floor rises to `>=0.35.0`.

## [0.15.0] — 2026-11-17

### Added

- **An available affordance names the tool to call next.** Each presented row's
  `affordances[name]` answer gains `tool`, the name of the tool on this server holding
  the operation the affordance names, and `arguments`, the values bound off the row by
  the kernel's link binding (`django-service-specs` 0.34.0), whenever the answer is
  available and such a tool exists. The tool is found by identity, through specs a
  `SpecRegistry.replace` displaced; an operation with no tool, or an unavailable
  answer, carries neither key. A read the target fills through its `server_arguments`
  is left out. The `outputSchema` describes both, optional. New
  `ToolRegistry.binding_of(spec)` answers the lookup, and `KernelToolBinding.displaced`
  holds what `register_tools` carried over.

### Changed

- **The result shape of a tool presenting affordances.** Callers that read
  `structuredContent` or the text block of such a tool (an agent runtime, a UI host)
  see the two new keys on available answers that name a registered tool. Additive:
  nothing is renamed or removed, and a tool whose spec declares no affordances is
  unchanged, as is an output field of its own named `affordances`. An affordance
  naming a spec registered as two tools has no one tool to name: its answer carries
  neither key, and a warning names both tools. A link the kernel cannot bind (a
  required read with no field to read it from) now fails the call presenting it with
  `ImproperlyConfigured`, the kernel's first-use refusal; `check_links` reports it at
  startup.
- **Requires `django-service-specs>=0.34.1`**, which exports `AFFORDANCES_KEY`.

## [0.14.0] — 2026-11-17

### Added

- **`MCPServer.aread_resource(uri, *, user, request=None, scopes=None)`**, the
  in-process twin of `resources/read` beside `acall_tool`. It runs the wire's handler,
  so the resource's permissions, the `scopes=` gate and the rate limits apply, and
  answers the wire's payload or a `JsonRpcError`. An app host's server side reads an
  interactive view's `ui://` document through it.

### Fixed

- **A view's `permissions` reach the host in the Apps extension's shape.**
  `UIResourceMeta(permissions=...)` serialised a list (`["camera"]`) into
  `_meta.ui.permissions`; the extension's schema reads an object whose keys are the
  permissions, each holding an empty object (`{"camera": {}}`). A host validating
  against the schema refused the list, and one reading keys granted nothing. The
  Python side is unchanged: `permissions` still takes `UIPermission` members.

## [0.13.0] — 2026-11-14

### Added

- **A many tool may edit a collection.** Kernel 0.33.0 lets a `many=True` service spec
  declare a `collection_selector_spec`: the tool advertises the collection's lookup
  parameters beside the list argument, and a `tools/call` hands the service the
  resolved rows as `collection` beside the validated rows as `data`. An
  `instance_selector_spec` beside `many=True` is still refused when the spec is built.
- **File results.** A spec presenting through the kernel's `FilePresenter(content_type)`
  serves a file. A resource over it is a `BLOB` of the presenter's type. A tool over it
  answers an `image` block for `image/*`, an `audio` block for `audio/*`, and for any
  other type an embedded `resource` block carrying the blob under a
  `spec-mcp://files/<filename>` URI. A read or a block carries the file's own
  `content_type`; a tool's file of another kind than its presenter's is refused. A file
  is read off the event loop on the async transport, no further than the bytes whose
  base64 fits the result ceiling, and is closed either way; one past it is refused,
  never truncated. A `FileResult` from a spec presenting no file is refused on a tool
  and on a resource alike.
- **`ToolContentKind.RESOURCE`**, the embedded file a service tool answers.

### Changed

- **A file is declared on the spec, and a binding that says otherwise is refused at
  registration.** `register_resource`'s `encoding` and `mime_type`, and `register_tool`'s
  `content_kind` and `content_mime_type`, are derived from the spec's `FilePresenter`
  when left out; given and disagreeing, they raise `ImproperlyConfigured`. **This breaks
  a resource declaring `encoding=ResourceEncoding.BLOB`, or a tool declaring
  `content_kind=ToolContentKind.IMAGE` or `AUDIO`, over a spec whose presenter returns
  bytes**: registration now refuses it, since the spec presents no file. Make the
  presenter a `FilePresenter` and drop the binding's `encoding` / `content_kind` and
  mime type. A `SelectorSpec` whose file is neither image nor audio is refused as a tool;
  register it with `register_resource`.
- **The `django-service-specs` floor is 0.33.0**, which ships the many collection and
  the file result this release serves.

### Documentation

- **The API reference's docstrings are restored.** The comment-budget cut had reduced the
  docstrings the reference renders to one line each; they are back.
- **The guide pages say what the code does at the edges.** Principal derivation, a
  field's `required` from its `default`, a `requestState` that is not single-use,
  synchronous completers, `tasks/cancel` on a finished task, the subscription
  broker's `namespace=`, skipped invalidation templates, the scopes a task worker
  keeps, a raised 403 that is a fault, and how `cacheScope` is derived. The session
  store recipe now names the server `name` as the cache key prefix, and the
  `ResultType` reference no longer says nothing produces `input_required`.

## [0.12.0] — 2026-11-09

### Fixed

- **A registered `request` pool seed, or a seed whose resolver declares `view` or
  `call_context`, no longer breaks a view read.** `resources/read` of an
  interactive view spread the transport's request beside the server's seeds, and the
  kernel refuses a seed registered as `request` beside an entry that already holds the
  name, so the read raised `TypeError` for every client on a server that registered
  one. A seed whose resolver declared `view` or `call_context` raised `TypeError` too
  (a missing positional argument), since the read asked it under no context. The read
  now resolves its seeds under the call's context, read under the view's registered
  name, as a kernel resource's read does: a seed registered as `request` is the value a
  view declaring that name receives, and with none registered a view still gets the
  transport's `HttpRequest`, the token on it as `request.mcp_token`. A URI-template
  variable named `request` still cannot shadow either. `tools/list` builds the pool for
  a tool's availability condition the same way, through the kernel's `seeded_pool`; its
  answers are unchanged.

### Changed

- **`tools/list` advertises a labelled filter as `anyOf` rather than `enum`.** A filter
  with labelled choices, an `OrderingFilter`'s `ordering` included, now lists each as
  `{"const": "amount", "title": "Amount"}` under `anyOf`, where it listed
  `"enum": ["amount", "-amount"]`; `title` is the label django-filter gives the choice,
  such as `Amount (descending)` for `-amount`. The values a call accepts are unchanged,
  as are `type: "string"` and `maxItems` on an ordering. A client that reads the
  accepted values off `enum` reads them off each `const` instead. The change is the
  kernel's.
- **Requires `django-service-specs` 0.31.0**, which ships `seeded_pool` and writes the
  `anyOf` shape.

### Documentation

- **The moving guide says what a DRF-style `request.query_params` read meets.** A
  prompt's `render` or a completer reading it raises `AttributeError`, since this
  transport hands a Django `HttpRequest`, and `request.GET` is the JSON-RPC endpoint's
  query string, not the prompt's arguments; the input is a prompt argument or a
  URI-template variable, reaching the callable by name.
- **The filterset recipe shows the `anyOf` ordering.**

## [0.11.0] — 2026-11-09

### Fixed

- **`tools/list` offers what a Validator declares to an MCP call.** A Validator
  declaring `parameters(self, *, call_context=None)` was asked with no context by the
  listing and under one stamped `mcp` by `tools/call`, so a field it declared only under
  `mcp` was taken and never advertised, and a required one was refused of every client
  following the schema. The listing now reads the spec under that stamp, on the HTTP
  routes and `list_tools` alike, so the field is in `properties` and `required`, and a
  field declared only to another transport stays out. It hands the stamp alone, with
  `request` `None`, because a schema that varied by caller would make a listing's shared
  `cacheScope` false: a field declared per caller stays unoffered, as it was, and the
  call still takes it.

### Changed

- **A declaration that fails under `mcp` now fails the server's startup.**
  `register_tool` compiles the schema under the same stamp, so a field named `user` that
  a Validator declares only to an MCP call raises `ImproperlyConfigured` there. So does
  anything else a description raises under it: **a Validator guarding
  `call_context is None` and then reading `call_context["request"].user` passes on
  0.10.0 and raises `AttributeError` at `register_tool` on this release**, since
  `request` is `None` where nothing gave one. Guard it too, with
  `call_context["request"] is not None`; `call_transport` cannot tell a listing from a
  call, since both read `mcp`. A binding built by hand and passed to
  `server.tools.register` skips the compile, and the same read raises out of `tools/list`.
- **Requires `django-service-specs` 0.30.0**, whose `spec_caller_input_schema` and
  `spec_input_schema` take `call_context=`.

### Documentation

- **The `exception_map=` page says how it differs from `django-spec-agents`' map.** This
  package walks the exception's MRO once with the kernel's refusal rows in it, so a broad
  entry loses to a more specific refusal; spec-agents consults its map strictly first,
  so the same entry takes the refusal. The invoicing example's `mark_invoice_sent`
  docstring no longer says a `ServiceError` is mapped to `-32000`: it is answered as an
  `isError` tool result of type `service_error`.
- **The invoicing example shows a Validator declaring itself per transport.**
  `invoices.write_off` asks `reason` of a caller over MCP alone, and `tools/list` lists it.

## [0.10.0] — 2026-11-08

### Added

- **Every call says it came over MCP.** Each `call_context` this package builds now
  carries `MCP_TRANSPORT`, the plain string `"mcp"`, exported from the package root,
  under the kernel's `TRANSPORT_KEY`, so a check, a Validator, a seed's resolver, a
  service, a selector or a presenter reads it through the kernel's `call_transport`.
  One value for every reader of a call, on a `tools/call`, a resource read, a filtered
  listing, a completion and a watch, and on `call_tool` and `acall_tool`, so with this
  release installed a tool an agent reaches through spec-agents' MCP bridge reads
  `"mcp"`. The dict is built through
  the kernel's `build_call_context`, and the concepts page states the value and what a
  project overrides on this transport.
- **`MCPServer(exception_map=)`: how a tool answers a project's own exception.** A
  mapping of exception type to a handler, `ExceptionHandler`, which takes the exception
  and returns the `ToolResult` the client gets, so a project's exception stops being a
  `-32603` without inheriting from a kernel type. The most specific type wins. It covers
  a tool's whole call, its check, seed, Validator, service, selector, a lazy result's
  rows and presenter, on both views, on `call_tool` and `acall_tool`, and in a task's
  worker; a resource read has no map, and a Validator's `parameters()` read to lay a
  tool's `server_arguments` is outside it. A handler runs off the event loop on an async
  view, and returning anything but a `ToolResult` is a `TypeError`, so a mapped exception
  never becomes a protocol error. The kernel's refusals keep their answers: an entry for
  `Exception` or `ServiceError` leaves a request for input and a refused argument as they
  were, and an entry for a project's own subclass of `ServiceError` reaches its handler.
  No entry reaches a denial, Django's `PermissionDenied` included, or a configuration
  error, and an entry naming one or holding something uncallable is refused when the
  server is built. An exception nothing maps behaves as it did. A handler owns its
  exception's logging; `RECORD_SERVICE_EXCEPTIONS` records a mapped exception on the
  call's span.

### Changed

- **The floor on `django-service-specs` is 0.29.0**, from 0.26.0: the release that
  brings `build_call_context` and `authorize_without_arguments`.
- **A listing, a completion and a call failing its shape ask the checks through the
  kernel's `authorize_without_arguments`.** The answers do not change: a spec with no
  permissions and no grant is still hidden rather than failing the listing, anything but
  a configuration error still refuses, and a call is refused exactly when the listing
  hides the tool.

## [0.9.1] — 2026-11-07

### Documentation

- **The page on moving from drf-mcp names the new message for a missing Validator
  field.** A call leaving out a field the spec's Validator declares is answered
  ``Missing required argument(s): `number`.`` by default, the server's
  `missing_arguments` convention, where drf-mcp answered an `input_serializer`
  field left out as `Invalid arguments` with the same `validation_error` detail.
  A call that also leaves out the read of the tool's target lookup is answered
  naming both, in the message and the detail, where drf-mcp named only the read.
  The page's list of answers that change now says so.

## [0.9.0] — 2026-11-05

### Changed

- **A list result is served as an object, under `items`, and advertised so.
  This is a wire change for a client that reads the bare array.** MCP
  2025-11-25 declares every `outputSchema` of type `"object"` and
  `structuredContent` a JSON object, and an unpaginated `LIST` tool, a `many`
  service, a `returns_many` service and a service whose output re-read is a
  `LIST` each advertised and served a bare array. Each now serves
  `{"items": [...]}`, as `structuredContent` and as the text block, against an
  `outputSchema` of `{"type": "object", "properties": {"items": <the array>},
  "required": ["items"]}`; a list that presents nothing is `{"items": []}`.
  `items` is the key the paged envelope already holds its rows under, so a
  client reads a list tool's rows at `structuredContent.items` whether it pages
  or not. A `RESOURCE_LINK` tool presenting several links keeps one link block
  per row and wraps only its `structuredContent`. The wrap follows what the
  call returns, so any tool whose result is a list or tuple is served
  `{"items": [...]}`, a presenter-less one advertising no `outputSchema`
  included: for that tool this entry is the only notice. Every `outputSchema`
  the server advertises now has a root `"type": "object"`. A client, a prompt or an
  MCP Apps view reading `structuredContent[0]` reads
  `structuredContent.items[0]` instead; a paged tool's result is unchanged.
- **A scalar result carries no `structuredContent`. This is a wire change for a
  client that reads the bare scalar there.** A tool whose spec has no presenter
  and whose service returns a bool, a number or a string advertises no
  `outputSchema`, and its result carried the bare scalar as `structuredContent`,
  which MCP 2025-11-25 declares an object. The result is now the text block
  alone, carrying the scalar as JSON; MCP makes `structuredContent` optional
  when no `outputSchema` is declared. A client reading the value parses
  `content[0].text` instead. The rule is the payload's shape, not the
  listing: `structuredContent` is left out only when the payload, after a list
  is wrapped under `items`, is not an object, so a tool registered with
  `include_output_schema=False` still carries `structuredContent` for an object
  result.

## [0.8.1] — 2026-11-04

### Changed

- **A tool's server arguments are checked against what its spec declares to the
  call.** `django-service-specs` 0.26.0 lets `apply_server_arguments` and
  `server_owned_keys` read a Validator declaring `parameters(self, *,
  call_context=None)` as it declares itself to a call, and every `tools/call`
  route now hands them the call's `call_context`: the plain and streamed
  handlers on both transports, task creation, an answer resuming a waiting task
  and the in-process `call_tool`. The binding's values are laid under the dict
  the call is admitted and dispatched with, so a value the call's declaration
  refuses raises `ImproperlyConfigured` on the call, where it reached dispatch and
  was answered as the caller's invalid argument. The names an
  `AdditionalInputRequired` may ask for are read the same way, so a top-level
  field a Validator declares only to the call, under a registered seed's name,
  can be asked for, where it was refused as a name the server fills. Registration
  and the listing read the declaration made to no call, as before.
- **`django-service-specs` floor raised to 0.26.0**, the release that gives the
  kernel's readers `call_context=`. It also carries 0.24.0 and 0.25.0; among what
  their changelogs name, `PydanticValidator` hands a service declaring `data` the
  model instance rather than a dict of its fields. 0.25.0 also asks the caller for
  a read a provider requires itself: `tools/list` marks it required, and
  `register_tool` refuses `server_arguments` that withhold it with
  `ImproperlyConfigured`.

## [0.8.0] — 2026-11-03

### Added

- **`transition_task` takes `input_round`.** The round is set with the transition, in
  the same save, and left out it stays as it stands, where every other keyword left out
  clears its field; a refused transition sets no round. The package's own park now
  makes one read and one save through it, where it made three reads and two saves,
  saving the round and the status separately.

### Fixed

- **A late answer no longer resumes a task waiting on the next question.** A
  `tasks/update` slow in admitting its answer, whose duplicate had meanwhile resumed
  the task and whose worker had parked it again on the next round, found the task
  waiting and resumed it: the new question was wiped, the task was queued a third
  time, and the service ran again only to ask it once more. An answer now resumes a
  task only while it waits on the round and the requests the update read, and
  otherwise saves and queues nothing.

## [0.7.0] — 2026-11-03

### Added

- **A task whose service asks for input waits for the answer.** A service raising
  `AdditionalInputRequired` inside a task completed it with an `isError`
  `input_required` result, and nothing ever moved a task to `input_required`, so
  `tasks/update` was unreachable. When the request that created the task declared form
  elicitation, the worker now parks the task in `input_required` with the question in
  `inputRequests`, under a key of its own per question (`additionalInput-1`,
  `additionalInput-2`). `tasks/update` answering it merges the answer into the task's
  arguments as a retry's answers merge at task creation, asks the tool's scope gate
  and the spec's permissions on the merged arguments, charges the rate limits once for
  the round, and queues the task again; the worker re-runs the service with the
  answer. A caller refused or over its limit gets the error and the task keeps
  waiting; a declined or cancelled answer completes the task with the inline refusal.
  `MAX_INPUT_ROUNDS` bounds the exchange as inline, and the round is kept on the task,
  so an answer arriving after `INPUT_REQUEST_TTL_SECONDS` still resumes it. A task
  created by a request that did not declare form elicitation, or before this release,
  completes as before. Only a task the package parked is resumed: a task parked
  through `transition_task` under the caller's own keys is answered as before, the
  answers kept and the task `working` once none is outstanding, with nothing queued,
  charged or merged. An answer resumes a task only while it is still waiting, so a
  `tasks/cancel`, or a duplicate `tasks/update`, landing while the answer is admitted
  is not undone. `TaskRecord` gains `can_elicit` and `input_round`, which
  `DjangoCacheTaskStore` persists; a custom `TaskStore` should persist both. One
  dropping `can_elicit` never parks its tasks; one dropping `input_round` parks every
  round under `additionalInput-1`, reusing a key the spec forbids reusing, and leaves
  `MAX_INPUT_ROUNDS` unbounded.

### Fixed

- **A refusal on the task path is answered inside an `mcp.tools.call` span.** Task
  creation opened no span, so a `tools/call` that would run as a task and was denied,
  rate-limited or carried a declined or cancelled `inputResponses` was answered with no
  trace, where the inline call answers each inside `mcp.tools.call`. Task creation now
  runs from the scope gate on inside that span, sync and async; a call that becomes a
  task is traced at its creation and again at its run in the worker.

## [0.6.0] — 2026-11-03

### Changed

- **A resource whose path holds `$` is refused by `well_known_route`.**
  `ProtectedResourceMetadataView.well_known_route` (and so `MCPServer.well_known_urls()`)
  raises `ImproperlyConfigured` naming the resource when its percent-decoded path holds
  `$`, raw or encoded as `%24`, beside the `<` and `>` refusal. Django's `path()` matches
  a `$` literally, but its URL check flags a route ending in one as a leftover regex
  anchor (`2_0.W001`).

### Fixed

- **A retry that runs as a task carries its merged `inputResponses`.** A `tools/call`
  carrying `inputResponses` that ran as a task recorded the arguments as sent, with or
  without a valid `requestState`, so the worker ran without the answers and completed
  with an `isError` `input_required` result. Task creation now merges the answers as the
  inline call does, after the scope gate: the binding's `server_arguments` win over an
  answer, the spec's checks are asked on the merged arguments (a streamed call's
  pre-flight admission stands only when nothing was merged), and a declined or cancelled
  answer is charged once and creates no task. The merged arguments stay in the task's
  record for its TTL, like any other argument.

### Documentation

- **The authentication page says how the well-known route treats `%2F` and a trailing
  slash.** The percent-decoding turns `%2F` into `/`, as Django's `path_info` does, so a
  resource path holding one is fragile behind front servers that reject it or keep it
  encoded. Two servers whose resources differ only by a trailing slash share the
  slash-stripped route: the first in the URLconf answers it and the second server's
  client must discard that document (RFC 9728 3.3), so give two servers distinct paths.
  The tasks section of the concepts page says a worker never asks the user, and that a
  retry's answers arrive in the task's arguments.

## [0.5.0] — 2026-11-03

### Added

- **`MCPServer.well_known_urls()` serves the protected-resource metadata where RFC 9728
  puts it.** It returns the route for a project's root URLconf, at the location RFC 9728
  3.1 defines: the origin, then `/.well-known/oauth-protected-resource`, then the
  resource's path (`/.well-known/oauth-protected-resource/mcp/` for
  `https://example.com/mcp/`). This is where an MCP client looks when a 401 carries no
  `resource_metadata`. The route is built from the `resource` the backend's metadata
  names, so the document always matches the URL it is served at. The route under the
  mount stays. A server with no backend, or with a backend whose `resource` is not an
  absolute http(s) URL (such as `AllowAnyBackend`), is refused with
  `ImproperlyConfigured`. A resource whose path ends in a slash also answers without
  it, since `@modelcontextprotocol/sdk` strips that slash when it builds the URL (a 404
  under `MIDDLEWARE=[]` otherwise). The route is built from the percent-decoded resource
  path, as Django resolves it, so `https://example.com/caf%C3%A9/mcp/` answers at its own
  well-known URL. The route itself is public as
  `ProtectedResourceMetadataView.well_known_route(resource)`: it returns the
  root-URLconf route for one resource URL, and refuses with `ImproperlyConfigured` a
  `resource` that is not an absolute http(s) URL with a host and no fragment, a path
  holding `<` or `>` (raw or encoded), and a path whose percent-encoding is not valid
  UTF-8. The `invoicing` example mounts `*server.well_known_urls()`.

### Changed

- **`audience_matches` accepts a token audience that is one URL or a sequence of them.**
  It is true when the expected URL is a member, each member compared exactly; `None` or
  an empty sequence matches nothing. `TokenInfo.audience` widens to
  `str | Sequence[str] | None` to match, so a backend passes a JWT `aud` array or
  django-oauth-toolkit's `AccessToken.resource` list on as it is. A task created from
  such a token keeps the audience for its worker, and the task record holds it as a
  tuple.
- **`register_ui_resource` refuses a templated `uri=`.** A `{var}` in a view's URI raises
  `ValueError` naming the URI. A host fetches a view once by the exact URI a tool's `ui=`
  link names and expands nothing, so a templated view was a resource no host could ask
  for; register one view per URI. A tool's `ui=` link to a templated URI finds no view
  and is refused as before. `ResourceRegistry.register` refuses any binding with the view
  mime type and a templated URI the same way, however it arrives: a binding built by hand,
  and `register_resource(..., mime_type="text/html;profile=mcp-app")` with a `{var}` in
  `uri_template`, which 0.4.0 accepted. A view is concrete however it is registered, so
  the ambiguity refusal on a `ui=` link is reachable only through a data resource's URI
  template; register a view with `register_ui_resource`.

### Fixed

- **A control character is no part of a URI template variable.** A `{var}` matched any
  character but `/`, so `invoices://7\n` read as `pk="7\n"` and `reports://\n` matched
  `reports://{report_id}`. A URI holding a control character (C0, DEL, C1) now matches
  no template: `resources/read` answers it as an unknown resource (`-32602` under
  `2026-07-28`, `-32002` under `2025-11-25`), sync and async, and a subscription leaves
  it out of the granted set. Printable characters, spaces and non-ASCII included, are
  unaffected.

### Documentation

- **Authentication: a token may name several resources, and where a client finds the
  metadata.** django-oauth-toolkit's own audience rule is looser than the MUST: an empty
  `resource` is unrestricted and the default validator matches by prefix, and the
  backend's `audience_matches` call is what restores the exact rule. A new section,
  "Where a client finds the metadata", covers the challenge's pointer, the well-known
  location, and the root URLconf line.
- **A backend is constructed by the project.** The `MCPAuthBackend` docstring no longer
  says a backend must be constructible without arguments: the project constructs it and
  passes it as `auth_backend=`. The `SelfChecking` docstring counts three methods.
- **The quickstart shows one whole `2026-07-28` sessionless `tools/call`**: the headers
  and `params._meta`.
- **A view link can be wrong four ways.** Concepts and the `build_ui_tool_meta` docstring
  add the ambiguity through a data resource's template, and the interactive-view recipe
  says what happens to a templated view.

## [0.4.0] — 2026-11-02

### Changed

- **A tool linked to a view by a URI its template splits more than one way names the tool.**
  `register_tool(ui=UIToolMeta(resource_uri=...))` resolves the URI at registration, and
  with a view registered at `ui://{a}-{b}` a link to `ui://x-y-z` raised the registry's
  ambiguity message, which does not say which tool asked. It now raises
  `Tool 'name' links to 'ui://x-y-z', which a registered resource's URI template splits
  more than one way`, with the registry's message in the parentheses and as `__cause__`,
  and ends by advising to name the view by its exact URI. The template may be a data
  resource's as well as a view's, since the link resolves against every registered one.

### Fixed

- **A streamed `tools/call` that runs as a task resolves a seed a check names once before
  the worker.** Task creation takes the streamed pre-flight's admission, which was made on
  the same arguments, where it used to ask the spec's checks again without it, so the seed
  resolved in the pre-flight and again at task creation. A task-mode call now resolves the
  seed once before the worker, at the pre-flight when it streams and at task creation
  otherwise, and once in the worker. The sync `handle_tools_call`, which has no
  pre-flight, asks the checks as before.

## [0.3.0] — 2026-11-02

### Changed

- **A resource URI its template splits more than one way is refused, not guessed at.**
  Each `{var}` matches one or more characters other than `/`, so where the text between
  two variables also occurs inside a value, `things://{a}-{b}` fits `things://1-2-3` as
  `a="1-2", b="3"` and as `a="1", b="2-3"`, and a read used to pick the first silently.
  `resources/read` now answers such a URI `-32602` in every protocol version, naming the
  template and two of its splits with the URI in `data`, and a subscription leaves it out
  of the granted set. Nothing is refused at registration: the template keeps serving every
  URI it splits one way (`files://{name}.{ext}` still serves `files://report.pdf`).
  `ResourceRegistry.resolve` raises `ValueError` for such a URI. Templates now match the
  whole URI, so a concrete URI no longer matches with a trailing newline appended.

### Fixed

- **A streamed `tools/call` asks the spec's checks once, and resolves each seed a check
  names once, unless it also runs as a task.** The stream's pre-flight made the kernel
  admission and discarded it, so the handler admitted the call a second time: the checks
  ran twice and a registered seed one of them names resolved twice. The pre-flight now
  hands its admission to the handler, which runs the call under it, as a plain call does.
  A retry that carries answers
  (`inputResponses` or `requestState`) changes the arguments the checks were asked on, so
  it is admitted afresh. A denied call is still a `403` with its `WWW-Authenticate`
  challenge. This corrects the 0.2.0 note that a call streaming progress resolves the seed
  once more, except for a streamed call that runs as a task: task creation admits it again
  without the pre-flight's admission, so a seed a check names resolves once in the
  pre-flight, once at task creation, and once in the worker.

- **A question an `AdditionalInputRequired` asks is checked against the parameters the
  call itself declares.** From `django-service-specs` 0.23.0 a Validator may declare
  `parameters(self, *, call_context=None)`, and dispatch validates under the call's
  context. The names a client may answer under were read from the parameters asked with
  no context, so a Validator that leaves a name out inside a call was asked for that name
  anyway, and the answer was then refused as an unknown argument. The question is now
  answered as an internal error (`-32603`), as one for an undeclared name is. A resource read and
  a watch likewise read the URI's variables under the call's own context; registration
  and the advertised input schema still ask without one, as the kernel's own schema does.

## [0.2.0] — 2026-11-02

### Changed

- **Requires `django-service-specs` 0.23.0.** The floor moves from 0.20.0, and the
  kernel's `ServiceSpec` now refuses, when it is built, a nested selector seat
  (`instance_selector_spec`, `collection_selector_spec` or `output_selector_spec`)
  whose `SelectorSpec` declares `permissions`: the service's own `permissions`
  decide the call, so a seat declares none. From 0.23.0 `check_seeds` also reads the
  signatures of a spec's preconditions, affordance conditions, output selector and
  `extend_queryset`, so `register_tool` refuses, with `ImproperlyConfigured` at
  registration, a spec whose callable names a seed nothing fills (a precondition
  `def _check(*, frozen)` with no `frozen` seed registered); such a spec already
  failed on every call. The kernel's changelog for 0.21.0 to 0.23.0 lists the rest,
  among them that a `parameters` override on a `ServiceSpec` or `SelectorSpec`
  subclass must accept `call_context`, and that the kernel's translation catalog
  loads only when `"django_service_specs"` is in `INSTALLED_APPS` (it runs unlisted).
- **A registered seed a spec's check names resolves once per call.** A check
  method may name a seed in the server's `pool_seeds=` as a keyword. The server
  asks a kernel spec's checks before it charges the call, through the kernel's
  `check_call`, and now hands the values those checks were offered on to
  `dispatch` as `seeds=`. So the check and the service or selector see one
  object, and the seed's resolver runs once rather than twice. This holds on
  `tools/call` and `resources/read` on both endpoints, on `call_tool` and
  `acall_tool`, and on a task's worker. A call streaming progress resolves it
  once more, in the pre-flight that asks the checks before the stream opens,
  and a task-mode call once when the task is created and once in its worker.
  A call whose arguments fail their shape, a `many` call with a refused row,
  and a check raising a refusal that is no denial are answered as before and
  hand dispatch no values, since its grant there is not the one the checks
  returned. A failed shape still
  resolves the seed once, for the judgment on no arguments; a refused row and
  a refusal that is no denial resolve it twice, as dispatch asks the checks
  again.
- **A `many` tool's rows ask only what the caller must send.** The `inputSchema` is
  the kernel's `spec_caller_input_schema`, so a row field a typed `input_data`
  always fills is no longer offered, one it may fill (declinable, or any field
  beside an untyped `input_data`) is no longer required, and a row left requiring
  nothing writes no `required`. The top level is unchanged: what the server fills
  is withheld and what a provider may fill is relaxed, as before.

## [0.1.0] — 2026-10-29

### Added

- **`bearer_challenge`.** `django_spec_mcp.auth.bearer_challenge(*,
  resource_metadata_url, scopes=None, error=None)` builds the `WWW-Authenticate`
  value of a 401 or an insufficient-scope 403: the realm, then `resource_metadata`,
  `error` and `scope`, in the order a client reads them. A backend of a project's
  own returns it from `www_authenticate_challenge`, and `AllowAnyBackend` does.
  `resource_metadata_url` has no default, because it is the pointer a client
  follows to find the authorization server and a challenge without it fails
  with no error on either side; `None` says a backend has no metadata to point at.

- **Kernel specs register as tools and resources.** `MCPServer.register_tool(spec, *, name, ...)`
  takes a `django_service_specs` `ServiceSpec` or `SelectorSpec`, and the spec's
  class decides whether it is a service tool or a selector tool;
  `MCPServer.register_tools(registry, *, overrides=)` registers every entry of a
  kernel `SpecRegistry`; and `register_resource` takes a kernel `RETRIEVE`
  `SelectorSpec` positionally. The call runs through the kernel's
  `dispatch` / `adispatch` with the token's user as the principal and the request,
  carrying the token as `request.mcp_token`, in `call_context`; the advertised
  schemas are the kernel's, so a service tool's arguments sit at the top level
  with no `data` key. A refusal the kernel raises on a tool call is answered:
  `-32006` for a principal its checks deny (`NotPermitted`) or that is
  deactivated (`PrincipalUnavailable`); an `isError` `validation_error` result
  for arguments it refuses (`InvalidArguments`, or any other `DispatchError`) and
  for a service's own `ServiceValidationError`; MRTR's `input_required` for an
  `AdditionalInputRequired`; and an `isError` `service_error` result for any
  other `ServiceError`, carrying the `code` an `ActionUnavailable` declares.
  `scopes=` gates a tool or resource on every scope it
  names, answering `-32006` with `requiredScopes`; a `KernelToolBinding` or
  `KernelResourceBinding` built by hand derives the same gate from its own
  `scopes`, and refuses `scopes=()`. Registration refuses a spec
  that is not a kernel spec, a knob of the other kind of tool, `scopes=()`,
  `UnknownArguments.PASSTHROUGH`, a resource's `uri_template` variable that no
  read or shape of the spec declares or that the server fills (a reflected read, or
  a key a typed `kwargs=` provider declares, unless its type admits `UnsetType`), each named in the error.
  A spec declaring `permissions=None` is refused under
  `REQUIRE_TOOL_PERMISSIONS`; with the setting off it registers with an
  `UnguardedToolWarning` and is called without a permission check, under a
  kernel `Grant` minted per call for that spec and principal. Only
  `register_tool` and `register_resource` grant, since a kernel `SpecRegistry`
  refuses such a spec before `register_tools` sees it; a kernel binding built
  by hand and passed to
  `server.tools.register` or `server.resources.register` is never granted, so
  the kernel refuses its unguarded spec at the call.
  A kernel tool's `inputSchema` leaves out every key the server fills, through
  its own pool seeds or a typed `kwargs=` or `input_data=` provider that always
  fills it, and offers without requiring a key a provider may fill; a paged
  tool's shapes say they apply to each item in the server's
  `AgentConventions.query_param_on_pages` wording. A `many` or `returns_many`
  service declared `allow_none` advertises an `outputSchema` of
  type `"array"` and serves `[]` when it presents nothing.
- **Listings are filtered by a kernel spec's checks.** With
  `FILTER_LISTINGS_BY_PERMISSIONS` on, a kernel binding is listed only to a
  caller its spec's checks admit, asked with no arguments through `authorize`
  and, for a create, through `authorize_scope` of `None`. A check that cannot
  answer without the call's arguments hides that binding alone, and
  `always_listed=True` keeps it visible.
- **A kernel spec's checks answer before the charge.** They are asked before
  the rate limit is charged, on `tools/call`, `acall_tool` and
  `resources/read`, so a caller they refuse is answered `-32006` uncharged;
  `call_tool` raises the denial (`NotPermitted`, or `PrincipalUnavailable` for a
  deactivated principal) before it checks the arguments. A hand-built binding
  that declares a task policy asks them before it creates a task, and its
  worker asks them again. They are shown the arguments as the kernel's argument
  check reads them, `"8"` for an `integer` as `8`, and are asked once per call
  whose arguments pass that check, twice when the call streams progress (only
  the async transport streams).
- **A call failing the argument check is judged as a listing judges the
  spec.** Its checks are asked on no arguments. Refused, it is `-32006` before
  the charge; admitted, a tool call is told which argument is wrong after the
  charge. A `many` call whose rows alone are refused keeps the answer its
  checks gave the rest of its arguments; admitted, its checks are asked twice,
  or three times when it streams. A `many` call whose Validator refuses some rows
  and also the list itself, a length cap say, is answered the `validation_error`
  result: the rows keyed by index, the list's own message under
  `non_field_errors`.
- **A streamed denial is a `403`.** A streamed `tools/call` whose spec's
  checks deny the caller is answered `403` with a challenge, as the same call
  without a progress token is, and a `ServiceError` a check raises on a streamed tool call is
  an `isError` result inside the stream, as on a plain call.
- **Completion is judged as the listing judges.** `completion/complete` of a
  kernel resource asks the spec's checks on no arguments before its rate limit.
  A check that refuses or raises on no arguments, a `ServiceError` included,
  refuses it with `-32006`; a configuration error a check raises
  (`ImproperlyConfigured`) fails the completion, as it fails the listing.
- **Resource reads answer an invalid URI variable.** An admitted reader of a
  URI whose variable fails the argument check is answered `-32602` with message
  `Invalid arguments` and the kernel's detail in `data`; `INCLUDE_VALIDATION_VALUE`
  adds the variables sent under `data.value`. The checks are shown the
  variables read as the spec's types, `true` for a `boolean` as `True`.
- **A kernel resource is watchable only by a caller who may read it.** Its
  spec's checks are asked as the read asks them.
- **A kernel tool's question is checked against the names it takes.** An
  `AdditionalInputRequired` asking for a property that the spec does not declare,
  or that the server fills for the call (a `server_arguments` name, a pool seed or
  a key a provider always fills), is answered `-32603` naming the property and the
  names the tool does take, instead of being put to the user whose answer the call
  would then refuse, drop or replace. `build_requested_schema` takes the names as
  `admitted=`; `None`, the default, asks nothing of them.
- **Kernel tool registration rules.** A kernel `LIST` tool registered without
  `paginate=True` warns `UnboundedListWarning`, and `REQUIRE_LIST_PAGINATION` refuses it. A paginated
  `LIST` whose spec declares a read named `page` or `limit` is refused, since
  pagination takes both names from the arguments before the selector runs. A
  presenter whose audience markings cannot be projected is refused, naming the
  tool. `display_name` and `display_description` are labels for in-process
  consumers, never sent on the wire. `UndescribedToolWarning` and
  `UnboundedListWarning` raised while registering a kernel spec with
  `register_tool` or `register_tools` name the line that registered it, not a
  line inside django-spec-mcp, so a warnings filter keyed on the registering
  module matches them.
- **A kernel spec whose declaration cannot hold is refused at registration, and
  a kernel tool names the arguments a call left out.** `register_tool`,
  `register_tools` and `register_resource` ask the kernel's `check_seeds` with
  the server's `pool_seeds` and refuse, naming the tool or resource, a spec no
  call could run as written: a parameter named like a registered seed or the
  call's own `request` or `view`, a positional-only parameter with no default, a
  keyword the callable requires that nothing fills, and an optional read over a
  keyword the callable requires, rather than listing a tool or resource every
  call to which fails, or every call leaving the read out. A read always sent
  is checked as required and never refused as optional: one the tool's
  `server_arguments` binds a value to, and one a resource's URI template
  names, which every read fills. A kernel tool
  call refused for leaving arguments out is answered in the server's
  `AgentConventions.missing_arguments`, ``Missing required argument(s): `pk`.``
  by default, read off the kernel's `InvalidArguments.missing`, with the per-field
  detail as before. That includes a field the spec's Validator declares.
- **An unpaginated kernel `LIST` tool is held to the row ceiling.** Its own
  `max_page_size`, deferring to the server's `MAX_PAGE_SIZE`, is the most rows
  one result carries. A result over it is refused as `result_too_large` rather
  than truncated, since an unpaginated payload carries nothing to say rows were
  dropped. One row past the ceiling is read, as a `LIMIT` on a QuerySet and a
  slice of any other iterable, so a table is not fetched whole to be refused.
  A disabled ceiling serves the result whole.
- **A kernel tool's operation conditions are asked at list time with the seeds
  its call resolves.** `tools/list` resolves the server's `pool_seeds` per
  conditioned kernel tool against that tool's own `call_context`, as the call
  does, so a seed whose resolver declares `request`, `view` or `call_context`
  reads what the call hands it. A registered seed's resolver runs once per
  conditioned kernel tool per listing, as it runs once per call, so a seed that
  queries is paid for per tool.
- **A presenter refusing a caller's shape is the caller's `validation_error`.** A
  `ServiceValidationError` a kernel tool's presenter raises while rendering is
  answered as an `isError` `validation_error` naming the `shapes` the caller sent,
  with the server's `query_param_on_pages` sentence on a paged tool, on the wire
  and from `call_tool` alike. With no shape sent, a `null` one or one the server's
  `server_arguments` answers for, the error is the server's and is raised as before:
  a `-32603` on the wire. Anything else a presenter raises stays the server's.
  A kernel resource answers the same refusal of a shape its URI carried as the
  `-32602` `Invalid arguments` its shape check gives that variable, keyed by it,
  or by `non_field_errors` when the URI carries several; with no shape in the
  URI it is raised.

- **A kernel tool can run as a task.** `register_tool` and `register_tools`'
  `overrides` take `task_policy=` for a kernel `ServiceSpec` or `SelectorSpec`:
  `FORBIDDEN`, the default, never runs it as one; `OPTIONAL` answers a
  client that declared the tasks extension with a task handle and runs inline for
  one that did not, and `REQUIRED` refuses the latter `-32021`, or `-32603` on a
  server with no task store and executor. The `scopes=` gate and the spec's own
  `permissions` are asked before the task is created, so a refused caller queues
  nothing, and the tool's rate limits are charged once, there. The worker runs
  the call, under either policy, through the kernel's `dispatch`, under the server's `pool_seeds` and
  `conventions`, asking the spec's permissions again and handing a service that
  declares `progress` the task's reporter, so its reports reach `tasks/get`.
- **A kernel resource can serve a document or bytes.** `register_resource`
  takes `encoding=` and `mime_type=` and applies them to
  what the spec's presenter returns, or its selector's value when it declares
  none. `ResourceEncoding.JSON` stays the default.
  `ResourceEncoding.TEXT` serves a presented `str` verbatim, so a presenter
  rendering the row as Markdown pairs with `mime_type="text/markdown"`, and
  `ResourceEncoding.BLOB` base64-encodes presented `bytes`, `bytearray` or
  `memoryview`, a strided one included, into the `contents` entry's `blob`, with
  no `text`. The mime type is advertised as given in `resources/read`,
  `resources/list` and `resources/templates/list`, and never inferred from or
  checked against the encoding, so `TEXT` under the default `application/json` serves a `str` that
  is already JSON as it is, as it does on a view resource. `TEXT` and `BLOB` are
  refused at registration, naming both, beside a spec declaring `affordances` or
  `allow_none`, since neither an object carrying affordances nor the `None` a
  missing row presents as is a document or bytes. A presented value of the
  wrong type is a `-32603` naming the presenter, the result ceiling and the cache
  hints apply as they do to JSON, and a presenter refusing a shape the URI
  carried, or a missing row, are answered as on a JSON resource. A
  `KernelResourceBinding` built by hand is encoded by its own `encoding` and
  `mime_type`, as a registered one is. A kernel resource and a view encode
  through one step, so the two cannot drift.

### Changed

- **A mounted server needs an `auth_backend=`.** A server built without one used to
  get `DjangoOAuthToolkitBackend`; no backend ships that verifies tokens now, and
  falling back to `AllowAnyBackend` would answer every caller. `MCPServer(...)`
  still builds without one, and so does the in-process route, which never
  authenticates, but `urls` and `async_urls` raise `ImproperlyConfigured` naming
  the server, so `manage.py check` reaches it. `MCPServer.auth_backend` is `None`
  for a server built without one.

- **The MCP endpoint and the protected-resource metadata view are plain Django
  views**, no longer DRF viewsets, so **no `REST_FRAMEWORK` setting reaches them**:
  a project's `DEFAULT_THROTTLE_CLASSES`, `DEFAULT_AUTHENTICATION_CLASSES`,
  renderers and `EXCEPTION_HANDLER` stop applying to the endpoint. The package's
  own rate limits, `rate_limits=` on each tool, resource and prompt, are what
  limit a caller, and `MCPAuthBackend` is the only authentication. An auth backend
  answers an unauthenticated caller by returning `None`, which is the `401` with
  its challenge: an exception it raises from `authenticate` is no longer rendered
  by DRF, and nothing maps it in DRF's place. Django's `PermissionDenied` and
  `Http404` raised there render as Django's own HTML `403` and `404` pages, and
  any other exception, an `AuthenticationFailed` included (a `403` reading
  `{"detail": ...}` until now), is a `500`. What a client
  sees changes in a few places: `OPTIONS` answers `200` with `Allow` and an empty
  body, where it served DRF's metadata, the class docstring included; `Allow` is
  sent on a `405` and an `OPTIONS` answer only; a method the endpoint does not
  route is a `405` with an empty body rather than a JSON `detail`; a `?format=`
  query is ignored rather than answered `404`; and the async endpoint serves an
  `Accept` naming only `text/event-stream`, the header the spec tells a client to
  send for the GET stream, which was refused with a `406`. The sync endpoint,
  which never streams, answers a `GET` or `HEAD` with its bodyless `405` whatever
  the `Accept`, where one naming only `text/event-stream` was a `406`. The `406`
  for an `Accept` admitting nothing the endpoint answers with is kept, as are the
  CSRF and login-required opt-outs, and it now follows Django's reading of the
  header. So an `Accept` of `application/json;q=0, text/event-stream`, which
  was served a `200`, is a `406` from the sync endpoint wherever Django reads a
  `q` of `0` as declaring JSON unacceptable, as Django 5.2 does, since JSON is
  all that endpoint answers with; Django 4.2 ignores the `q` and still serves it. The `406` body and the
  metadata document are serialized with `json.dumps` defaults, so they carry
  `", "` and `": "` separators and escape non-ASCII characters, where DRF wrote
  them compact and in UTF-8. `request.user` and `request.auser()` are the
  bearer token's principal from the moment the request authenticates, so no
  check ever judges the user a session cookie names, and the auth
  backend is handed an anonymous request whatever the cookie says.
  The classes are `StreamableHttpView`, `AsyncStreamableHttpView` and
  `ProtectedResourceMetadataView`, in `transport.streamable_http_view`,
  `transport.async_streamable_http_view` and
  `auth.protected_resource_metadata_view`, and they carry no routing map:
  `as_view` takes only the collaborators as keyword arguments, each view
  answers `post`, `get` and `delete` (`get` alone on the metadata view) by its
  own method, and the function `as_view` returns carries Django's `view_class`
  and no `actions` or `cls`.
- **`django-service-specs` 0.20.0 is the floor.** Its root holds every kernel name
  this package reads, among them the `check_seeds` registration asks, the
  `InvalidArguments.missing` a missing-argument message is worded from, and the
  `check_permissions` and `sync_answer` a prompt's or a view's checks are held
  to. It
  reserves `shapes` as a pool name, so a `PoolSeeds` entry named `shapes` is
  refused when it is built, as one named `user` is.
- **The package is `django-spec-mcp`, imported as `django_spec_mcp`.** Every
  import of `rest_framework_mcp` becomes `django_spec_mcp`, with the same module
  paths below it apart from `constants` and the modules renamed or removed in the
  entries below. The settings key is `SPEC_MCP`; a `REST_FRAMEWORK_MCP` setting
  is no longer read, and nothing warns about it, so rename the key. The
  `serverInfo.name` default is `django-spec-mcp`, and the logger and tracer names
  follow the import package.
- **`rest_framework_mcp.constants` has no counterpart.** Its enums and constants
  are importable from `django_spec_mcp.types`, each from a module of its own
  (`django_spec_mcp.types.json_rpc_error_code` for `JsonRpcErrorCode`), and the names the
  root exported from it still are. `UnknownArguments` and `RESERVED_POOL_SEEDS`
  were re-exports of names `django_service_specs` defines: import both from it.
  `ArgumentBinding` has no counterpart, as **Removed** says.
- **Every name stored outside the process is new**: the cache and Redis
  prefixes are `spec-mcp:session:`, `spec-mcp:task:`, `spec-mcp:sse`,
  `spec-mcp:sse-replay`, `spec-mcp:sub`, `spec-mcp:rl`, `spec-mcp:rl-sw` and
  `spec-mcp:rl-tb`, and elicitation state is signed with a new salt. **The first
  deploy therefore drops every live session, in-flight task, rate-limit window and
  pending elicitation**: clients start a new session, and a pending elicitation is
  asked again.
- **A prompt's `render` and a completer declaring `request` receive the
  transport's Django `HttpRequest`**, the one a kernel tool's spec finds in its
  `call_context`, with the caller's token on it as `request.mcp_token`; they
  received a DRF `Request` before. A callable reading `request.data` reads the
  prompt's arguments by name instead, and a completer reads what was typed from
  `value` and the client's resolved siblings from `arguments`. `request.GET` is
  the MCP endpoint's own query string, and there is no `request.query_params`.
  `request.user` is the token's principal, as before, and never a session
  cookie's user: `AnonymousUser` when the token names no one. Declare `user` or
  read `request.user`, either works: a `user` seed is that same principal, so
  for a token naming no one it is now `AnonymousUser` rather than `None`, and a
  render testing `user is None` reads `user.is_authenticated` instead. The same
  holds for a kernel tool's and a kernel resource's
  `call_context["request"].user`. A pool seed declaring `request` is handed the
  same `HttpRequest` on `resources/read` of a view, one registered with
  `register_ui_resource` or a `ResourceBinding` built by hand. Such a read's
  answer is otherwise unchanged.
- **An in-process call never writes its user to a request it is handed, and
  shares everything of the body with it.** `call_tool` and `acall_tool` work
  on a copy of `request=` whose `user` is the `user=` the call runs as, so a
  view handing its own request keeps serving as its user after the call, and
  concurrent calls sharing one request each see their own. The copy's body,
  its stream and whatever has been parsed from them (`POST` and `FILES`, the
  upload handlers they are parsed with, and the encoding they and `GET` are
  decoded with) are read and written on the handed request itself, so a spec
  reading `request.body` caches it for the caller, a spec draining the stream
  drains it for the caller, and a body no spec reads is left unread, exactly as
  if the request had been handed over. Upload handlers Django initialises
  during a call are bound to the handed request, so a handler reading
  `self.request.user` reads the caller's. Every other attribute starts as the
  very object the handed request holds: one a spec sets or deletes is rebound
  on the copy alone, and one the caller sets afterwards is not seen by it, but
  an object a spec mutates through one, such as `META` or the session, is the
  caller's. The copy is an instance of a
  subclass of the handed request's class under the same name, so `isinstance`
  holds where `type(request) is WSGIRequest` does not, and it does not pickle.
  A DRF `Request` is copied with the `HttpRequest` it wraps, whose `user` its
  setter would otherwise write through to, and shares its parse cache with the
  handed one, so `request.data` parsed by a spec is the caller's `data` rather
  than a consumed stream to parse again. `acall_tool` used to hand the request
  itself through, and sync `call_tool` handed a kernel tool's spec a request
  whose `user` could name someone other than `user=`, or `None` when no request
  was handed, where it now synthesises one bearing `user=` as `acall_tool`
  does.
- **Only Django's `PermissionDenied` is a denial.** A
  `django.core.exceptions.PermissionDenied` raised from inside a permission
  check is answered `-32006` under a `403` with its challenge, as before. DRF's
  `rest_framework.exceptions.PermissionDenied`, which is not a subclass of it,
  is no longer recognised: it reaches the transport's backstop as any other
  exception does, and is answered as a server error, `-32603`, logged at
  `ERROR`, where it was a `403` and `-32006`. A check that raised DRF's class
  returns `False` or raises Django's instead.
- **A completer receives a sibling argument named `serializer`.** The arguments
  a client resolved reach a completer's keyword pool under their own names, less
  the kernel's `RESERVED_POOL_SEEDS`, and `serializer` is no longer stripped
  beside them, so a completer declaring `serializer` is handed the client's value
  of that name like any other. The transport's own `request`, `user`, `value`
  and `arguments` are still written over a sibling of the same name.
- **A prompt or a view is guarded by kernel checks and a scope gate.**
  `register_prompt`, `@server.prompt` and `register_ui_resource` take
  `permissions=`, a list of kernel `PermissionCheck`s each asked
  `has_permission(principal, binding)`, and `scopes=`, the scope gate a tool
  takes, asked first. A deactivated principal is refused as a spec's dispatch
  refuses one, and the same judgement answers the listings, `prompts/get`,
  `resources/read`, `completion/complete` and a subscription. In a filtered
  listing a check that raises hides only its own prompt or view, as a kernel
  spec's check that raises hides only its tool, while an `ImproperlyConfigured`
  fails the listing as it fails the call. A prompt
  registered with neither is refused, or warned about with
  `REQUIRE_TOOL_PERMISSIONS` off, in a message that names both and no DRF
  permission classes. Registration holds `permissions=` to the kernel's own rule
  for a spec's, through its `check_permissions`: a string or other non-sequence,
  a class, an entry that is not a `PermissionCheck`, an `async def` on any of the
  three check methods, and an empty list, which admits everyone, are each
  refused; leave `permissions` out for no checks, or declare
  `[Unrestricted()]`. Each answer is read through the kernel's `sync_answer`, so
  a plain `def` handing back a coroutine is refused in the kernel's words, and
  one handing back an async generator, which used to be admitted because it is
  truthy and not awaitable, is refused too. A
  warnings filter or a test matching the old refusals' wording matches none of
  these.
- **A view's callable source is `render=`.** `register_ui_resource(render=...)`
  takes the zero-argument callable returning the document, where it took
  `selector=`, a name every other registration here uses for a kernel
  `SelectorSpec`'s selector. The rule is unchanged: a callable declaring a
  parameter is refused, now in a message that names it a render callable.

### Removed

- **The drf-services registrars.** `MCPServer.register_service_tool`,
  `register_selector_tool` and `register_specs`, the decorators
  `MCPServer.service_tool`, `selector_tool` and `resource`, and the `selector=`
  form of `register_resource` are gone, and so is the root function
  `register_tools(server, definitions, *, selector_defaults=,
  service_defaults=)` with the `ToolDefinition`, `ToolKind`, `ServiceDefaults`
  and `SelectorDefaults` it took. Declare each operation as a kernel
  `ServiceSpec` or `SelectorSpec` and register it with
  `MCPServer.register_tool(spec, *, name, ...)`, or a kernel `SpecRegistry` of
  them with `MCPServer.register_tools(registry, *, overrides=)`: the method
  keeps the removed function's name with a different shape, and the knobs a
  defaults record held are passed per tool, under its name in `overrides`. A
  resource is a kernel `RETRIEVE` `SelectorSpec` registered with
  `register_resource(spec, /, *, name, uri_template, ...)`, a bare callable
  included, wrapped in a `SelectorSpec` with its permissions. A
  `ResourceBinding` built by hand and passed to `server.resources.register` is
  registered unchecked, so it carries its own `permissions`.
  `django_spec_mcp.adapters` no longer exports `service_spec_to_tool` or
  `selector_to_resource`, and `django_spec_mcp.schema` no longer exports
  `build_input_schema` or `build_output_schema`: a kernel tool's schemas are the
  kernel's.

- **The drf-services bindings and the declarations they carried.** `ToolBinding`
  and `SelectorToolBinding` are gone, so every tool is a `KernelToolBinding`.
  `ResourceBinding` loses `kind`, `output_serializer` and `kwargs_provider`, and
  `QueryParam` and `UrlKwarg` go with the tool bindings' `query_params` and
  `url_kwargs`. Each is now declared on the spec: its `reads` are the arguments
  a call takes, a URL lookup among them; its `shapes` are the read-shaping
  arguments a caller may send; its presenter is what a result is rendered as;
  its `kwargs=` provider fills keys from the server's side; and a resource's
  kind is its spec's `RETRIEVE`.

- **`DRFPermissionAdapter`, `MCPPermission`, `ScopeRequired` and
  `DjangoPermRequired`.** A DRF permission class does not gate anything here,
  and a prompt or a view no longer takes a transport-only permission object
  asked `has_permission(request, token)`, nor its optional `is_listable(token)`.
  Every guard is a kernel `PermissionCheck` in `permissions=`, on the spec or on
  the prompt or view, with `scopes=` at registration for an OAuth scope gate:
  `scopes=[...]` replaces `ScopeRequired([...])`, and a check reading
  `principal.has_perm(...)` replaces `DjangoPermRequired`.

- **`ArgumentBinding`, and the root re-export of `UnknownArguments`.** A kernel
  tool's arguments always sit at the top level, so there is no binding to
  choose and no `argument_binding` to pass. Import `UnknownArguments` from
  `django_service_specs`, which defines it.

- **`TOOL_EDGE_SEEDS`, `COMPLETION_EDGE_SEEDS` and `RESOURCE_EDGE_SEEDS`.** The
  first two named what the DRF edge filled itself (`request`, `view` and
  `serializer`), and the third the one key a resource read seeds beyond the
  kernel's reserved set, `request`. A kernel spec's reads are checked against
  the kernel's `RESERVED_POOL_SEEDS` and the server's `pool_seeds` instead, and
  the kernel refuses a read named `request` or `view` when the spec is built.
  `register_resource` reserves the kernel's `CALL_SEEDS` (`request` and `view`,
  the call's own) beside them, so a URI-template variable named `request` or
  `view` is refused as a reserved transport key, in the message a `{user}`
  variable gets. Import `CALL_SEEDS` from `django_service_specs`.

- **TOON output, `OutputFormat` and the `toon` extra.** A tool result's
  `content[0]` text is always the payload as JSON, beside the same payload in
  `structuredContent`. With one format left there is nothing to choose, so
  `OutputFormat`, `encode_toon`, `register_tool(output_format=)` (and its
  `register_tools` override), `KernelToolBinding.output_format`,
  `build_tool_result(output_format=)` and the `DEFAULT_OUTPUT_FORMAT` setting go
  with it. A `tools/call` carrying `outputFormat` is no longer refused for a
  value other than `json`, `toon` or `auto`: the parameter is not read, and the
  call is answered in JSON. Nothing reads a `SPEC_MCP["DEFAULT_OUTPUT_FORMAT"]`
  left in a project's settings and nothing warns about it, so delete the key.

- **The dependencies on djangorestframework, djangorestframework-services and
  djangorestframework-dataclasses.** None is in the package's requirements or
  its lock, and nothing in it imports them, so a project that listed
  `"rest_framework"` in `INSTALLED_APPS` only for this package can drop it.

- **The bundled authorization-server pieces, `rest_framework_mcp.contrib`.** Dynamic
  Client Registration (`DynamicClientRegistrationViewSet` and its serializer and
  types), the authorization-server metadata and OpenID discovery views,
  `build_oauth_urlpatterns` with its `mcp-oauth-*` URL names,
  `check_oauth_url_shadowing`, `build_authorize_passthrough_view`,
  `AuthUserAdapter` and `SimpleJWTCookieAdapter` are gone, and so are the settings
  only they read: `DCR_ENABLED`, `DCR_INITIAL_ACCESS_TOKEN` and
  `SIMPLEJWT_ACCESS_COOKIE`. So is what fed the metadata view:
  `authorization_server_metadata()` on `MCPAuthBackend` and `AllowAnyBackend`,
  and the `AuthorizationServerMetadata` dataclass it returned, since an
  authorization server's metadata is that server's to serve. OAuth is the
  project's: run the authorization server
  you choose (django-oauth-toolkit serves its own registration and discovery
  endpoints from 3.4.0, and so does any outside identity provider), sign users in
  at its own authorize endpoint, and verify its tokens through an
  `MCPAuthBackend`. This package keeps the resource-server side: the backend
  protocol, the protected-resource metadata view and the challenge responses.

- **The django-oauth-toolkit backend.** `DjangoOAuthToolkitBackend`,
  `UnenforcedAudienceWarning` and `MountedAuthorizationServerWarning` are gone,
  with `MCPServer(resource_url=)`, the settings `RESOURCE_URL` and
  `ENFORCE_AUDIENCE` that only the backend read, and the `oauth` extra. The
  backend verified tokens by reading one authorization server's models, which is
  an OAuth implementation of the kind removed above. A project writes the backend
  for the authorization server it runs: the authentication page walks through one
  that checks a token's audience with `audience_matches` and answers its 401 with
  `bearer_challenge`. The `SERVER_INFO` keys the backend read for its metadata
  (`resource`, `authorization_servers`, `scopes_supported`,
  `resource_metadata_url` and `documentation`) are read by nothing now: a
  backend of a project's own publishes its metadata itself.

- **The refusal of settings keys drf-mcp removed in its 0.12.0.**
  `SPEC_MCP["AUTH_BACKEND"]`, `["SESSION_STORE"]` and `["AUTH_USER_ADAPTER"]` no
  longer raise `ImproperlyConfigured` at `MCPServer(...)`: no project ever set
  them under this package's settings key, so there is nothing to catch. Pass the
  collaborators to `MCPServer(auth_backend=..., session_store=...)`, as before.

- **Chain tools.** `MCPServer.register_chain_tool`, `ChainStep`, `ChainContext`
  and `ChainToolBinding` are gone, with the chain branches of `tools/list`,
  `tools/call` and the availability check. A chain ran its steps outside the
  spec dispatch every other tool goes through, so each spec-level behaviour had
  to be re-implemented for it. To run several operations as one tool, write one
  kernel `ServiceSpec` whose service calls the others, and register it with
  `register_tool`: it is judged, validated and presented like any other
  service tool, and its `atomic` flag owns the transaction.

- **The `jwt`, `spectacular`, `filter` and `oauth` extras.** `jwt` only installed
  djangorestframework-simplejwt for the cookie adapter removed above.
  `spectacular` installed drf-spectacular, which nothing here reads: a tool's
  `inputSchema` is the kernel's schema of its spec, and `@extend_schema_*`
  annotations do not reach it. `filter` installed django-filter, which the
  kernel reads: a `SelectorSpec`'s `filter_set=` runs a `FilterSet`, installed
  with `pip install "django-service-specs[filter]"`.
  `oauth` installed django-oauth-toolkit for the backend removed above.

### Fixed

- **A request with no `Authorization` header gets a challenge with no error
  code.** The `401` challenge named `error="invalid_token"` whether or not the
  request sent a token; RFC 6750 3.1 says a request lacking any authentication
  information SHOULD NOT carry one. A backend's `www_authenticate_challenge` is
  now called with `error=None` for a request with no `Authorization` header,
  and with `error="invalid_token"` for one whose header it did not accept, so a
  client's first, credential-free request reads as the cue to start the
  authorization flow. The test is the header, not its scheme: a header in a
  scheme the backend does not accept still gets `invalid_token`.
- **A `REQUIRED` tool's task runs.** The worker's run of a task went back
  through the task decision, met a context declaring no extension, and was
  refused `-32021`, so every task of a `REQUIRED` tool ended `failed` without
  running. The worker's run now enters below that decision. A client that did
  not declare the extension is still refused `-32021` by a `REQUIRED` tool.

[Unreleased]: https://github.com/Artui/django-spec-mcp/compare/v0.26.0...HEAD
[0.26.0]: https://github.com/Artui/django-spec-mcp/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/Artui/django-spec-mcp/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/Artui/django-spec-mcp/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/Artui/django-spec-mcp/compare/v0.22.1...v0.23.0
[0.22.1]: https://github.com/Artui/django-spec-mcp/compare/v0.22.0...v0.22.1
[0.22.0]: https://github.com/Artui/django-spec-mcp/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/Artui/django-spec-mcp/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/Artui/django-spec-mcp/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/Artui/django-spec-mcp/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/Artui/django-spec-mcp/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/Artui/django-spec-mcp/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/Artui/django-spec-mcp/compare/v0.15.1...v0.16.0
[0.15.1]: https://github.com/Artui/django-spec-mcp/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/Artui/django-spec-mcp/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/Artui/django-spec-mcp/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/Artui/django-spec-mcp/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/Artui/django-spec-mcp/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/Artui/django-spec-mcp/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/Artui/django-spec-mcp/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/Artui/django-spec-mcp/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/Artui/django-spec-mcp/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/Artui/django-spec-mcp/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/Artui/django-spec-mcp/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/Artui/django-spec-mcp/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/Artui/django-spec-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Artui/django-spec-mcp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Artui/django-spec-mcp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Artui/django-spec-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Artui/django-spec-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Artui/django-spec-mcp/compare/v0.0.0...v0.1.0
