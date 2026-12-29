# `invoicing/` — service tools, selector tools, resource, prompt

A representative Django project that exposes an `Invoice` model over
MCP. Every operation is a `django_service_specs` spec (`ServiceSpec` or
`SelectorSpec`), mounted with `register_tool` and `register_resource`:

| Surface                        | Demonstrated by                                              |
|--------------------------------|--------------------------------------------------------------|
| `ServiceSpec` + `FormValidator` | `invoices.create` — creates a new invoice (atomic mutation), its arguments validated by a Django form. |
| Argument validation            | `invoices.create` with a negative `amount_cents` — an `isError` result of type `validation_error` with the form's errors under `detail`, not a JSON-RPC error.|
| `ServiceSpec(reads=)`          | `invoices.mark_sent` — flips the `sent` flag; `pk` is a read with `minimum=1`, and marking a sent invoice again is a `service_error` result.|
| `instance_selector_spec`       | `invoices.set_amount` — targets an invoice by number, so the lookup's `number` is in its `inputSchema`, required because the read says so, and a call without it is a `validation_error` result; `idempotent=True` lists `idempotentHint: true`; with no output re-read the service's own return is presented.|
| A spec with no Validator       | `invoices.apply_credit` — its `reads` are the service's own keywords, so its `inputSchema` lists `credit_cents` beside the lookup's `number` and, under the default `unknown_arguments=REJECT`, is closed (`additionalProperties: false`): a call adding `memo` is a `validation_error` keyed by it, not an argument dropped unread.|
| `ServiceSpec(allow_none=True)` | `invoices.apply_credit` — no output re-read, so the service's own return is presented; a credit that settles the invoice returns `None`, served as `structuredContent: {}`.|
| A Validator declaring itself per transport | `invoices.write_off` — `WriteOffValidator` declares `reason` only under the `mcp` stamp, so `tools/list` lists it and requires it, and a call leaving it out is a `validation_error`; a transport other than MCP would not be asked. |
| `SelectorSpec(filter_set=, shapes=)` | `invoices.list` — a `FilterSet` (its ordering included), pagination, and a `fields` shape the presenter reads for field selection.|
| `server_arguments=`            | `invoices.unsent` — the mount binds the selector's `sent` read to `False`, so the tool's `inputSchema` does not list it and a client `sent: true` is dropped, never read.|
| `SelectorSpec(allow_none=True)` | `invoices.find` — a `RETRIEVE` that may find nothing: a miss is `structuredContent: {}`.|
| `MCPServer(pool_seeds=)`       | `invoices.outstanding` — reads the mount's `currency` seed, which its `inputSchema` does not advertise; a client `currency` argument is refused, not read in its place.|
| `MCPServer(conventions=)`      | `invoices.set_amount` without `number` — the refusal's message is the server's own `missing_arguments` wording, which points the model at `invoices.list`; every sentence it does not override keeps the package's words.|
| `MCPServer(exception_map=)`    | `invoices.set_amount` on a sent invoice — the service raises the project's `InvoiceAlreadySent`, which the server's map answers as an `isError` result of its own `invoice_already_sent` type rather than a `-32603`. The handler names `arguments`, so the message says which amount was refused.|
| `register_resource`            | `invoice` — single invoice by PK via `invoices://{pk}` URI, the template's `pk` being the spec's read.|
| `register_ui_resource(ui=)`    | `invoices-table` — an interactive view at `ui://invoices/table.html` asking for `clipboardWrite`, served as `_meta.ui.permissions: {"clipboardWrite": {}}`; `server.aread_resource` reads it in-process as a host's server side would.|
| `register_prompt(permissions=, scopes=)` | `compose_invoice_email` — render an email body for an invoice, gated by a kernel `PermissionCheck` as a spec is, and by the `invoices:email` scope: a token without it is a `403` whose challenge names the scope.|
| A backend of your own + `bearer_challenge` | `invoices/auth.py` — `DemoTokenBackend` knows two hard-coded tokens; a request without one is a `401` whose `WWW-Authenticate` points at the `.well-known/oauth-protected-resource` document the mount serves; `server.well_known_urls()` in `invoicing/urls.py` serves the same document at RFC 9728's location, where a client looks when a challenge carries no pointer.|
| `MCPServer(call_context_base=)` | `caller_entries` in `invoices/mcp.py` — turns the token into one entry, `sees_amounts`, true for a token carrying `invoices:amounts` (the clerk's). Everything below reads it with `.get`, so a caller with no entry, as registration and an in-process `call_tool` have none, gets the narrow view.|
| `FilterSet.filters_for_call`   | `invoices.list` — `min_amount`, `max_amount` and `ordering` are declared to a caller who sees amounts and to nobody else: they are missing from the intern's `inputSchema` and sending one is a `validation_error` keyed `Unknown argument.` Each lets a caller work an amount out, `ordering` included, which is one filter, so the intern loses `created` ordering with it.|
| `SPEC_MCP["PER_CALLER_TOOL_SCHEMAS"]` | `invoicing/settings.py` — each caller's `tools/list` describes the arguments its own call takes, so the intern is not offered what it would be refused.|
| `SPEC_MCP["DENIALS_AS_TOOL_ERRORS"]` | `invoicing/settings.py` and `invoices.void`: the intern may void an unsent invoice, and its refusal on a sent one is a `permission_denied` result carrying `VoidRule`'s message, where the setting off answers `-32006` under a `403`.|
| `MCPServer(tool_gate=)`        | `gate` — `invoices.outstanding` and `invoices.apply_credit` do not exist for the intern: they are missing from its `tools/list` and a call is the `Unknown tool` error, as for a name nothing is registered under. The second is a money tool because a credit that covers the amount deletes the invoice and answers `{}`, which a caller could probe an amount out of.|
| `MCPServer(result_cut=)`       | `cut` — takes `amount_cents` out of every row the intern is sent: each row of `invoices.list`, `invoices.unsent` and `invoices.bulk_reprice`, the one row of `invoices.find`, `invoices.set_amount` and the `invoice` resource, and the receipt file, which it rewrites without its `amount_cents` column. A cut tool advertises no `outputSchema`, since the schema requires every field.|

Every spec declares `permissions=[Unrestricted()]`, which says "deliberately
open" out loud; a spec declaring none is refused at registration. The prompt
is a render callable rather than a spec, and takes the same kernel checks: it
declares `permissions=[Unrestricted()]` too, each check asked
`has_permission(principal, binding)` with the prompt's binding as the spec.

**Every request carries a bearer token.** The mount's `auth_backend=` is
`DemoTokenBackend`, which knows exactly two tokens and is a demo of the seam,
not something to deploy: `demo-clerk` carries `invoices:email` and
`invoices:amounts`, and `demo-intern` carries no scope. Only the clerk may
render the prompt and see an amount: the intern is refused the prompt, and is
never sent a money tool, an amount filter or an `amount_cents`. The prompt is gated on
`invoices:email` alone, so a token with that scope and without `invoices:amounts` would
read an amount in it; the two demo tokens never differ that way. A real backend
verifies the tokens its authorization server issues, as `docs/auth.md` walks through.

**What the intern may still do with an amount.** It may write one: `invoices.create`,
`invoices.set_amount` and `invoices.bulk_reprice` take an amount and answer with the row
cut of it, and the caller already holds what it sent, so they stay. Whether an intern
may write at all is a permission, which every spec here leaves `Unrestricted()`.
`fields: ["amount_cents"]` is a valid selection, and answers a row the cut then empties.
Withholding is not authorization: the cut, the gate and the filters decide what a
caller is shown, and a spec's `permissions=` still decide what it may run.

The whole MCP wiring lives in `invoices/mcp.py`. Models, forms, the
dataclasses results are presented through, the presenter, filters, services
and selectors are split into their own modules so each piece is small.

**Field selection is an array of field names.** The `fields` shape declares
the names an invoice has as its `choices`, so the shape check refuses any
other before the selector runs, keyed by its position in the list.

## Layout

```
invoicing/
├── README.md                ← you are here
├── manage.py                ← standard Django entry point
├── invoicing/               ← Django project package
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py
│   └── wsgi.py
└── invoices/                ← single Django app
    ├── __init__.py
    ├── apps.py
    ├── models.py
    ├── forms.py             ← the form invoices.create validates with
    ├── shapes.py            ← the dataclasses results are presented through
    ├── presenters.py        ← field selection for invoices.list
    ├── auth.py              ← the demo bearer backend
    ├── filters.py
    ├── services.py
    ├── selectors.py
    ├── mcp.py               ← MCPServer factory + registrations
    └── migrations/
        ├── __init__.py
        └── 0001_initial.py
```

## Run

```bash
cd examples/invoicing

# Install the package, and django-filter for the selector tool's FilterSet
uv pip install -e "../.." "django-service-specs[filter]"

# Database
python manage.py migrate

# Serve
python manage.py runserver
```

`runserver` loads `invoicing/wsgi.py`, which mounts the sync `server.urls`. A project
that switches `urls.py` to `server.async_urls` serves `invoicing/asgi.py` with an ASGI
server instead.

## Drive it

`initialize` to get a session id. The example's backend knows two demo tokens,
`demo-clerk` (scope `invoices:email`) and `demo-intern` (no scope):

```bash
CLERK=demo-clerk INTERN=demo-intern
curl -i -X POST http://localhost:8000/mcp/ \
  -H "Authorization: Bearer $CLERK" \
  -H 'Content-Type: application/json' \
  -H 'Mcp-Protocol-Version: 2025-11-25' \
  -H 'Origin: http://localhost' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize",
       "params":{"protocolVersion":"2025-11-25","capabilities":{},
                 "clientInfo":{"name":"curl","version":"0"}}}'
# → Mcp-Session-Id: <uuid>
```

Export the session id and walk through the surfaces:

```bash
SID=<paste from above>
# An array, so each header stays one argument once the shell expands it
H=(-H "Authorization: Bearer $CLERK"
   -H 'Content-Type: application/json'
   -H 'Mcp-Protocol-Version: 2025-11-25'
   -H 'Origin: http://localhost'
   -H "Mcp-Session-Id: $SID")

# Create three invoices
for n in A B C; do
  curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
    -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",
         \"params\":{\"name\":\"invoices.create\",
                     \"arguments\":{\"number\":\"INV-$n\",\"amount_cents\":${RANDOM:0:4}00}}}"
done

# A refused argument is a tool result the model can correct from, not a
# JSON-RPC error: `"isError": true`, and in the text block
# {"error": {"type": "validation_error", "message": "Invalid arguments",
#            "detail": {"amount_cents": ["Ensure this value is greater than or equal to 0."]}}}
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call",
       "params":{"name":"invoices.create",
                 "arguments":{"number":"INV-X","amount_cents":-5}}}'

# List with the selector tool — filter, sort, paginate. Ordering reads one
# key holding several names, so it is an array; a number filter is a decimal
# string, as its form field reads one.
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call",
       "params":{"name":"invoices.list",
                 "arguments":{"sent":false,"min_amount":"100","ordering":["-created"],
                              "page":1,"limit":2}}}'

# Select fields. The tool pages, so `fields` names an invoice's fields and
# applies to each item in `items`; its advertised description says so.
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":4,"method":"tools/call",
       "params":{"name":"invoices.list","arguments":{"fields":["id","number"]}}}'

# Selecting the page envelope instead is refused as an `isError` result with
# `"type": "validation_error"` and `detail.fields`, which a model can correct
# from, rather than answered with a page of empty rows
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":5,"method":"tools/call",
       "params":{"name":"invoices.list","arguments":{"fields":["items"]}}}'

# Mark one as sent
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":6,"method":"tools/call",
       "params":{"name":"invoices.mark_sent","arguments":{"pk":1}}}'

# Take a credit off an invoice. The spec has no Validator: its reads are the
# service's own keywords, and the schema is closed, so adding e.g. "memo" is
# refused as an `isError` `validation_error` keyed by it.
# A credit covering the whole amount deletes the invoice and answers `{}`.
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":7,"method":"tools/call",
       "params":{"name":"invoices.apply_credit",
                 "arguments":{"number":"INV-B","credit_cents":100}}}'

# Read it back via the resource template
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":8,"method":"resources/read",
       "params":{"uri":"invoices://1"}}'

# Render the email prompt
curl -s -X POST http://localhost:8000/mcp/ "${H[@]}" \
  -d '{"jsonrpc":"2.0","id":9,"method":"prompts/get",
       "params":{"name":"compose_invoice_email","arguments":{"pk":"1"}}}'

# The intern's token lacks `invoices:email`: a 403 whose challenge ends
# error="insufficient_scope", scope="invoices:email". `H` carries the clerk's
# token, so this call spells its headers out.
curl -i -X POST http://localhost:8000/mcp/ \
  -H "Authorization: Bearer $INTERN" \
  -H 'Content-Type: application/json' \
  -H 'Mcp-Protocol-Version: 2025-11-25' \
  -H 'Origin: http://localhost' \
  -H "Mcp-Session-Id: $SID" \
  -d '{"jsonrpc":"2.0","id":10,"method":"prompts/get",
       "params":{"name":"compose_invoice_email","arguments":{"pk":"1"}}}'

# No token at all is a 401 pointing at the metadata document, served here
curl -s http://localhost:8000/mcp/.well-known/oauth-protected-resource

# The same document at RFC 9728's location, from the root URLconf
curl -s http://localhost:8000/.well-known/oauth-protected-resource/mcp/
```

### The clerk and the intern, side by side

The server asks each token what it may see, so one session id serves both. `mcp`
sends one request under the token it is given, and `jq` keeps what differs:

```bash
mcp() {  # mcp <token> <json-rpc request>
  curl -s -X POST http://localhost:8000/mcp/ \
    -H "Authorization: Bearer $1" -H 'Content-Type: application/json' \
    -H 'Mcp-Protocol-Version: 2025-11-25' -H 'Origin: http://localhost' \
    -H "Mcp-Session-Id: $SID" -d "$2"
}
call() {  # call <token> <tool> <arguments as JSON>
  mcp "$1" "{\"jsonrpc\":\"2.0\",\"id\":20,\"method\":\"tools/call\",
            \"params\":{\"name\":\"$2\",\"arguments\":$3}}"
}

# The tools each is listed: the intern has no invoices.outstanding and no
# invoices.apply_credit
for T in $CLERK $INTERN; do
  mcp $T '{"jsonrpc":"2.0","id":10,"method":"tools/list"}' | jq -c '[.result.tools[].name]'
done

# The arguments of invoices.list each is listed: no min_amount, max_amount or
# ordering for the intern
for T in $CLERK $INTERN; do
  mcp $T '{"jsonrpc":"2.0","id":11,"method":"tools/list"}' |
    jq -c '.result.tools[] | select(.name=="invoices.list") | .inputSchema.properties | keys'
done

# The rows each is sent: the intern's have no amount_cents
for T in $CLERK $INTERN; do
  call $T invoices.list '{"fields":["number","amount_cents"]}' | jq -c '.result.structuredContent.items'
done

# An amount filter the intern was not offered is refused as an unknown argument
call $INTERN invoices.list '{"min_amount":"100"}' | jq -c '.result.isError, .result.content[0].text'

# A tool hidden from the intern is answered as a name nothing is registered under
for T in $CLERK $INTERN; do
  call $T invoices.outstanding '{}' | jq -c '.result.structuredContent // .error'
done

# One invoice as a resource and as a receipt file: the intern's has no amount
for T in $CLERK $INTERN; do
  mcp $T '{"jsonrpc":"2.0","id":12,"method":"resources/read","params":{"uri":"invoices://1/receipt"}}' |
    jq -r '.result.contents[0].blob' | base64 -d
done
```

In process, a caller the server cannot place is the intern: `call_tool` hands the
hook a token holding the user alone, so `server.call_tool("invoices.find", {...}, user=None)`
answers a row without its amount and `invoices.outstanding` is a `KeyError`.

## Where the patterns are documented

- Service tool basics — [`docs/recipes/expose-a-service.md`](../../docs/recipes/expose-a-service.md)
- Selector tool with FilterSet — [`docs/recipes/selector-tool-with-filterset.md`](../../docs/recipes/selector-tool-with-filterset.md)
- Concepts (`ServiceSpec` / `SelectorSpec`, dispatch flow) — [`docs/concepts.md`](../../docs/concepts.md)
- Auth (this example's `DemoTokenBackend` is the seam with two hard-coded tokens; production verifies its own authorization server's) — [`docs/auth.md`](../../docs/auth.md)
