from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.test import AsyncClient, override_settings
from django_service_specs import (
    Affordance,
    DataclassPresenter,
    FilePresenter,
    FileResult,
    Parameter,
    Parameters,
    RegisteredSpec,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
    SpecLink,
    SpecRegistry,
    Unrestricted,
    link_bindings,
)

from django_spec_mcp import MCPServer, TaskPolicy, ToolContentKind
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.output import build_error_tool_result, build_tool_result
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.registry.types.resource_binding import ResourceBinding
from django_spec_mcp.subscriptions.in_memory_subscription_broker import (
    InMemorySubscriptionBroker,
)
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.testing import assert_tool_result_conforms
from tests.tasks.conftest import RecordingExecutor
from tests.test_call_context_base_endtoend import _rpc
from tests.testapp.kernel_shapes import AgentInvoiceOutput, InvoiceOutput
from tests.testapp.models import Invoice
from tests.testapp.urlconf_for import urlconf_for
from tests.utils import MODERN

pytestmark = pytest.mark.django_db(transaction=True)

OPEN = [Unrestricted()]
SECRET = "SECRET-7"
_VIEWS = pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])


def _target(read: str, kind: str) -> ServiceSpec:
    met = Affordance(code="closed", reason="Closed.", when=lambda: True)
    reads = Parameters([Parameter(read, kind, required=True)])
    return ServiceSpec(
        service=lambda **reads: None, permissions=OPEN, reads=reads, affordances=[met]
    )


_CANCEL = _target("number", "string")
_PAY = _target("amount_cents", "integer")


def _invoices(kind: SelectorKind = SelectorKind.LIST, **overrides: Any) -> SelectorSpec:
    many = kind is SelectorKind.LIST
    fields: dict[str, Any] = {
        "kind": kind,
        "selector": (
            lambda: Invoice.objects.order_by("id")[:] if many else Invoice.objects.first()
        ),
        "presenter": DataclassPresenter(InvoiceOutput),
        "affordances": {"cancel": _CANCEL, "pay": _PAY},
        "permissions": OPEN,
        **overrides,
    }
    return SelectorSpec(**fields)


def _raw(value: Any, kind: SelectorKind = SelectorKind.RETRIEVE) -> SelectorSpec:
    """A spec presenting exactly ``value``, or what it returns."""
    selector = value if callable(value) else lambda: value
    return SelectorSpec(kind=kind, selector=selector, permissions=OPEN)


def _server(cut: Any = None, **overrides: Any) -> MCPServer:
    """A server reaching one spec by every route a presented row travels."""
    store = InMemoryTaskStore()
    server = MCPServer(
        name="t",
        auth_backend=AllowAnyBackend(),
        task_store=store,
        task_executor=RecordingExecutor(store),
        result_cut=cut,
        **overrides,
    )
    server.register_tool(_CANCEL, name="cancel")
    server.register_tool(_PAY, name="pay")
    server.register_tool(_invoices(), name="paged", paginate=True)
    server.register_tool(_invoices(), name="listed")
    server.register_tool(_invoices(SelectorKind.RETRIEVE), name="one")
    server.register_tool(_invoices(), name="queued", paginate=True, task_policy=TaskPolicy.REQUIRED)
    server.register_resource(_invoices(SelectorKind.RETRIEVE), name="read", uri_template="row://1")
    return server


def _each(payload: Any) -> list[Any]:
    return payload if isinstance(payload, list) else [payload]


def _drops_number(binding: Any, payload: Any, call_context: Any) -> Any:
    """Answers new rows with no ``number``."""
    rows = [{key: held for key, held in row.items() if key != "number"} for row in _each(payload)]
    return rows if isinstance(payload, list) else rows[0]


def _pops_number(binding: Any, payload: Any, call_context: Any) -> Any:
    """Takes ``number`` off the rows it was handed."""
    for row in _each(payload):
        del row["number"]
    return payload


def _rewrites(change: Callable[[dict[str, Any]], Any]) -> Callable[..., Any]:
    """A cut changing each row in place through ``change``."""

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        for row in _each(payload):
            change(row)
        return payload

    return cut


def _tool(server: MCPServer, name: str, is_async: bool = False) -> dict[str, Any]:
    """``name`` called in process, as the wire's dict."""
    if is_async:
        answer: Any = async_to_sync(server.acall_tool)(name, {}, user=None)
        return answer
    return server.call_tool(name, {}, user=None).to_dict()


def _listing(server: MCPServer) -> dict[str, dict[str, Any]]:
    page: Any = server.list_tools(user=None)
    return {tool["name"]: tool for tool in page["tools"]}


@pytest.fixture(autouse=True)
def _rows() -> None:
    Invoice.objects.create(number=SECRET, amount_cents=1)
    Invoice.objects.create(number=f"{SECRET}-bis", amount_cents=1)


# ----- every route a row travels: what each answers, as one list of rows -----


def _wire_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    """A tool result's rows, the same in its text and its structured content."""
    structured = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == structured
    return structured.get("items", [structured])


def _calls(name: str, **meta: Any) -> Callable[[MCPServer, bool], Any]:
    def place(server: MCPServer, is_async: bool) -> Any:
        params = {"name": name, "arguments": {}}
        return _wire_rows(_rpc(server, is_async, "tools/call", params, **meta)["result"])

    return place


def _in_process(server: MCPServer, is_async: bool) -> Any:
    return _wire_rows(_tool(server, "paged", is_async))


def _task(server: MCPServer, is_async: bool) -> Any:
    params = {"name": "queued", "arguments": {}}
    task_id = _rpc(server, is_async, "tools/call", params)["result"]["taskId"]
    server.run_task(task_id)
    stored = server.task_store.get(task_id).task.result
    polled = _rpc(server, is_async, "tasks/get", {"taskId": task_id})["result"]
    assert polled["result"] == stored
    return _wire_rows(stored)


def _contents(answer: dict[str, Any]) -> Any:
    return [json.loads(answer["contents"][0]["text"])]


def _read(server: MCPServer, is_async: bool) -> Any:
    return _contents(_rpc(server, is_async, "resources/read", {"uri": "row://1"})["result"])


def _aread(server: MCPServer, is_async: bool) -> Any:
    return _contents(async_to_sync(server.aread_resource)("row://1", user=None))


_PLACES = pytest.mark.parametrize(
    ("place", "is_async"),
    [
        pytest.param(place, is_async, id=f"{name}-{'async' if is_async else 'sync'}")
        for name, place in {
            "paged": _calls("paged"),
            "listed": _calls("listed"),
            "one": _calls("one"),
            "in_process": _in_process,
            "task": _task,
            "read": _read,
        }.items()
        for is_async in (False, True)
    ]
    + [
        pytest.param(_calls("paged", progressToken="p"), True, id="streamed-async"),
        pytest.param(_aread, True, id="aread_resource-async"),
    ],
)


@pytest.mark.parametrize("cut", [_drops_number, _pops_number], ids=["new", "in_place"])
@_PLACES
def test_a_dropped_field_is_missing_from_every_place_a_row_travels(
    place: Any, is_async: bool, cut: Any
) -> None:
    rows = place(_server(cut), is_async)
    assert SECRET not in json.dumps(rows)
    assert rows and all("number" not in row and row["amount_cents"] == 1 for row in rows)


@_PLACES
def test_with_no_cut_the_same_places_send_the_whole_row(place: Any, is_async: bool) -> None:
    rows = place(_server(), is_async)
    assert rows[0]["number"] == SECRET
    if place not in (_read, _aread):
        assert rows[0]["affordances"]["cancel"] == {
            "available": True,
            "tool": "cancel",
            "arguments": {"number": SECRET},
        }


def test_a_stored_task_result_keeps_the_cut_of_the_run_that_made_it() -> None:
    applies = [True]

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        return _drops_number(binding, payload, call_context) if applies else payload

    server = _server(cut)
    params = {"name": "queued", "arguments": {}}
    task_id = _rpc(server, False, "tools/call", params)["result"]["taskId"]
    server.run_task(task_id)
    applies.clear()
    polled = _rpc(server, False, "tasks/get", {"taskId": task_id})["result"]
    assert all("number" not in row for row in _wire_rows(polled["result"]))
    assert SECRET not in str(polled)
    assert SECRET in str(_tool(server, "paged"))


# ----- what the cut is handed -----


@_VIEWS
def test_the_cut_is_handed_the_binding_the_rows_and_the_calls_own_context(is_async: bool) -> None:
    asked: list[Any] = []

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        asked.append((binding, payload, call_context))
        return payload

    server = _server(cut, call_context_base=lambda request, token: {"workspace": "north"})
    _calls("paged")(server, is_async)
    _calls("one")(server, is_async)
    _in_process(server, is_async)
    _read(server, is_async)

    assert len(asked) == 4
    bindings, payloads, contexts = zip(*asked, strict=True)
    assert [type(payload) for payload in payloads] == [list, dict, list, dict]
    assert [type(one) for one in bindings] == [KernelToolBinding] * 3 + [KernelResourceBinding]
    assert [one.name for one in bindings] == ["paged", "one", "paged", "read"]
    assert [one["action"] for one in contexts] == ["paged", "one", "paged", "read"]
    assert {(one["workspace"], one["transport"]) for one in contexts} == {("north", "mcp")}
    assert payloads[0][0]["affordances"]["cancel"]["tool"] == "cancel"


@_VIEWS
def test_a_cut_may_query_on_either_transport(is_async: bool) -> None:
    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        assert Invoice.objects.exists()
        return _drops_number(binding, payload, call_context)

    server = _server(cut)
    for place in (_calls("paged"), _in_process, _read):
        assert SECRET not in str(place(server, is_async))


def test_a_cut_changing_what_it_was_handed_leaves_the_projects_own_object_alone() -> None:
    class Account:
        def __init__(self) -> None:
            self.owner = SECRET

        def __str__(self) -> str:
            return self.owner

    held = {"plain": SECRET, "nested": {"rows": [SECRET]}, "pair": ([SECRET],), "leaf": Account()}

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        del payload["plain"]
        payload["nested"]["rows"].clear()
        payload["pair"][0].clear()
        payload["leaf"].owner = "gone"
        return payload

    server = _server(cut)
    server.register_tool(_raw(held), name="held")
    assert json.loads(_tool(server, "held")["content"][0]["text"]) == {
        "nested": {"rows": []},
        "pair": [[]],
        "leaf": "gone",
    }
    assert (held["plain"], held["nested"], held["pair"]) == (
        SECRET,
        {"rows": [SECRET]},
        ([SECRET],),
    )
    assert held["leaf"].owner == SECRET


def test_nothing_presented_a_view_and_a_failed_call_are_not_the_cuts() -> None:
    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        raise AssertionError("asked")  # pragma: no cover

    def fails() -> None:
        raise ServiceError(SECRET)

    def breaks() -> None:
        raise LookupError(SECRET)

    server = _server(
        cut,
        exception_map={LookupError: lambda exc: build_error_tool_result(str(exc), error_type="x")},
    )
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=lambda: None, permissions=OPEN, allow_none=True
        ),
        name="nothing",
    )
    server.register_tool(ServiceSpec(service=fails, permissions=OPEN), name="fails")
    server.register_tool(ServiceSpec(service=breaks, permissions=OPEN), name="breaks")
    server.resources.register(
        ResourceBinding(
            name="view", uri_template="view://1", description=None, selector=lambda: SECRET
        )
    )
    assert _tool(server, "nothing")["structuredContent"] == {}
    assert SECRET in str(_tool(server, "fails"))
    assert SECRET in str(_tool(server, "breaks"))
    assert SECRET in str(_rpc(server, False, "resources/read", {"uri": "view://1"}))


@_VIEWS
def test_a_tuple_of_rows_is_cut_like_a_list(is_async: bool) -> None:
    rows = tuple({"number": SECRET, "amount_cents": n} for n in (1, 2))
    server = _server(_drops_number)
    server.register_tool(_raw(lambda: rows), name="pair")
    answer = _tool(server, "pair", is_async)
    assert SECRET not in str(answer)
    assert [row["amount_cents"] for row in _wire_rows(answer)] == [1, 2]
    assert all("number" not in row for row in _wire_rows(answer))


@pytest.mark.parametrize("value", [SECRET, 7, b"\x89PNG", memoryview(b"\x89PNG")])
def test_a_value_that_is_no_row_is_cut_too(value: Any) -> None:
    seen: list[Any] = []

    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        seen.append(payload)
        return "cut"

    server = _server(cut)
    server.register_tool(_raw(value), name="value")
    assert _tool(server, "value")["content"] == [{"type": "text", "text": '"cut"'}]
    assert seen == [value]


# ----- links: a row's values travel in a link's arguments too -----


@pytest.mark.parametrize("name", ["paged", "listed", "one"])
def test_only_the_link_reading_a_cut_field_loses_its_tool(name: str) -> None:
    for row in _wire_rows(_tool(_server(_pops_number), name)):
        assert row["affordances"] == {
            "cancel": {"available": True},
            "pay": {"available": True, "tool": "pay", "arguments": {"amount_cents": 1}},
        }


@pytest.mark.parametrize("left", [2, 1.0, True, None, "1", [1]])
def test_a_field_changed_in_value_or_only_in_type_is_a_changed_field(left: Any) -> None:
    (row, _) = _wire_rows(
        _tool(_server(_rewrites(lambda row: row.update(amount_cents=left))), "paged")
    )
    assert row["affordances"]["pay"] == {"available": True}
    assert row["affordances"]["cancel"]["arguments"] == {"number": SECRET}


@dataclass
class _Contact:
    phone: str


@dataclass
class _Tagged:
    number: str
    contact: _Contact
    tags: list[str]


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row["contact"].update(phone="gone"),
        lambda row: row["contact"].clear(),
        lambda row: row["tags"].clear(),
    ],
)
def test_a_field_changed_below_its_surface_is_a_changed_field(change: Any) -> None:
    def tagged() -> Any:
        invoice = Invoice.objects.first()
        invoice.contact, invoice.tags = _Contact(SECRET), [SECRET]
        return invoice

    target = ServiceSpec(
        service=lambda **reads: None,
        permissions=OPEN,
        reads=Parameters([Parameter("contact", "object"), Parameter("tags", "array")]),
    )
    server = _server(_rewrites(change))
    server.register_tool(target, name="target")
    spec = _invoices(
        SelectorKind.RETRIEVE,
        selector=tagged,
        presenter=DataclassPresenter(_Tagged),
        affordances={"go": SpecLink(target, arguments={"contact": "contact", "tags": "tags"})},
    )
    server.register_tool(spec, name="tagged")
    assert _wire_rows(_tool(server, "tagged"))[0]["affordances"] == {"go": {"available": True}}


def test_a_cut_that_changes_nothing_sends_what_no_cut_sends() -> None:
    server, uncut = _server(lambda binding, payload, call_context: payload), _server()
    for name in ("paged", "listed", "one"):
        assert _tool(server, name) == _tool(uncut, name)
    assert _read(server, False) == _read(uncut, False)


@pytest.mark.parametrize(
    ("left", "sent"),
    [
        (lambda links: None, None),
        (lambda links: list(links.values()), None),
        (lambda links: {"cancel": [links["cancel"]], "pay": links["pay"]}, {"pay"}),
        (lambda links: {"renamed": links["cancel"], "pay": links["pay"]}, {"renamed", "pay"}),
        (lambda links: MappingProxyType(links), {"cancel", "pay"}),
    ],
    ids=["none", "list", "entry", "renamed", "proxy"],
)
def test_a_cut_that_rewrites_the_affordances_still_leaks_no_link(left: Any, sent: Any) -> None:
    def change(row: dict[str, Any]) -> None:
        del row["number"]
        row["affordances"] = left(row["affordances"])

    result = _tool(_server(_rewrites(change)), "paged")
    assert SECRET not in str(result)
    for row in _wire_rows(result):
        assert (set(row["affordances"]) if "affordances" in row else None) == sent


def test_a_cut_may_drop_the_affordances() -> None:
    def change(row: dict[str, Any]) -> None:
        del row["number"], row["affordances"]

    rows = _wire_rows(_tool(_server(_rewrites(change)), "paged"))
    assert all(set(row) == {"id", "amount_cents", "sent"} for row in rows)


def test_a_resource_names_no_tool_so_a_link_that_cannot_bind_is_no_fault_of_its_read() -> None:
    by_pk = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda **reads: None,
        reads=Parameters([Parameter("pk", "integer", required=True)]),
    )
    needs = ServiceSpec(service=lambda: None, permissions=OPEN, instance_selector_spec=by_pk)
    server = _server(_pops_number)
    spec = _invoices(SelectorKind.RETRIEVE, affordances={"go": needs})
    with pytest.raises(ImproperlyConfigured, match="pk"):
        link_bindings(spec)
    server.register_resource(spec, name="unbound", uri_template="row://unbound")
    (row,) = _contents(_rpc(server, False, "resources/read", {"uri": "row://unbound"})["result"])
    assert row["affordances"] == {"go": {"available": True}}
    assert "number" not in row


# ----- a failing cut sends nothing -----


def _raises(binding: Any, payload: Any, call_context: Any) -> Any:
    raise ValueError(str(payload))


async def _awaits(binding: Any, payload: Any, call_context: Any) -> Any:
    return payload  # pragma: no cover


def _raises_configured(binding: Any, payload: Any, call_context: Any) -> Any:
    raise ImproperlyConfigured(str(payload))


_ANY_SHAPE = {
    "raises": _raises,
    "configured": _raises_configured,
    "awaitable": _awaits,
    "none": lambda binding, payload, call_context: None,
    "text": lambda binding, payload, call_context: str(payload),
    "file": lambda binding, payload, call_context: FileResult(SECRET.encode(), "a.txt"),
}
_LIST_ONLY = {
    "shorter": lambda binding, payload, call_context: payload[:1],
    "longer": lambda binding, payload, call_context: [*payload, *payload],
    "mapping": lambda binding, payload, call_context: payload[0],
    "generator": lambda binding, payload, call_context: (row for row in payload),
    "null_row": lambda binding, payload, call_context: [None, *payload[1:]],
    "list_row": lambda binding, payload, call_context: [list(row.values()) for row in payload],
    "awaitable_row": lambda binding, payload, call_context: [
        _awaits(binding, payload[0], call_context),
        payload[1],
    ],
}
_MAPPING_ONLY = {"listed": lambda binding, payload, call_context: [payload]}


def _faulty(*cuts: dict[str, Any]) -> Any:
    named = {name: cut for group in cuts for name, cut in group.items()}
    return pytest.mark.parametrize("cut", list(named.values()), ids=list(named))


def _maps_everything(exc: Exception) -> Any:
    return build_error_tool_result(str(exc), error_type="mapped")  # pragma: no cover


def _refused(server: MCPServer, is_async: bool, method: str, **params: Any) -> None:
    answer = _rpc(server, is_async, method, params)
    assert "error" in answer, answer
    assert answer["error"]["code"] == -32603
    assert SECRET not in str(answer)


@_VIEWS
@_faulty(_ANY_SHAPE, _LIST_ONLY)
def test_a_failing_cut_of_a_list_sends_no_row(is_async: bool, cut: Any) -> None:
    server = _server(cut, exception_map={Exception: _maps_everything})
    for name in ("paged", "listed"):
        _refused(server, is_async, "tools/call", name=name, arguments={})
    with pytest.raises(ImproperlyConfigured, match="result_cut") as raised:
        _tool(server, "paged", is_async)
    assert SECRET not in str(raised.value)
    assert raised.value.__cause__ is not None


@_VIEWS
@_faulty(_ANY_SHAPE, _MAPPING_ONLY)
def test_a_failing_cut_of_one_object_sends_no_row(is_async: bool, cut: Any) -> None:
    server = _server(cut, exception_map={Exception: _maps_everything})
    _refused(server, is_async, "tools/call", name="one", arguments={})
    _refused(server, is_async, "resources/read", uri="row://1")


@_faulty(_ANY_SHAPE, _LIST_ONLY)
def test_a_cut_failing_in_the_worker_fails_the_task_and_stores_no_row(cut: Any) -> None:
    server = _server(cut)
    params = {"name": "queued", "arguments": {}}
    task_id = _rpc(server, False, "tools/call", params)["result"]["taskId"]
    with pytest.raises(ImproperlyConfigured, match="result_cut"):
        server.run_task(task_id)
    task = server.task_store.get(task_id).task
    assert task.status.value == "failed"
    assert "result_cut" in task.status_message
    assert SECRET not in str(task)


def test_a_row_the_cut_cannot_be_handed_a_copy_of_is_not_sent() -> None:
    server = _server(lambda binding, payload, call_context: payload)
    server.register_tool(_raw(lambda: {"rows": (row for row in [SECRET])}), name="stream")
    with pytest.raises(ImproperlyConfigured, match="result_cut"):
        _tool(server, "stream")


def test_a_cut_failing_after_a_write_leaves_the_write_done() -> None:
    def write() -> dict[str, str]:
        return {"number": Invoice.objects.create(number="written").number}

    server = _server(_raises)
    server.register_tool(ServiceSpec(service=write, permissions=OPEN), name="write")
    with pytest.raises(ImproperlyConfigured, match="result_cut"):
        _tool(server, "write")
    assert Invoice.objects.filter(number="written").exists()


# ----- files -----


class _File(io.BytesIO):
    """A file noting whether it was read, failing to close when told to."""

    def __init__(self, data: bytes, *, stuck: bool = False) -> None:
        super().__init__(data)
        self.was_read = False
        self.stuck = stuck

    def read(self, *size: Any) -> bytes:
        self.was_read = True
        return super().read(*size)

    def close(self) -> None:
        super().close()
        if self.stuck:
            raise OSError(SECRET)


def _file_server(cut: Any, handed: _File) -> MCPServer:
    server = _server(cut)
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda: FileResult(handed, "invoice.pdf"),
        presenter=FilePresenter("application/pdf"),
        permissions=OPEN,
    )
    served = ServiceSpec(
        service=lambda: FileResult(handed, "invoice.pdf"),
        presenter=FilePresenter("application/pdf"),
        permissions=OPEN,
    )
    server.register_resource(spec, name="file", uri_template="file://1")
    server.register_tool(served, name="file")
    return server


_FILE_FAULTS = {
    **_ANY_SHAPE,
    "file": lambda binding, payload, call_context: {"content": payload.content.getvalue()},
    "listed": lambda binding, payload, call_context: [payload],
}


@_VIEWS
@pytest.mark.parametrize("method", ["tools/call", "resources/read"])
@_faulty(_FILE_FAULTS)
def test_a_failing_cut_of_a_file_closes_it(method: str, is_async: bool, cut: Any) -> None:
    handed = _File(SECRET.encode())
    params = {"uri": "file://1"} if method == "resources/read" else {"name": "file"}
    _refused(_file_server(cut, handed), is_async, method, **params)
    assert handed.closed
    assert not handed.was_read


def test_a_file_that_fails_to_close_does_not_speak_for_the_fault() -> None:
    server = _file_server(_raises, _File(b"", stuck=True))
    with pytest.raises(ImproperlyConfigured, match="result_cut"):
        _tool(server, "file")


def test_a_file_answered_for_rows_is_closed() -> None:
    made = _File(b"rows")
    server = _server(lambda binding, payload, call_context: FileResult(made, "a.txt"))
    with pytest.raises(ImproperlyConfigured, match="result_cut"):
        _tool(server, "paged")
    assert made.closed


@_VIEWS
def test_a_file_is_handed_over_unread_and_sent_as_the_cut_left_it(is_async: bool) -> None:
    def keeps(binding: Any, payload: Any, call_context: Any) -> Any:
        assert not payload.content.was_read
        return payload

    redacted: list[_File] = []

    def replaces(binding: Any, payload: Any, call_context: Any) -> Any:
        redacted.append(_File(b"redacted"))
        return FileResult(redacted[-1], "cut.pdf", "application/pdf")

    for cut, blob in ((keeps, "U0VDUkVULTc="), (replaces, "cmVkYWN0ZWQ=")):
        for method, params in (
            ("tools/call", {"name": "file"}),
            ("resources/read", {"uri": "file://1"}),
        ):
            handed = _File(SECRET.encode())
            result = _rpc(_file_server(cut, handed), is_async, method, params)["result"]
            assert f"'blob': '{blob}'" in str(result)
            assert handed.closed
    assert len(redacted) == 2 and all(made.closed for made in redacted)


def test_a_replacement_may_read_the_file_it_was_handed() -> None:
    def cut(binding: Any, payload: Any, call_context: Any) -> Any:
        chunks = (payload.content.read().replace(b"SECRET", b"x") for _ in range(1))
        return FileResult(chunks, payload.filename, payload.content_type)

    handed = _File(SECRET.encode())
    assert "'blob': 'eC03'" in str(_tool(_file_server(cut, handed), "file"))
    assert handed.closed


# ----- what else could carry a row -----


def test_a_resource_links_block_is_built_from_the_cut_row() -> None:
    rows = [{"uri": "row://1", "name": "One", "description": SECRET}]
    server = _server(_rewrites(lambda row: row.pop("description")))
    server.register_tool(
        _raw(lambda: rows, SelectorKind.LIST),
        name="links",
        paginate=False,
        content_kind=ToolContentKind.RESOURCE_LINK,
    )
    result = _tool(server, "links")
    assert result["content"][0]["uri"] == "row://1"
    assert SECRET not in str(result)


def test_an_invalidation_is_rendered_from_the_cut_row() -> None:
    class Broker:
        def __init__(self) -> None:
            self.topics: list[str] = []

        async def publish(self, topic: str, payload: dict[str, Any]) -> int:
            self.topics.append(topic)
            return 0

    broker = Broker()
    server = _server(_pops_number, subscription_broker=broker)
    server.register_tool(
        ServiceSpec(service=lambda: {"id": 7, "number": SECRET}, permissions=OPEN),
        name="write",
        invalidates=("row://{number}", "row://{id}"),
    )
    _rpc(server, False, "tools/call", {"name": "write", "arguments": {}})
    assert len(broker.topics) == 1
    assert broker.topics[0].endswith("row://7")


def test_a_result_over_the_ceiling_is_measured_after_the_cut() -> None:
    Invoice.objects.update(number=SECRET * 30)
    config = build_mcp_config(max_result_bytes=1800)
    assert _tool(_server(config=config), "paged", True)["isError"] is True
    assert "isError" not in _tool(_server(_pops_number, config=config), "paged", True)


def test_a_fault_is_logged_with_its_cause_and_never_answered_with_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR):
        _refused(_server(_raises), False, "tools/call", name="paged", arguments={})
    assert "result_cut" in caplog.text


# ----- the addresses a write announces -----

_ADDRESSES = ("customers://{number}", "orders://{id}")
_REVEALS = {"invalidates_may_reveal_cut_fields": True}
_EITHER_WAY = pytest.mark.parametrize("reveals", [{}, _REVEALS], ids=["default", "opted_in"])


class _Broker:
    """Keeps each address announced, or fails naming the topic it was handed."""

    def __init__(self, *, fails: bool = False) -> None:
        self.uris: list[str] = []
        self.fails = fails

    async def subscribe(self, topics: frozenset[str]) -> Any: ...

    def unsubscribe(self, queue: Any) -> None: ...

    async def publish(self, topic: str, payload: dict[str, Any]) -> int:
        if self.fails:
            raise ValueError(f"cannot publish {topic}")
        if payload["method"] == "notifications/resources/updated":
            self.uris.append(payload["params"]["uri"])
        return 0


def _writer(cut: Any, service: Any = None, *, server: Any = None, **knobs: Any) -> MCPServer:
    """``_server`` with one service tool, ``write``, answering ``service`` or a secret row."""
    built = _server(cut, **{"subscription_broker": _Broker(), **(server or {})})
    spec = service
    if not isinstance(service, ServiceSpec):
        row = {"id": 7, "number": SECRET} if service is None else service
        spec = ServiceSpec(
            service=row if callable(row) else lambda: row,
            permissions=OPEN,
            reads=Parameters([Parameter("note", "string"), Parameter("number", "string")]),
        )
    built.register_tool(spec, name="write", **{"invalidates": _ADDRESSES, **knobs})
    return built


def _written(route: str, server: MCPServer, **arguments: Any) -> str:
    """Everything the caller of ``write`` is sent over ``route``, a stored task included."""
    params = {"name": "write", "arguments": arguments}
    if route == "acall_tool":
        return str(async_to_sync(server.acall_tool)("write", arguments, user=None))
    if route != "task":
        meta = {"progressToken": "p"} if route == "streamed" else {}
        return str(_rpc(server, route != "sync", "tools/call", params, **meta))
    created = _rpc(server, False, "tools/call", params)
    task_id = created["result"]["taskId"]
    try:
        server.run_task(task_id)
    except Exception as exc:  # noqa: BLE001
        created["raised"] = str(exc)
    polled = _rpc(server, False, "tasks/get", {"taskId": task_id})
    return f"{created} {server.task_store.get(task_id)} {polled}"


def _knobs(route: str) -> dict[str, Any]:
    return {"task_policy": TaskPolicy.REQUIRED} if route == "task" else {}


_ROUTES = pytest.mark.parametrize("route", ["sync", "async", "streamed", "task", "acall_tool"])


@_ROUTES
def test_by_default_an_address_is_rendered_from_the_cut_row(route: str) -> None:
    server = _writer(_pops_number, **_knobs(route))
    assert SECRET not in _written(route, server)
    assert server.subscription_broker.uris == ["orders://7"]


@_ROUTES
def test_an_opted_in_tool_announces_the_cut_field_and_tells_its_caller_nothing(
    route: str, caplog: pytest.LogCaptureFixture
) -> None:
    server = _writer(_pops_number, **_REVEALS, **_knobs(route))
    with caplog.at_level(logging.DEBUG):
        said = _written(route, server)
    assert "'id': 7" in said
    assert SECRET not in said
    assert SECRET not in caplog.text
    assert server.subscription_broker.uris == [f"customers://{SECRET}", "orders://7"]


def test_call_tool_announces_nothing_opted_in_or_not() -> None:
    server = _writer(_pops_number, **_REVEALS)
    assert SECRET not in str(_tool(server, "write"))
    assert server.subscription_broker.uris == []


def _registered(knobs: dict[str, Any]) -> MCPServer:
    server = _server(_pops_number, subscription_broker=_Broker())
    write = ServiceSpec(service=lambda: {"id": 7, "number": SECRET}, permissions=OPEN)
    overrides = {"write": {"invalidates": _ADDRESSES, **knobs}}
    server.register_tools(
        SpecRegistry([RegisteredSpec(name="write", spec=write)]), overrides=overrides
    )
    return server


def _built_by_hand(knobs: dict[str, Any]) -> MCPServer:
    server = _server(_pops_number, subscription_broker=_Broker())
    write = ServiceSpec(service=lambda: {"id": 7, "number": SECRET}, permissions=OPEN)
    server.tools.register(
        KernelToolBinding(
            name="write", description=None, spec=write, invalidates=_ADDRESSES, **knobs
        )
    )
    return server


@pytest.mark.parametrize("build", [_registered, _built_by_hand])
def test_every_way_to_register_a_tool_is_off_by_default(build: Any) -> None:
    for knobs, announced in (
        ({}, ["orders://7"]),
        (_REVEALS, [f"customers://{SECRET}", "orders://7"]),
    ):
        server = build(knobs)
        assert SECRET not in _written("sync", server)
        assert server.subscription_broker.uris == announced


@pytest.mark.parametrize(
    ("reveals", "heard"), [({}, None), (_REVEALS, f"customers://{SECRET}")], ids=["off", "on"]
)
async def test_a_restricted_writer_watching_a_guessed_address(
    reveals: dict[str, Any], heard: str | None
) -> None:
    """The caller the field is cut for hears its value on its own stream only if opted in."""
    broker = InMemorySubscriptionBroker()
    server = await sync_to_async(_writer)(
        _pops_number, server={"subscription_broker": broker}, **reveals
    )
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda number: None,
            permissions=OPEN,
            allow_none=True,
            reads=Parameters([Parameter("number", "string", required=True)]),
        ),
        name="customer",
        uri_template="customers://{number}",
    )

    async def post(method: str, params: dict[str, Any], **headers: str) -> Any:
        meta = {
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}
        return await AsyncClient().post(
            "/mcp/",
            data=json.dumps(body),
            content_type="application/json",
            headers={"Mcp-Protocol-Version": MODERN, "Mcp-Method": method, **headers},
        )

    guesses = ["customers://other", f"customers://{SECRET}"]
    with override_settings(ROOT_URLCONF=urlconf_for(server, is_async=True)):
        stream = await post(
            "subscriptions/listen", {"notifications": {"resourceSubscriptions": guesses}}
        )
        frames = stream.streaming_content.__aiter__()
        granted = json.loads((await anext(frames)).removeprefix(b"data: "))
        assert granted["params"]["notifications"]["resourceSubscriptions"] == guesses
        wrote = await post(
            "tools/call", {"name": "write", "arguments": {}}, **{"Mcp-Name": "write"}
        )
        assert SECRET not in wrote.content.decode()
        (queue,) = [queue for queue, _topics in broker._topics_by_queue.values()]
        sent = json.loads((await anext(frames)).removeprefix(b"data: ")) if queue.qsize() else None
        await stream.streaming_content.aclose()
    assert (sent and sent["params"]["uri"]) == heard


# ----- when an opted-in address is not announced -----


def _fails() -> Any:
    raise ServiceError("Closed.")


@_ROUTES
@pytest.mark.parametrize(
    ("cut", "service", "knobs"),
    [
        (_raises_configured, None, {}),
        (_pops_number, lambda: {"number": SECRET, "note": "x" * 400}, {"max_result_bytes": 300}),
        (_pops_number, _fails, {}),
    ],
    ids=["cut_raises", "over_the_ceiling", "service_fails"],
)
def test_a_call_that_does_not_complete_announces_nothing(
    route: str, cut: Any, service: Any, knobs: dict[str, Any]
) -> None:
    """``customers://`` needs no field, so an announcement made early would show."""
    addresses = (*_ADDRESSES, "customers://")
    server = _writer(cut, service, **{**_REVEALS, **_knobs(route), **knobs}, invalidates=addresses)
    try:
        assert SECRET not in _written(route, server)
    except ImproperlyConfigured as raised:
        assert route == "acall_tool"
        assert SECRET not in str(raised)
    assert server.subscription_broker.uris == []


# ----- what an opted-in address is rendered from -----

_UNSTRUCTURED = {"include_structured_content": False, "include_output_schema": False}
_EVERY = ("customers://{number}", "notes://{note}", "lists://{items}", "customers://")


@_EITHER_WAY
@pytest.mark.parametrize("cut", [None, lambda binding, payload, call_context: payload])
@pytest.mark.parametrize(
    ("result", "knobs", "announced"),
    [
        ({"number": "1"}, {}, ["customers://1", "notes://sent"]),
        ({"number": "1", "note": None}, {}, ["customers://1"]),
        ({"number": "1"}, _UNSTRUCTURED, ["notes://sent"]),
        ([{"number": "1"}], {}, ["notes://sent", "lists://[{'number': '1'}]"]),
        (({"number": "1"},), _UNSTRUCTURED, ["notes://sent"]),
        (None, {}, ["notes://sent"]),
        ("1", {}, ["notes://sent"]),
    ],
    ids=["object", "null", "unstructured", "list", "unstructured_list", "none", "scalar"],
)
def test_with_nothing_cut_opting_in_changes_no_address(
    cut: Any, reveals: dict[str, Any], result: Any, knobs: dict[str, Any], announced: list[str]
) -> None:
    server = _writer(cut, lambda: result, **{**knobs, **reveals, "invalidates": _EVERY})
    _written("acall_tool", server, note="sent")
    assert server.subscription_broker.uris == [*announced, "customers://"]


@pytest.mark.parametrize("cut", [None, lambda binding, payload, call_context: payload])
def test_a_mapping_that_is_no_dict_is_announced_alike_opted_in_or_not(cut: Any) -> None:
    said = []
    for reveals in ({}, _REVEALS):
        server = _writer(cut, MappingProxyType({"id": 7, "number": "1"}), **reveals)
        _written("acall_tool", server)
        said.append(server.subscription_broker.uris)
    assert said[0] == said[1]
    assert said[0] == ([] if cut is None else ["customers://1", "orders://7"])


def test_an_opted_in_address_reads_the_cut_field_of_a_mapping_that_is_no_dict() -> None:
    server = _writer(_pops_number, MappingProxyType({"id": 7, "number": SECRET}), **_REVEALS)
    _written("acall_tool", server)
    assert server.subscription_broker.uris == [f"customers://{SECRET}", "orders://7"]


@pytest.mark.parametrize(
    ("reveals", "announced"), [({}, "customers://mine"), (_REVEALS, f"customers://{SECRET}")]
)
def test_the_argument_a_cut_uncovers_fills_only_a_default_address(
    reveals: dict[str, Any], announced: str
) -> None:
    server = _writer(_pops_number, **reveals)
    _written("sync", server, number="mine")
    assert server.subscription_broker.uris[0] == announced


@pytest.mark.parametrize(("reveals", "announced"), [({}, ["customers://hidden"]), (_REVEALS, [])])
def test_a_value_the_cut_wrote_is_not_announced_by_an_opted_in_tool(
    reveals: dict[str, Any], announced: list[str]
) -> None:
    server = _writer(
        _rewrites(lambda row: row.update(number="hidden")), {"number": None}, **reveals
    )
    _written("sync", server)
    assert server.subscription_broker.uris == announced


def test_a_field_marked_hidden_from_every_agent_is_never_announced() -> None:
    row = SimpleNamespace(id=7, number=SECRET, amount_cents=1, sent=True, status="PAID")
    spec = ServiceSpec(
        service=lambda: row, presenter=DataclassPresenter(AgentInvoiceOutput), permissions=OPEN
    )
    addresses = (*_ADDRESSES, "sent://{sent}")
    server = _writer(_pops_number, spec, **_REVEALS, invalidates=addresses)
    _written("sync", server)
    assert server.subscription_broker.uris == [f"customers://{SECRET}", "orders://7"]


@_EITHER_WAY
def test_a_mapped_answer_that_is_no_error_announces_its_own_fields(reveals: dict[str, Any]) -> None:
    answers = {ValueError: lambda exc: build_tool_result({"id": 8})}

    def service() -> Any:
        raise ValueError(SECRET)

    server = _writer(_pops_number, service, server={"exception_map": answers}, **reveals)
    assert SECRET not in _written("sync", server)
    assert server.subscription_broker.uris == ["orders://8"]


# ----- a failure while an opted-in address is announced -----


class _Unprintable:
    """A value whose ``str`` fails with the value in its text."""

    def __str__(self) -> str:
        raise ValueError(SECRET)


@_ROUTES
def test_an_address_that_cannot_be_rendered_is_a_fault_naming_no_value(
    route: str, caplog: pytest.LogCaptureFixture
) -> None:
    mapped = {"exception_map": {Exception: _maps_everything}}
    service = lambda: {"number": _Unprintable()}  # noqa: E731
    server = _writer(_pops_number, service, server=mapped, **_REVEALS, **_knobs(route))
    if route == "acall_tool":
        with pytest.raises(ImproperlyConfigured, match="'write'.*invalidates") as raised:
            _written(route, server)
        said = str(raised.value)
    else:
        said = _written(route, server)
    assert SECRET not in said + caplog.text
    assert server.subscription_broker.uris == []


def test_with_no_broker_no_address_is_rendered() -> None:
    server = _writer(
        _pops_number,
        lambda: {"id": 7, "number": _Unprintable()},
        server={"subscription_broker": None},
        **_REVEALS,
    )
    assert "'id': 7" in _written("sync", server)


@_ROUTES
def test_a_broker_failing_on_an_opted_in_address_does_not_repeat_it(
    route: str, caplog: pytest.LogCaptureFixture
) -> None:
    failing = {"subscription_broker": _Broker(fails=True)}
    server = _writer(_pops_number, server=failing, **_REVEALS, **_knobs(route))
    if route == "acall_tool":
        with pytest.raises(RuntimeError, match="ValueError") as raised, transaction.atomic():
            _written(route, server)
        said = str(raised.value)
    else:
        said = _written(route, server)
    assert SECRET not in said + caplog.text


# ----- the output schema -----


@pytest.mark.parametrize("config", [None, build_mcp_config(include_output_schema=True)])
def test_with_a_cut_only_a_tool_registered_with_a_schema_advertises_one(config: Any) -> None:
    server = _server(_drops_number, config=config)
    server.register_tool(_invoices(), name="promised", include_output_schema=True)
    server.register_tool(_invoices(), name="refused", include_output_schema=False)
    tools = _listing(server)
    assert {name for name, tool in tools.items() if "outputSchema" in tool} == {"promised"}
    uncut = _listing(_server(config=config))
    assert {"paged", "listed", "one"} <= {n for n, tool in uncut.items() if "outputSchema" in tool}


def test_a_cut_tool_with_no_schema_has_nothing_to_conform_to_and_is_told_why() -> None:
    server = _server(_drops_number)
    with pytest.raises(AssertionError, match="result_cut"):
        assert_tool_result_conforms(_listing(server)["paged"], _tool(server, "paged"))


def test_a_cut_keeping_every_field_conforms_to_the_schema_it_opted_into() -> None:
    server = _server(_rewrites(lambda row: row.update(number="withheld")))
    server.register_tool(_invoices(), name="promised", include_output_schema=True)
    assert_tool_result_conforms(_listing(server)["promised"], _tool(server, "promised"))


def test_a_cut_tool_may_leave_out_structured_content_and_say_nothing_of_the_schema() -> None:
    server = _server(_drops_number)
    server.register_tool(_invoices(), name="text", include_structured_content=False)
    result = _tool(server, "text")
    assert "structuredContent" not in result
    assert SECRET not in str(result)
