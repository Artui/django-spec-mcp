# Performance baseline

Where the time goes on a `tools/call`. The numbers below are a single
data point — what they're really for is locating overhead by layer, so
you know where to look first if you ever need to optimise.

## Layers

A `tools/call` traverses three layers:

```
HTTP request
   │
   │ ① Transport — origin / protocol-version / session validation,
   │    JSON-RPC parsing, response serialization
   ▼
Dispatch
   │
   │ ② Handler — name lookup, permissions, rate limits, input validation,
   │    kwarg-pool resolution, presenter, ToolResult shaping
   ▼
Service callable
       ③ — your code
```

The benchmark in `scripts/benchmark.py` runs the same trivial service
(`def _service(*, n) -> {"result": n * 2}`, declared as a kernel spec) through each
layer and reports the per-call median.

## A run on this machine

Python 3.14, MacBook (Apple silicon), in-memory SQLite, fresh
`InMemorySessionStore`, no auth backend overhead (`AllowAnyBackend`):

| Path                     | Median (µs)   | Overhead vs direct |
|--------------------------|---------------|--------------------|
| Direct callable          | ~0.1          | 1×                 |
| Handler dispatch only    | ~150          | ~2,000×            |
| Full HTTP round-trip     | ~285          | ~4,000×            |

Run it locally:

```bash
uv run python scripts/benchmark.py
```

## What to take away

- **Per-call overhead is around 150 µs at the handler layer and
  ~285 µs end-to-end** for an in-process Django test client.
  For typical MCP workloads — LLM agents calling tools at human speed
  — this is several orders of magnitude below what matters. Spending
  effort optimising the dispatch path is almost never worth it.
- **The dominant cost on real servers is the service callable** — a
  database round-trip, a remote API call, or LLM-shaped output
  rendering. Optimise those.
- **The transport accounts for roughly half of the total** in this
  micro-benchmark (~135 µs out of ~285 µs). Most of that is Django
  request/response construction and JSON-RPC envelope parsing — the
  same cost any Django view pays. Async dispatch (`server.async_urls`)
  shifts I/O off the request thread but doesn't materially change
  per-call CPU.

## Where to look if a real workload is slow

A few specific things that can show up at scale:

- **Auth backend** — if every call hits an external introspection
  endpoint, that's the bottleneck. Cache the introspection result in
  Django's cache (per-token TTL) and reuse across requests.
- **Presenter** — presenting thousands of rows, each of which follows a
  relation, is N+1-prone. Add `.select_related()` /
  `.prefetch_related()` in the selector.
- **`atomic=True` on a service that doesn't write** — services
  default to wrapping in `transaction.atomic()`. If a service is
  read-shaped, set `atomic=False` on the spec, or — better — register
  it as a **selector tool** so the read pipeline runs without the
  transaction overhead.
- **SSE broker** — `InMemorySSEBroker` pushes are sub-µs; Redis pub/sub
  adds ~1 ms per `notify`. Acceptable for nearly all use cases; if you
  do hit a hot path, batch notifications.

## Keeping `outputSchema` between listings { #cache-output-schema }

Every `tools/list` asks each listed tool's presenter for its `output()` again, which
for nested serializers is most of the listing's time. The in-process `server.list_tools()`
pays it too. `SPEC_MCP["CACHE_OUTPUT_SCHEMA"] = True` resolves each schema once and
keeps it, and `build_mcp_config(cache_output_schema=)` sets it for one server:

```python
server = MCPServer(name="internal", config=build_mcp_config(cache_output_schema=True))
```

It is off by default, because `outputSchema` is a contract: a client may refuse a
`structuredContent` that does not match it. A kept schema stays **until the process
restarts**, so leave this off when a tool's output reads its fields or its choices from
the database or from settings. With it on, a choice added later is missing from the
listed schema, and a client can refuse a valid result that holds it.

A schema is kept per active language, so translated labels and titles still follow the
request. Each process keeps its own. `inputSchema` is never kept: it depends on the caller
and on the server's `pool_seeds=`.

## What the package bounds

Inbound work has been bounded since the beginning — `MAX_REQUEST_BYTES` rejects
an oversized body with `413` before parsing. Outbound work is bounded by three
settings, all of which take `None` to disable and all of which can be overridden
per tool at registration:

| Bound | Setting | Per-tool | Behaviour over the bound |
|---|---|---|---|
| Result size | `MAX_RESULT_BYTES` (5 MiB) | `max_result_bytes=` (tools and resources) | `isError` result naming the remedy; a file is described instead |
| Page size | `MAX_PAGE_SIZE` (100) | `max_page_size=` | `limit` clamped down; `hasNext` says there's more |
| Row count | `MAX_PAGE_SIZE` (100) | `max_page_size=` | unpaginated: `isError` result; paginated: `page` clamped to the last that exists |
| Duration | `DISPATCH_TIMEOUT` (60 s) | `dispatch_timeout=` | ASGI only. A tool call: `isError` result, or the `Unknown tool` error when `tool_gate=` is what is slow, since a slow gate hides the tool. [The other methods it bounds](#what-the-deadline-covers): a JSON-RPC error, `-32000` |

Three things worth knowing before you tune them:

**An object payload goes out twice.** A successful tool result whose payload is
an object (which includes every list, served under `items`) carries it as
`structuredContent` *and* as the `content[0]` text mirror the spec asks for, so
the context cost at the client is roughly 2× the payload. A scalar result, a
presenter-less service returning a bool, a number or a string, goes out once,
as the text block alone. If you are fighting
a context window rather than a byte ceiling, `INCLUDE_STRUCTURED_CONTENT=False`
(server-wide or per binding) halves it at once — clients that don't parse the
structured field lose nothing.

**A deadline does not reclaim the worker.** `DISPATCH_TIMEOUT` cancels the
asyncio task, but a thread parked in `psycopg`'s socket read — which is where
every ORM-backed spec spends its time — is not interruptible by asyncio, so the
thread stays hot until the *query* ends. The deadline buys the client an answer
instead of an open request, though with some middleware
[only once the slow work ends](#when-the-timeout-answer-arrives); it does not free
the connection. Set a database-level statement timeout for that half:

```python
DATABASES = {
    "default": {
        # …
        "OPTIONS": {"options": "-c statement_timeout=30000"},  # PostgreSQL, ms
    }
}
```

That stops slow queries and nothing else. Other slow work, such as an HTTP call,
needs a timeout of its own.

**Truncation is never the answer.** Over a ceiling, a call fails with an error
the model can act on ("narrow the filter, lower `limit`") rather than returning
a shortened payload. A clipped list looks complete to a model, which then
reasons from it — a wrong answer delivered confidently is worse than a failed
call.

**A file is bounded by the same ceiling, and described past it.** A file a
`FilePresenter` tool or resource returns is read only as far as its base64 fits
`MAX_RESULT_BYTES` with the answer around it. A narrower request cannot shrink
a file, so past that the call succeeds with a text note in the file's place:
its name, type and size, the ceiling that fired, and that it was described
rather than sent. To send one large file without raising the ceiling for every
answer, raise it for that binding: `max_result_bytes=` on `register_tool` for a
tool, and on `register_resource` for a resource.

### What the deadline covers { #what-the-deadline-covers }

On the async transport, `DISPATCH_TIMEOUT` bounds these methods:

| Method | What it bounds | Past it |
|---|---|---|
| `tools/call` | The tool's checks and the dispatch, together, and the [`call_context_base=`](concepts.md#call-context-base) and [`tool_gate=`](concepts.md#tool-gate) hooks before it | `isError` result; a slow gate hides the tool |
| `resources/read`, `prompts/get`, `completion/complete` | The whole request | JSON-RPC error `-32000` |
| `tools/list` | The whole request, on a server with either hook | The same error, never the tools found so far |
| `resources/list`, `resources/templates/list` | The whole request, on a server with `call_context_base=` | The same error |
| `subscriptions/listen` | The checks before the stream opens, on a server with `call_context_base=`, never the stream's own life | The same error, and no stream |
| `tasks/update` | The two hooks alone | The same error. Nothing is written and the task still waits, so the client can send the answer again |

A `tools/call` that becomes a [task](concepts.md#long-running-work-tasks) waits for its
checks as long as they take, and the task itself runs outside the request. A call that
streams progress is bounded like any other; before 0.22.1 the checks it was asked before
its stream opened were not.

Where any other row names a hook, a server without it waits for a slow permission or
condition as long as it takes, and so does every method not listed.

### When the timeout answer arrives { #when-the-timeout-answer-arrives }

With middleware that runs a synchronous response step, Django's `CommonMiddleware`
for one, the answer waits until the slow work ends. That step needs the request's
one synchronous thread, which the slow work still holds. Measured on 0.19.0 with a service
taking 1.5 s and a limit of 0.2 s, the timeout answer arrived after 0.2 s with no
middleware, and after 1.5 s with `CommonMiddleware` alone. Only work that holds that
thread delays the answer: an `async def` prompt awaiting 1.5 s was answered after
0.2 s with `CommonMiddleware`, the same prompt as a plain `def` after 1.5 s. So it is the
same for every answer in the table above whose slow work is synchronous.

So where such middleware is installed, the limits that bring the answer sooner are
the slow work's own: a statement timeout for a query, and a timeout on the client
for an HTTP call.

### What is *not* bounded

- **Query cost.** Nothing here stops a selector from issuing an expensive join;
  the bounds measure the result, not the work. `select_related` /
  `prefetch_related` and a database statement timeout are the tools for that.
- **The work a selector does before the ceiling applies.** `MAX_PAGE_SIZE`
  bounds an unpaginated LIST tool's rows with a `LIMIT` before rendering, and
  the call is refused over that ceiling rather than truncated — a `paginate=False`
  result has nowhere to record that rows were dropped, so a clipped list would
  read as complete to the model. What no bound reaches is an expensive selector
  that computes before it returns.
  Registering one emits `UnboundedListWarning`; `REQUIRE_LIST_PAGINATION=True`
  makes it an error.
- **Concurrency of *dispatch*.** Bounding one call says nothing about how many
  run at once. Rate limits (`rate_limits=` per binding) are the lever there, and
  they are charged once per client call whether it runs inline or as a task.
  Long-lived *streams* are bounded separately, per worker:
  `MAX_CONCURRENT_SUBSCRIPTIONS` for `subscriptions/listen` and
  `MAX_CONCURRENT_SSE_STREAMS` for the `GET` session stream, each paired with a
  lifetime cap (`SUBSCRIPTION_MAX_SECONDS`, `SSE_STREAM_MAX_SECONDS`).
- **Notification backlog for a client that stops reading.** The SSE brokers hold
  a bounded per-session queue (`max_queued_events=`, 1024 by default) and drop
  the oldest payload past it, reporting the drop as `publish` returning `False`.
  Delivery was always best-effort — a client that missed a notification re-reads
  — so dropping is the honest bound; blocking would park the publisher on a
  reader that may never return.

## Adding profile points

The package emits OpenTelemetry spans for `mcp.tools.call`,
`mcp.resources.read`, and `mcp.prompts.get` when the `[otel]` extra is
installed. See [`docs/observability.md`](observability.md) — that's
the right tool for measuring real-world latency.
