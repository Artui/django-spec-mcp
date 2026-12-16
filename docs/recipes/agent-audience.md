# Hide plumbing from the model

A presenter written for your own pages is handed to the model verbatim when the
same spec is exposed as a tool. Everything in it is equally visible, and the
model has no way to tell which fields are for it and which are for the person it
is talking to — so records get named by primary key, and an ETag gets narrated
as if it were content.

Declare the difference on the presenter's dataclass, once, and this server
applies it to both the payload and the advertised `outputSchema`.

## Mark the fields

The marking is the kernel's `FieldMarking`, carried in each field's
`Annotated` extras:

```python
from dataclasses import dataclass
from typing import Annotated

from django_service_specs import FieldMarking


@dataclass
class InvoiceOutput:
    id: Annotated[int, FieldMarking.handle("Invoice handle.")]
    number: Annotated[str, FieldMarking.label()]
    status: str
    etag: Annotated[str, FieldMarking.hidden()]
    amount_cents: int
```

Nothing else changes at registration. A tool whose spec presents through
`DataclassPresenter(InvoiceOutput)` now returns:

```json
{
  "id": 8821,
  "number": "FV/2026/0043",
  "status": "PENDING_REVIEW",
  "amount_cents": 124000
}
```

`etag` is gone. `id` is untouched — a handle is another tool's input, so its
value is never re-spelled — and its `outputSchema` entry says what it is:

```json
"id": {"type": "integer", "description": "Invoice handle."}
```

The tool description gains one generated line, and only when the tool actually
has a handle to explain:

> Identify records by `number`. Fields described as opaque identifiers are for
> other tool calls, not for the reader: pass them to other tools that ask for
> one; refer to records by their name in anything you say, never by the
> identifier.

A handle that declares no wording of its own is described as "An opaque
identifier. Pass it to other tools that ask for one; refer to the record by its
name in anything you say, never by this value." Both sentences are the server's
to change, per server, through
[`MCPServer(conventions=...)`](../concepts.md#agent-conventions).

These markings say which fields the model reads and how; none of them rewrites a
value, which is what a [formatter](#raw-values) is for. A choice keeps its stored value too: a `status` typed by a Django
`TextChoices` is served as `"published"`, and its `outputSchema` entry names
each value by its display, `{"const": "published", "title": "Published"}`. The
model calls it "Published" and sends `"published"` to a tool whose input takes
the same choices, which a display would fail as not one of them.

## Why the payload and not just the description

Both. The description is read once per listing and the schema sits next to the
field it describes, so that is where the wording belongs. But a field the model
should never use is *removed* rather than relabelled: a tool result is emitted
as `structuredContent` **and** rendered into a text content block whenever it is
an object, as every presented row is, so the model reads every byte twice.
Relocating a field under some reserved subtree would cost its keys twice over
and hide nothing.

## Override it for one tool

The presenter stays authoritative — it is the one declaration this server, any
in-process toolset and any other transport serving the spec all read. When a
single tool genuinely needs what its sibling hides, that is a different
presenter, and it belongs on the spec the registry holds rather than on this
mount. With `invoice_spec` presenting through `DataclassPresenter(InvoiceOutput)`:

```python
from dataclasses import dataclass, replace

from django_service_specs import DataclassPresenter


@dataclass
class InvoiceWithEtag(InvoiceOutput):
    etag: str  # this tool returns the etag after all


registry.register("lookup_invoice", invoice_spec, tags=("billing",))

entry = registry.get("lookup_invoice")
billing = registry.by_tag("billing").replace(
    "lookup_invoice",
    replace(entry.spec, presenter=DataclassPresenter(InvoiceWithEtag)),
)

server.register_tools(billing)
```

Registration takes no marking of its own: `register_tool` and every
`register_tools` entry read the markings off the spec's presenter, so a server
registering the spec directly gets the same projection from the same
declaration. Declaring it on the spec is what keeps an in-process Pydantic-AI
toolset and this server projecting the *same* field set: an audience is not a
transport, so a field hidden from one agent caller and visible to another is a
bug you would find in a transcript rather than in a test.

Two fields marked `FieldMarking.label()` raise `ImproperlyConfigured` naming the
tool when it is registered: a record has one name, and picking one silently is
the kind of thing you find in a transcript weeks later.

## Format a value, and let a caller ask for it raw { #raw-values }

A `ValueFormatter` turns a value into text that reads well, such as `EUR 1240.50`. An
[interactive view](../concepts.md#interactive-views-mcp-apps) or a program cannot add or
sort that text. A formatter with `raw_on_request=True` lets the caller of one call ask for
the value without it:

```python
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated

from django_service_specs import (
    DataclassPresenter,
    FieldMarking,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
    ValueFormatter,
)

from django_spec_mcp import MCPServer

EUROS = ValueFormatter(
    lambda amount: f"EUR {amount}",
    produces="string",
    schema={"description": "Euros."},
    raw_on_request=True,
)
LAST_FOUR = ValueFormatter(lambda number: f"**** {number[-4:]}", produces="string")


@dataclass
class OpenInvoice:
    id: Annotated[int, FieldMarking.handle()]
    total: Annotated[Decimal, FieldMarking.formatted(EUROS)]
    due: Annotated[date, FieldMarking.timestamp("%d %b %Y", raw_on_request=True)]
    card: Annotated[str, FieldMarking.formatted(LAST_FOUR)]


def open_invoices() -> list[OpenInvoice]:
    return [OpenInvoice(7, Decimal("1240.50"), date(2027, 2, 1), "4242424242424242")]


server = MCPServer(name="billing")
server.register_tool(
    SelectorSpec(
        kind=SelectorKind.LIST,
        selector=open_invoices,
        presenter=DataclassPresenter(OpenInvoice),
        permissions=[Unrestricted()],
    ),
    name="invoices.open",
    description="List the open invoices.",
    paginate=True,
)

read = server.call_tool("invoices.open", {}, user=None)
print(read.structured_content["items"])
# [{'id': 7, 'total': 'EUR 1240.50', 'due': '01 Feb 2027', 'card': '**** 4242'}]

raw = server.call_tool("invoices.open", {"raw_values": True}, user=None)
print(raw.structured_content["items"])
# [{'id': 7, 'total': '1240.50', 'due': '2027-02-01', 'card': '**** 4242'}]
```

- **The tool lists an optional boolean, `raw_values`.** Its description tells the model
  when to send it and names the fields it changes with their units, read off each
  formatter's `description`. A tool with no such formatter does not list the argument and
  refuses it as it refuses any other unknown one.
- **Each formatter opts in for itself**, and the default is not to, because a formatter can
  also mask: `card` above stays masked on both calls. A hidden field stays absent and a
  handle is the same on both.
- **One `outputSchema` is true for both calls.** An opted-in field is described as an
  `anyOf` of the formatted value and the raw one.
- **A `Decimal` is sent as a string**, `"1240.50"`, so that no digit is lost. Convert it
  before adding.
- **Anything but a boolean or `null` is an invalid argument.** The caller is told after the
  spec's permission checks and before the service runs. The checks, the providers and
  [`context_arguments`](../concepts.md#context-arguments)' `build` never see the argument.
- **A task keeps it**: the worker sends what the call that created the task asked for.

Two things on the server read the values a call sends, so they differ on a raw call:

- **[`result_cut=`](../concepts.md#result-cut) is handed the raw values.** A cut that
  compares or parses an opted-in field must take both forms.
- **An [`invalidates=`](../concepts.md#publishing-a-change) address built on an opted-in
  field changes**: `invoices://due/{due}` announces another address on a raw call, and
  whoever watches the first one hears nothing. Build addresses on handles, such as
  `invoices://{id}`, which are the same on both.

Registration refuses a spec that takes an argument named `raw_values` on a tool that offers
this one.

## Pagination

For a paginated list the projection lands on the items, never on the envelope —
`page`, `totalPages` and `hasNext` are this server's keys and belong to no
presenter.
