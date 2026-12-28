---
paths:
  - "django_spec_mcp/handlers/**"
  - "django_spec_mcp/tasks/**"
  - "django_spec_mcp/subscriptions/**"
  - "django_spec_mcp/transport/**"
---

# How a request reaches a spec

## Which paths call the kernel's `dispatch`

Whoever adds a behaviour to specs upstream reads this table to decide where to wire it. A wrong
row has cost authorization gaps before, so a change to a path changes its row.

| Path | Runs through |
| --- | --- |
| `tools/call` (`handle_tools_call*.py`, then `run_kernel_tool*.py`) | `dispatch` / `adispatch` |
| In-process `call_tool` (`call_kernel_tool.py`) | `dispatch` |
| In-process `acall_tool` (`handle_tools_call_async.py`, then `run_kernel_tool_async.py`) | `adispatch` |
| A task's worker (`tasks/run_task.py`, which re-enters `handle_tools_call`) | `dispatch` |
| An answer resuming a task (`handle_tasks_update*.py`, then `admit_task_call.py`) | none: it asks the checks that creating the task asks, and the worker's run dispatches |
| `resources/read` of a kernel resource (`read_kernel_resource*.py`) | `dispatch` / `adispatch` |
| `resources/read` of a view (`handle_resources_read*.py`) | the bare selector, by `run_selector` |
| `prompts/get` (`handle_prompts_get*.py`) | the prompt's `render`, called directly |
| `completion/complete` (`handle_completion_complete.py`) | the completer, called directly |

`runs_on_kernel` picks the path, by the binding's class. The last three have no spec to
dispatch, so they use the kernel's parts: `seeded_pool`, `resolve_callable_kwargs`,
`run_selector`. **What a direct path does itself names, at the call, the kernel helper it stands
in for.** In all three, what the server fills outranks what the client sends: a URI variable or
a sibling argument never replaces a seed, the request or the user.

A completion of a kernel resource still asks that resource's checks, with no arguments, before
its rate limit.

## Go through this helper

A new path that skips one of these is a hole, and no check finds it.

- **A tool named by a caller or a task: `tool_named`.** It asks the server's `tool_gate` and
  answers `None` for a hidden tool as for an unknown one. `context.tools.get` there tells the two
  apart. Three places ask `admits_tool` themselves: `listable_tool_bindings`, a link's target in
  `present_tool_result`, and `call_kernel_tool`, which has no `MCPCallContext`.
- **A `call_context` for a caller: `caller_context`, or `acaller_context` on the event loop.** It
  asks the server's `call_context_base` once per request and lays the entries under the
  transport's stamp. The bare builder is for where there is no caller: registration, and a
  listed tool's schema unless `PER_CALLER_TOOL_SCHEMAS` is on. `call_kernel_tool` asks
  `ask_call_context_base` itself.
- **A hook on the event loop: `answer_in_time`** (`handlers/utils.py`), when that hook is set and
  only then. Two paths bound it themselves: an async `tools/call` awaits `gate_in_time` and
  `base_in_time` first, and `tasks/update`, which writes, bounds the hooks alone. A hook past the
  deadline still holds the request's one sync thread, so nothing between it and the answer may
  hop to a thread, and its late answer is never kept.
- **A spec's result: `present`, then `cut_result`**, before anything encodes, measures or stores
  it, and under the context `ran_under` reads off the result. A fresh `caller_context` lacks what
  the spec's own `build` added, so the hook would decide on the wrong context. Without the cut,
  the answer carries what the server's `result_cut` withholds. The one reader of the uncut
  payload is `render_uncut`, for a tool registered with `invalidates_may_reveal_cut_fields=True`,
  and only the rendered addresses leave it.
- **`raw_values` comes off the arguments twice**: by `without_raw_values` where the checks are
  asked, which drops a malformed value too, and by `raw_values_request` where the call is
  dispatched, which refuses it. Present with the projection that one returns, never with
  `binding.audience_projection`.
- **An exception: `exception_handler_for`** first, at every arm of a tool's call, then the row in
  `KERNEL_REFUSALS`. The two are one walk up the exception's bases. A resource read has no
  exception map, because its answer is no tool result.
- **What an exception handler reads of the call: `caller_arguments`**, never the `arguments` a
  call runs with, which `apply_tool_server_arguments` has laid the server's values over. A task's
  record keeps both, since its worker replays the second.
- **A `ServiceError`'s result: `service_error_result`** (`handlers/utils.py`), which adds the
  `code` of an `ActionUnavailable`. `build_error_tool_result` called directly drops it.
- **Who a stored thing belongs to: `principal_for_token`**, for tasks, sessions, subscriptions
  and elicitation state alike. It keys an `Impersonating` and an `ActingFor` on every person.
- **A binding that is not a spec: `judge_binding`** asks its permissions and scopes, of each link
  of an `ActingFor` and of an `Impersonating`'s subject.
- **A new way in: `impersonation_refusal`, before `seat` or `carry_token`.** The subject is on the
  request from then on, so a hook would run as somebody the policy never admitted. The two views'
  `_authenticate`, a task's `_worker_context`, `call_kernel_tool` and the server's in-process
  `list_tools`, `unavailable_tools` and `acall_tool` ask it; `aread_resource` meets it in
  `judge_binding`.
- **Whom a task runs as: `carried_principal`**, read back by `build_worker_token`. The `pk` of a
  pair is `None`, so a record holding that alone would run the task as `AnonymousUser`.
- **A pool built by hand names `impersonator`** from `impersonator_of`, after what the client sent.
  A prompt's and a completion's pool take it, `request` and `user` from `server_filled`.

## Checks asked outside a call

- `check_call` and `authorize_without_arguments` ask the checks that `dispatch` asks: before the
  rate limit is charged, in the listing filter, and for a subscription's grant.
- A call with no valid arguments is refused exactly when a filtered listing hides the tool, which
  is why `admits_without_arguments` keeps its early return and its `except` clauses.
- A spec with `context_arguments` is the exception. A check that names the view, the request,
  `call_context` or a seed, or that needs `arguments`, waits for them, so the listing hides the
  tool while `refuses_without_arguments` answers the call with its missing argument.
- `AllOf`, `AnyOf` and `NoneOf` count as one check. One that must refuse whatever was sent goes
  in `permissions` beside them, not inside.
- Registration asks `check_seeds`, `check_server_arguments` and `check_sources`. The last two are
  asked of a tool in `ToolRegistry.register`, so that a binding built by hand is checked too. An
  argument that the tool itself comes to take is one more `reserved=` there.
