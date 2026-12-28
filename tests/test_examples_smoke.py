from __future__ import annotations

import ast
import base64
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

_EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"
_EXAMPLES = [
    pytest.param("invoicing", "invoicing.settings", "invoices.mcp", id="invoicing"),
    pytest.param("job_status", "job_status.settings", "jobs.mcp", id="job_status"),
]


# What the examples declare their operations with is the kernel, so nothing in
# them may reach for DRF or drf-services.
_NOT_THE_KERNEL = ("rest_framework", "rest_framework_services", "rest_framework_dataclasses")


def _foreign_imports(root: Path) -> list[str]:
    """``path: module`` for every import under ``root`` from DRF or drf-services."""
    found: list[str] = []
    for source in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            found.extend(
                f"{source.relative_to(root)}: {module}"
                for module in modules
                if module.split(".")[0] in _NOT_THE_KERNEL
            )
    return found


def test_no_example_imports_drf_or_drf_services() -> None:
    assert _foreign_imports(_EXAMPLES_DIR) == []


@pytest.mark.parametrize(("project", "settings_module", "mcp_module"), _EXAMPLES)
def test_no_example_installs_drf(project: str, settings_module: str, mcp_module: str) -> None:
    """An installed app is reached by Django's app loading, not an import the guard can see."""
    settings_file = _EXAMPLES_DIR / project / Path(*settings_module.split("."))
    assert "rest_framework" not in settings_file.with_suffix(".py").read_text()


def _run_in_example(project: str, code: str, *args: str) -> str:
    """Run ``code`` in ``project``'s own interpreter and settings; return its stdout."""
    result = subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=_EXAMPLES_DIR / project,
        env={**os.environ, "DJANGO_SETTINGS_MODULE": f"{project}.settings"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize(("project", "settings_module", "mcp_module"), _EXAMPLES)
def test_example_build_server(project: str, settings_module: str, mcp_module: str) -> None:
    code = f"import django; django.setup()\nimport {mcp_module} as m\nm.build_server()"
    _run_in_example(project, code)


# Runs inside the invoicing project: an in-memory database, three invoices, and
# two ``tools/call`` posts over the real JSON-RPC endpoint the project mounts.
# The replies are printed as JSON for the test to read, so the assertions stay
# here rather than in a string.
_INVOICING_FIELD_SELECTION = textwrap.dedent(
    """
    import json

    import django
    from django.conf import settings

    # Before setup, so no connection has read the on-disk name yet.
    settings.DATABASES["default"]["NAME"] = ":memory:"
    django.setup()

    from django.core.management import call_command
    from django.test import Client

    from invoices.models import Invoice

    call_command("migrate", verbosity=0)
    for number, amount in (("INV-A", 300), ("INV-B", 100), ("INV-C", 200)):
        Invoice.objects.create(number=number, amount_cents=amount)

    client = Client(HTTP_ORIGIN="http://localhost", HTTP_AUTHORIZATION="Bearer demo-clerk")
    initialized = client.post(
        "/mcp/",
        data=json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "0"},
            },
        }),
        content_type="application/json",
        HTTP_MCP_PROTOCOL_VERSION="2025-11-25",
    )
    headers = {
        "HTTP_MCP_PROTOCOL_VERSION": "2025-11-25",
        "HTTP_MCP_SESSION_ID": initialized["Mcp-Session-Id"],
    }

    def call(arguments):
        response = client.post(
            "/mcp/",
            data=json.dumps({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "invoices.list", "arguments": arguments},
            }),
            content_type="application/json",
            **headers,
        )
        return {"status": response.status_code, "body": response.json()}

    print(json.dumps({
        "rows": call({"fields": ["number"], "limit": 2}),
        "envelope": call({"fields": ["items"]}),
        "ordered": call({"ordering": ["-amount"], "min_amount": "150", "fields": ["number"]}),
    }))
    """
)


def test_invoicing_field_selection_is_per_item_and_refuses_the_envelope() -> None:
    """The example's paged list tool, selected per row and then against the envelope."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_FIELD_SELECTION))

    rows = replies["rows"]
    assert rows["status"] == 200
    page = rows["body"]["result"]["structuredContent"]
    assert [set(item) for item in page["items"]] == [{"number"}, {"number"}]
    assert page["hasNext"] is True

    envelope = replies["envelope"]
    assert envelope["status"] == 200
    assert envelope["body"]["id"] == 2
    tool_result = envelope["body"]["result"]
    assert tool_result["isError"] is True
    assert json.loads(tool_result["content"][0]["text"])["error"] == {
        "type": "validation_error",
        "message": "Invalid arguments",
        "detail": {
            "fields": {"0": ["Select a valid choice. items is not one of the available choices."]}
        },
    }

    ordered = replies["ordered"]["body"]["result"]["structuredContent"]
    assert ordered["items"] == [{"number": "INV-A"}, {"number": "INV-C"}]


# Runs inside the invoicing project, like the script above: the tool listing and
# ``tools/call`` posts, printed as JSON for the assertions below. ``post``
# reads ``result`` and nothing else, so a call answered with a JSON-RPC error
# fails the script rather than reaching an assertion; ``rpc`` is the whole
# reply, for the one read that is meant to be an error. The client half is
# shared by the scripts that follow; each adds the calls it prints.
_INVOICING_CLIENT = textwrap.dedent(
    """
    import json
    import django
    from django.conf import settings

    settings.DATABASES["default"]["NAME"] = ":memory:"
    django.setup()

    from django.core.management import call_command
    from django.test import Client
    from invoices.models import Invoice

    call_command("migrate", verbosity=0)
    Invoice.objects.create(number="INV-A", amount_cents=100)
    Invoice.objects.create(number="INV-B", amount_cents=50, sent=True)
    client = Client(HTTP_ORIGIN="http://localhost", HTTP_AUTHORIZATION="Bearer demo-clerk")

    def rpc(method, params):
        response = client.post(
            "/mcp/",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
            content_type="application/json",
            HTTP_MCP_PROTOCOL_VERSION="2026-07-28",
            HTTP_MCP_METHOD=method,
            **({"HTTP_MCP_NAME": params.get("name") or params["uri"]}
               if "name" in params or "uri" in params else {}),
        )
        return response.json()

    def post(method, params):
        return rpc(method, params)["result"]

    META = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "smoke", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }

    def call(name, arguments):
        return post("tools/call", {"name": name, "arguments": arguments, "_meta": META})

    listed = post("tools/list", {"_meta": META})
    tools = {tool["name"]: tool for tool in listed["tools"]}
    """
)
_INVOICING_LOOKUP_EMPTY_IDEMPOTENT_SEEDS = _INVOICING_CLIENT + textwrap.dedent(
    """
    print(json.dumps({
        "tools": tools,
        "set_amount": call("invoices.set_amount", {"number": "INV-A", "amount_cents": 250}),
        "no_number": call("invoices.set_amount", {"amount_cents": 250}),
        "already_sent": call("invoices.set_amount", {"number": "INV-B", "amount_cents": 250}),
        "find_miss": call("invoices.find", {"number": "INV-404"}),
        "outstanding": call("invoices.outstanding", {}),
        "currency": call("invoices.outstanding", {"currency": "USD"}),
        "unsent": call("invoices.unsent", {"sent": True}),
        "refused": call("invoices.create", {"number": "INV-C", "amount_cents": -5}),
    }))
    """
)


def test_invoicing_demonstrates_lookup_empty_result_idempotency_and_seeds() -> None:
    replies = json.loads(_run_in_example("invoicing", _INVOICING_LOOKUP_EMPTY_IDEMPOTENT_SEEDS))
    tools = replies["tools"]

    set_amount = tools["invoices.set_amount"]
    assert set(set_amount["inputSchema"]["properties"]) == {"number", "amount_cents"}
    assert set(set_amount["inputSchema"]["required"]) == {"number", "amount_cents"}
    assert set_amount["annotations"]["idempotentHint"] is True
    assert replies["set_amount"]["structuredContent"]["amount_cents"] == 250
    already_sent = replies["already_sent"]
    assert already_sent["isError"] is True
    assert json.loads(already_sent["content"][0]["text"])["error"] == {
        "type": "invoice_already_sent",
        "message": "Invoice INV-B is already sent, so its amount was not set to 250",
    }
    no_number = replies["no_number"]
    assert no_number["isError"] is True
    assert json.loads(no_number["content"][0]["text"])["error"] == {
        "type": "validation_error",
        "message": (
            "Missing required argument(s): `number`. "
            "Look the invoice up with `invoices.list` if you do not have it."
        ),
        "detail": {"number": ["This field is required."]},
    }
    assert tools["invoices.find"]["inputSchema"]["required"] == ["number"]
    assert tools["invoices.list"]["inputSchema"]["properties"]["fields"]["description"] == (
        "Invoice fields to return, e.g. id and number. On a paged result it "
        "applies to each item in `items`, never to the page envelope (`items`, `page`, "
        "`totalPages`, `hasNext`)."
    )

    assert replies["find_miss"]["structuredContent"] == {}
    assert not replies["find_miss"].get("isError")
    # A result cut takes fields out of rows, so no cut tool advertises an ``outputSchema``.
    assert "outputSchema" not in tools["invoices.find"]
    assert "outputSchema" not in set_amount

    assert replies["outstanding"]["structuredContent"] == {
        "amount_cents": 250,
        "currency": "EUR",
    }
    assert "currency" not in tools["invoices.outstanding"]["inputSchema"]["properties"]
    assert replies["currency"]["isError"] is True
    assert json.loads(replies["currency"]["content"][0]["text"])["error"]["detail"] == {
        "currency": ["Unknown argument."]
    }

    unsent_schema = tools["invoices.unsent"]["inputSchema"]
    assert "sent" not in unsent_schema["properties"]
    assert "sent" not in unsent_schema.get("required", [])
    assert not replies["unsent"].get("isError"), replies["unsent"]
    assert [row["number"] for row in replies["unsent"]["structuredContent"]["items"]] == ["INV-A"]

    refused = replies["refused"]
    assert refused["isError"] is True
    error = json.loads(refused["content"][0]["text"])["error"]
    assert error == {
        "type": "validation_error",
        "message": "Invalid arguments",
        "detail": {"amount_cents": ["Ensure this value is greater than or equal to 0."]},
    }


_INVOICING_SPREAD_CLOSED_AND_EMPTY = _INVOICING_CLIENT + textwrap.dedent(
    """
    print(json.dumps({
        "tool": tools["invoices.apply_credit"],
        "partial": call("invoices.apply_credit", {"number": "INV-A", "credit_cents": 40}),
        "typo": call(
            "invoices.apply_credit", {"number": "INV-A", "credit_cents": 5, "memo": "goodwill"}
        ),
        "settles": call("invoices.apply_credit", {"number": "INV-B", "credit_cents": 50}),
        "remaining": dict(Invoice.objects.values_list("number", "amount_cents")),
    }))
    """
)


def test_invoicing_demonstrates_a_closed_spread_schema_and_a_declared_empty_result() -> None:
    """``invoices.apply_credit``, a service tool with no Validator."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_SPREAD_CLOSED_AND_EMPTY))

    input_schema = replies["tool"]["inputSchema"]
    assert set(input_schema["properties"]) == {"number", "credit_cents"}
    assert set(input_schema["required"]) == {"number", "credit_cents"}
    assert input_schema["additionalProperties"] is False
    assert replies["partial"]["structuredContent"]["amount_cents"] == 60

    typo = replies["typo"]
    assert typo["isError"] is True
    assert json.loads(typo["content"][0]["text"])["error"] == {
        "type": "validation_error",
        "message": "Invalid arguments",
        "detail": {"memo": ["Unknown argument."]},
    }

    assert "outputSchema" not in replies["tool"]
    assert not replies["settles"].get("isError")
    assert replies["settles"]["structuredContent"] == {}
    assert replies["remaining"] == {"INV-A": 60}


_INVOICING_RESOURCE_PROMPT_AND_SEND = _INVOICING_CLIENT + textwrap.dedent(
    """
    from invoicing.urls import server

    pk = Invoice.objects.get(number="INV-A").pk
    prompt = server.prompts.get("compose_invoice_email")
    print(json.dumps({
        "pk": pk,
        "prompt_checks": [type(check).__name__ for check in prompt.permissions],
        "read": post("resources/read", {"uri": f"invoices://{pk}", "_meta": META}),
        "missing": rpc("resources/read", {"uri": "invoices://999", "_meta": META}),
        "prompt": post(
            "prompts/get",
            {"name": "compose_invoice_email", "arguments": {"pk": str(pk)}, "_meta": META},
        ),
        "sent": call("invoices.mark_sent", {"pk": pk}),
        "again": call("invoices.mark_sent", {"pk": pk}),
    }))
    """
)


def test_invoicing_serves_its_resource_prompt_and_send_tool() -> None:
    """The ``invoice`` resource, the email prompt and ``invoices.mark_sent``."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_RESOURCE_PROMPT_AND_SEND))
    pk = replies["pk"]

    [contents] = replies["read"]["contents"]
    assert contents["uri"] == f"invoices://{pk}"
    assert contents["mimeType"] == "application/json"
    row = json.loads(contents["text"])
    assert {key: row[key] for key in ("id", "number", "amount_cents", "sent")} == {
        "id": pk,
        "number": "INV-A",
        "amount_cents": 100,
        "sent": False,
    }

    assert replies["missing"]["error"]["code"] == -32602
    assert replies["missing"]["error"]["message"] == "Resource not found: 'invoices://999'"

    assert replies["prompt_checks"] == ["Unrestricted"]
    [message] = replies["prompt"]["messages"]
    assert message["role"] == "user"
    assert "Invoice INV-A for $1.00 is now ready." in message["content"]["text"]

    assert replies["sent"]["structuredContent"]["sent"] is True
    again = replies["again"]
    assert again["isError"] is True
    assert json.loads(again["content"][0]["text"])["error"] == {
        "type": "service_error",
        "message": f"Invoice {pk} is already sent",
    }


_INVOICING_VIEW_IN_PROCESS = textwrap.dedent(
    """
    import asyncio
    import json

    import django

    django.setup()

    from invoices.mcp import build_server

    read = asyncio.run(build_server().aread_resource("ui://invoices/table.html", user=None))
    print(json.dumps(read))
    """
)


def test_invoicing_reads_its_view_in_process_with_the_schemas_permissions() -> None:
    [contents] = json.loads(_run_in_example("invoicing", _INVOICING_VIEW_IN_PROCESS))["contents"]
    assert contents["uri"] == "ui://invoices/table.html"
    assert "<table id='invoices'></table>" in contents["text"]
    assert contents["_meta"]["ui"]["permissions"] == {"clipboardWrite": {}}


_INVOICING_FILE_AND_COLLECTION = _INVOICING_CLIENT + textwrap.dedent(
    """
    Invoice.objects.create(number="INV-C", amount_cents=300)
    pk = Invoice.objects.get(number="INV-A").pk
    print(json.dumps({
        "receipt": post("resources/read", {"uri": f"invoices://{pk}/receipt", "_meta": META}),
        "bulk": tools["invoices.bulk_reprice"]["inputSchema"],
        "repriced": call(
            "invoices.bulk_reprice",
            {"prefix": "INV-", "items": [
                {"number": "INV-A", "amount_cents": 111},
                {"number": "INV-B", "amount_cents": 222},
            ]},
        ),
        "amounts": dict(Invoice.objects.values_list("number", "amount_cents")),
    }))
    """
)


def test_invoicing_serves_a_receipt_file_and_reprices_a_collection() -> None:
    """The ``invoice-receipt`` file resource and the ``invoices.bulk_reprice`` many tool."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_FILE_AND_COLLECTION))

    [contents] = replies["receipt"]["contents"]
    assert contents["mimeType"] == "text/csv"
    assert base64.b64decode(contents["blob"]) == b"number,amount_cents\r\nINV-A,100\r\n"

    assert set(replies["bulk"]["required"]) == {"items", "prefix"}
    assert replies["repriced"].get("isError") is not True, replies["repriced"]
    assert [row["number"] for row in replies["repriced"]["structuredContent"]["items"]] == ["INV-A"]
    assert replies["amounts"] == {"INV-A": 111, "INV-B": 50, "INV-C": 300}


_INVOICING_PER_TRANSPORT = _INVOICING_CLIENT + textwrap.dedent(
    """
    from django_service_specs import build_call_context
    from invoices.validators import WriteOffValidator

    validator = WriteOffValidator()
    print(json.dumps({
        "write_off": tools["invoices.write_off"],
        "without_reason": call("invoices.write_off", {"number": "INV-A"}),
        "with_reason": call("invoices.write_off", {"number": "INV-A", "reason": "Duplicate."}),
        "left": Invoice.objects.filter(number="INV-A").count(),
        "to_no_call": sorted(validator.parameters().names()),
        "to_another_transport": sorted(
            validator.parameters(call_context=build_call_context("cli")).names()
        ),
    }))
    """
)


def test_invoicing_lists_a_field_its_validator_declares_only_to_mcp() -> None:
    """``invoices.write_off`` asks ``reason`` of a caller over MCP, and of no one else."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_PER_TRANSPORT))

    schema = replies["write_off"]["inputSchema"]
    assert set(schema["properties"]) == {"number", "reason"}
    assert set(schema["required"]) == {"number", "reason"}

    without_reason = replies["without_reason"]
    assert without_reason["isError"] is True
    assert json.loads(without_reason["content"][0]["text"])["error"]["detail"] == {
        "reason": ["This field is required."]
    }
    assert not replies["with_reason"].get("isError"), replies["with_reason"]
    assert replies["with_reason"]["structuredContent"] == {}
    assert replies["left"] == 0

    assert replies["to_no_call"] == ["number"]
    assert replies["to_another_transport"] == ["number"]


# Runs inside the invoicing project: the same three invoices, put to each demo token in
# turn, and then to a caller the server cannot place (no token, in process). Each reply is
# printed whole, so a refusal is read as the wire sends it.
_INVOICING_PER_CALLER = _INVOICING_CLIENT + textwrap.dedent(
    """
    from invoices.filters import InvoiceFilterSet
    from invoicing.urls import server

    pk = Invoice.objects.get(number="INV-A").pk

    def as_(token):
        client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {token}"

    def seen_by(token):
        as_(token)
        listing = post("tools/list", {"_meta": META})
        by_name = {tool["name"]: tool for tool in listing["tools"]}
        def named(name, arguments):
            return rpc("tools/call", {"name": name, "arguments": arguments, "_meta": META})
        return {
            "tools": sorted(by_name),
            "list_arguments": sorted(by_name["invoices.list"]["inputSchema"]["properties"]),
            "list": named("invoices.list", {}),
            "filtered": named("invoices.list", {"min_amount": "60"}),
            "ordered": named("invoices.list", {"ordering": ["-amount"]}),
            "created_order": named("invoices.list", {"ordering": ["created"]}),
            "find": named("invoices.find", {"number": "INV-A"}),
            "outstanding": named("invoices.outstanding", {}),
            "read": rpc("resources/read", {"uri": f"invoices://{pk}", "_meta": META}),
            "receipt": rpc("resources/read", {"uri": f"invoices://{pk}/receipt", "_meta": META}),
            "credit": named("invoices.apply_credit", {"number": "INV-A", "credit_cents": 10}),
            "set_amount": named("invoices.set_amount", {"number": "INV-A", "amount_cents": 70}),
        }

    replies = {"clerk": seen_by("demo-clerk"), "intern": seen_by("demo-intern")}
    found = server.call_tool("invoices.find", {"number": "INV-A"}, user=None)
    replies["in_process"] = found.to_dict()
    try:
        server.call_tool("invoices.outstanding", {}, user=None)
        replies["in_process_hidden"] = "answered"
    except KeyError as unknown:
        replies["in_process_hidden"] = str(unknown)
    replies["in_process_listing"] = sorted(
        tool["name"] for tool in server.list_tools(user=None)["tools"]
    )
    declared = getattr(InvoiceFilterSet, "filters_for_call", lambda *, call_context: ())
    replies["no_entry_filters"] = sorted(declared(call_context={}))
    print(json.dumps(replies))
    """
)


def _rows(reply: dict) -> list[dict]:
    return reply["result"]["structuredContent"]["items"]


_INVOICING_VOID = _INVOICING_CLIENT + textwrap.dedent(
    """
    client = Client(HTTP_ORIGIN="http://localhost", HTTP_AUTHORIZATION="Bearer demo-intern")
    print(json.dumps({
        "sent": rpc("tools/call", {
            "name": "invoices.void", "arguments": {"number": "INV-B"}, "_meta": META,
        }),
        "unsent": call("invoices.void", {"number": "INV-A"}),
        "left": sorted(Invoice.objects.values_list("number", flat=True)),
    }))
    """
)
_SETTING_OFF = 'settings.SPEC_MCP = {**settings.SPEC_MCP, "DENIALS_AS_TOOL_ERRORS": False}\n'


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
def test_invoicing_answers_a_refusal_on_the_row_by_its_denials_setting(on: bool) -> None:
    code = _INVOICING_VOID
    if not on:
        code = code.replace("django.setup()\n", _SETTING_OFF + "django.setup()\n", 1)
    replies = json.loads(_run_in_example("invoicing", code))

    if on:
        result = replies["sent"]["result"]
        assert result["isError"] is True, result
        assert json.loads(result["content"][0]["text"]) == {
            "error": {
                "type": "permission_denied",
                "message": "Only a caller holding invoices:amounts may void a sent invoice.",
            }
        }
    else:
        assert replies["sent"]["error"] == {"code": -32006, "message": "Insufficient permission"}
    assert replies["unsent"].get("isError", False) is False, replies
    assert replies["left"] == ["INV-B"]


def test_invoicing_shows_each_caller_its_own_arguments_tools_and_fields() -> None:
    """The clerk holds ``invoices:amounts``, the intern does not; so does a caller unplaced."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_PER_CALLER))
    clerk, intern = replies["clerk"], replies["intern"]
    money_tools = {"invoices.outstanding", "invoices.apply_credit"}
    amount_filters = {"min_amount", "max_amount", "ordering"}

    assert money_tools <= set(clerk["tools"])
    assert not money_tools & set(intern["tools"])
    assert amount_filters <= set(clerk["list_arguments"])
    assert not amount_filters & set(intern["list_arguments"])
    assert {"sent", "created_after", "number"} <= set(intern["list_arguments"])

    assert {row["amount_cents"] for row in _rows(clerk["list"])} == {100, 50}
    assert all("amount_cents" not in row for row in _rows(intern["list"]))
    assert {row["number"] for row in _rows(intern["list"])} == {"INV-A", "INV-B"}
    assert [row["number"] for row in _rows(clerk["filtered"])] == ["INV-A"]
    assert [row["number"] for row in _rows(clerk["ordered"])] == ["INV-A", "INV-B"]

    for withheld in ("filtered", "ordered", "created_order"):
        refused = intern[withheld]["result"]
        assert refused["isError"] is True
        assert "Unknown argument." in json.dumps(refused["content"])

    assert clerk["find"]["result"]["structuredContent"]["amount_cents"] == 100
    assert "amount_cents" not in intern["find"]["result"]["structuredContent"]

    assert clerk["outstanding"]["result"]["structuredContent"]["amount_cents"] == 100
    for hidden in ("outstanding", "credit"):
        assert intern[hidden]["error"]["code"] == -32602
        assert intern[hidden]["error"]["message"].startswith("Unknown tool")

    [clerk_read] = clerk["read"]["result"]["contents"]
    [intern_read] = intern["read"]["result"]["contents"]
    assert json.loads(clerk_read["text"])["amount_cents"] == 100
    assert "amount_cents" not in json.loads(intern_read["text"])
    [clerk_receipt] = clerk["receipt"]["result"]["contents"]
    [intern_receipt] = intern["receipt"]["result"]["contents"]
    assert base64.b64decode(clerk_receipt["blob"]) == b"number,amount_cents\r\nINV-A,100\r\n"
    assert base64.b64decode(intern_receipt["blob"]) == b"number\r\nINV-A\r\n"

    assert clerk["credit"]["result"]["structuredContent"]["amount_cents"] == 90
    assert clerk["set_amount"]["result"]["structuredContent"]["amount_cents"] == 70
    assert "amount_cents" not in intern["set_amount"]["result"]["structuredContent"]

    assert "amount_cents" not in replies["in_process"]["structuredContent"]
    assert "invoices.outstanding" in replies["in_process_hidden"]
    assert replies["in_process_hidden"] != "answered"
    assert not money_tools & set(replies["in_process_listing"])
    assert replies["no_entry_filters"] == ["created_after", "number", "sent"]


# Runs inside the invoicing project with a client carrying no token of its
# own, so each request names the token it sends: none, one the backend does
# not know, one without the prompt's scope, and the clerk's. The status, the
# challenge and the body are printed for the test to read.
_INVOICING_AUTH = textwrap.dedent(
    """
    import json
    from urllib.parse import urlsplit

    import django
    from django.conf import settings

    settings.DATABASES["default"]["NAME"] = ":memory:"
    django.setup()

    from django.core.management import call_command
    from django.test import Client
    from invoices.auth import RESOURCE_URL
    from invoices.models import Invoice

    call_command("migrate", verbosity=0)
    pk = Invoice.objects.create(number="INV-A", amount_cents=100).pk
    client = Client(HTTP_ORIGIN="http://localhost")
    META = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "smoke", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }

    def send(method, name, params, **token):
        response = client.post(
            "/mcp/",
            data=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": META}}
            ),
            content_type="application/json",
            HTTP_MCP_PROTOCOL_VERSION="2026-07-28",
            HTTP_MCP_METHOD=method,
            HTTP_MCP_NAME=name,
            **token,
        )
        return {
            "status": response.status_code,
            "challenge": response.get("WWW-Authenticate"),
            "body": json.loads(response.content) if response.content else None,
        }

    def prompt(**token):
        params = {"name": "compose_invoice_email", "arguments": {"pk": str(pk)}}
        return send("prompts/get", "compose_invoice_email", params, **token)

    INTERN = {"HTTP_AUTHORIZATION": "Bearer demo-intern"}

    # The metadata is fetched where the challenge points, not where the test
    # expects it, so a pointer naming the wrong path fails here.
    anonymous = prompt()
    challenge = anonymous["challenge"] or 'resource_metadata="/no-challenge/"'
    pointer = challenge.split('resource_metadata="')[1].split('"')[0]
    metadata = client.get(urlsplit(pointer).path)
    # RFC 9728 3.1: the origin, the well-known prefix, then the resource's path. Built
    # here from the resource, not from the mount, so a urls.py without
    # ``*server.well_known_urls()`` fails the comparison below with a 404.
    well_known = client.get(
        "/.well-known/oauth-protected-resource" + urlsplit(RESOURCE_URL).path
    )
    print(json.dumps({
        "pk": pk,
        "anonymous": anonymous,
        "unknown": prompt(HTTP_AUTHORIZATION="Bearer not-a-demo-token"),
        "intern": prompt(**INTERN),
        "intern_tool": send(
            "tools/call", "invoices.find",
            {"name": "invoices.find", "arguments": {"number": "INV-A"}}, **INTERN,
        ),
        "intern_read": send(
            "resources/read", f"invoices://{pk}", {"uri": f"invoices://{pk}"}, **INTERN
        ),
        "clerk": prompt(HTTP_AUTHORIZATION="Bearer demo-clerk"),
        "metadata": {
            "status": metadata.status_code,
            "body": json.loads(metadata.content) if metadata.status_code == 200 else None,
        },
        "well_known": {
            "status": well_known.status_code,
            "body": json.loads(well_known.content) if well_known.status_code == 200 else None,
        },
    }))
    """
)


def test_invoicing_authenticates_bearer_tokens_and_gates_its_prompt_on_a_scope() -> None:
    """The example's demo backend and the prompt's ``scopes=`` gate, as a client meets them."""
    replies = json.loads(_run_in_example("invoicing", _INVOICING_AUTH))
    pointer = "http://localhost:8000/mcp/.well-known/oauth-protected-resource"

    for refused, error in (("anonymous", ""), ("unknown", ', error="invalid_token"')):
        assert replies[refused] == {
            "status": 401,
            "challenge": f'Bearer realm="mcp", resource_metadata="{pointer}"{error}',
            "body": {"error": "unauthorized", "error_description": "Authentication required."},
        }

    assert replies["metadata"] == {
        "status": 200,
        "body": {
            "resource": "http://localhost:8000/mcp/",
            "authorization_servers": [],
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["invoices:email", "invoices:amounts"],
        },
    }

    assert replies["well_known"] == replies["metadata"]

    intern = replies["intern"]
    assert intern["status"] == 403
    assert intern["challenge"] == (
        f'Bearer realm="mcp", resource_metadata="{pointer}", '
        'error="insufficient_scope", scope="invoices:email"'
    )
    assert intern["body"] == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {
            "code": -32006,
            "message": "Insufficient permission",
            "data": {"requiredScopes": ["invoices:email"]},
        },
    }

    tool = replies["intern_tool"]
    assert (tool["status"], tool["challenge"]) == (200, None)
    assert "isError" not in tool["body"]["result"]
    found = tool["body"]["result"]["structuredContent"]
    assert (found["number"], "amount_cents" in found) == ("INV-A", False)
    read = replies["intern_read"]
    assert (read["status"], read["challenge"]) == (200, None)
    [contents] = read["body"]["result"]["contents"]
    assert contents["uri"] == f"invoices://{replies['pk']}"
    assert json.loads(contents["text"])["number"] == "INV-A"
    assert "amount_cents" not in json.loads(contents["text"])

    clerk = replies["clerk"]
    assert clerk["status"] == 200
    assert clerk["challenge"] is None
    [message] = clerk["body"]["result"]["messages"]
    assert message["content"]["text"] == (
        "Hello,\n\nInvoice INV-A for $1.00 is now ready. Please remit at your "
        "convenience.\n\n\u2014 Accounting"
    )


# Runs inside the job_status project on a database file, not ``:memory:``: the
# job runs on a worker thread, which opens a connection of its own and would
# see an empty in-memory database. A modern-era call carries no session, so the
# worker has nobody to notify and only the row's status moves.
_JOB_STATUS = textwrap.dedent(
    """
    import json
    import sys
    import time

    import django
    from django.conf import settings

    settings.DATABASES["default"]["NAME"] = sys.argv[1]
    django.setup()

    from django.core.management import call_command
    from django.test import Client

    call_command("migrate", verbosity=0)
    client = Client(HTTP_ORIGIN="http://localhost")
    META = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "smoke", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }

    def rpc(method, params, name):
        response = client.post(
            "/mcp/",
            data=json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": META},
            }),
            content_type="application/json",
            HTTP_MCP_PROTOCOL_VERSION="2026-07-28",
            HTTP_MCP_METHOD=method,
            HTTP_MCP_NAME=name,
        )
        return response.json()

    def call(name, arguments):
        return rpc("tools/call", {"name": name, "arguments": arguments}, name)["result"]

    def read(uri):
        return rpc("resources/read", {"uri": uri}, uri)

    started = call("jobs.start", {"duration_seconds": 2})
    job_id = started["structuredContent"]["id"]
    # Bounded: a job of two seconds that has not finished in twenty is a failure.
    for _ in range(200):
        row = json.loads(read(f"jobs://{job_id}")["result"]["contents"][0]["text"])
        if row["status"] == "done":
            break
        time.sleep(0.1)
    replies = {
        "started": started,
        "refused": call("jobs.start", {"duration_seconds": 0}),
        "row": row,
        "done": call("jobs.list", {"status": "done"}),
        "queued": call("jobs.list", {"status": "queued"}),
        "missing": read("jobs://00000000-0000-0000-0000-000000000000"),
    }
    # Started later and shorter, so ordering by creation and ordering by
    # duration answer the two jobs in opposite orders.
    replies["later"] = call("jobs.start", {"duration_seconds": 1})
    replies["oldest_first"] = call("jobs.list", {"ordering": ["created"]})
    replies["newest_first"] = call("jobs.list", {"ordering": ["-created"]})
    print(json.dumps(replies))
    """
)


def test_job_status_starts_a_job_and_serves_its_status(tmp_path: Path) -> None:
    """``jobs.start`` answers at once, the resource follows the job, ``jobs.list`` filters."""
    replies = json.loads(_run_in_example("job_status", _JOB_STATUS, str(tmp_path / "jobs.sqlite3")))

    started = replies["started"]["structuredContent"]
    assert started["status"] == "queued"
    assert started["duration_seconds"] == 2
    assert started["finished_at"] is None

    refused = replies["refused"]
    assert refused["isError"] is True
    assert json.loads(refused["content"][0]["text"])["error"]["detail"] == {
        "duration_seconds": ["Ensure this value is greater than or equal to 1."]
    }

    row = replies["row"]
    assert row["id"] == started["id"]
    assert row["status"] == "done"
    assert row["finished_at"] is not None

    assert [item["id"] for item in replies["done"]["structuredContent"]["items"]] == [started["id"]]
    assert replies["queued"]["structuredContent"]["items"] == []

    assert replies["missing"]["error"]["code"] == -32602

    later = replies["later"]["structuredContent"]["id"]
    assert [item["id"] for item in replies["oldest_first"]["structuredContent"]["items"]] == [
        started["id"],
        later,
    ]
    assert [item["id"] for item in replies["newest_first"]["structuredContent"]["items"]] == [
        later,
        started["id"],
    ]
