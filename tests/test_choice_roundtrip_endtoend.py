from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest
from django.db import models
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.handle_tools_list import handle_tools_list
from tests.utils import make_server, plain_context

OPEN = [Unrestricted()]


class Status(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"


@dataclass
class _Row:
    title: str
    status: Status


@dataclass
class _SetStatus:
    status: Status


def _book() -> _Row:
    return _Row(title="Dune", status=Status.PUBLISHED)


def _set_status(*, data: _SetStatus) -> str:
    return str(data.status)


def _server() -> MCPServer:
    server = make_server(session_store=None)
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_book,
            presenter=DataclassPresenter(_Row),
            permissions=OPEN,
        ),
        name="get_book",
        description="Read a book.",
    )
    server.register_tool(
        ServiceSpec(
            service=_set_status, validator=DataclassValidator(_SetStatus), permissions=OPEN
        ),
        name="set_status",
        description="Set a book's status.",
    )
    return server


@pytest.mark.django_db
def test_a_choice_read_from_one_tool_is_accepted_as_another_tools_input() -> None:
    server = _server()
    ctx = plain_context(server)

    read: Any = handle_tools_call({"name": "get_book", "arguments": {}}, ctx)
    status = read["structuredContent"]["status"]
    sent: Any = handle_tools_call({"name": "set_status", "arguments": {"status": status}}, ctx)

    assert not sent.get("isError"), sent
    assert status == "published"
    assert json.loads(sent["content"][0]["text"]) == "published"


def test_the_output_schema_names_each_choice_value_by_its_display() -> None:
    tools: Any = handle_tools_list(None, plain_context(_server()))["tools"]
    get_book = next(tool for tool in tools if tool["name"] == "get_book")

    assert get_book["outputSchema"]["properties"]["status"]["oneOf"] == [
        {"const": "draft", "title": "Draft"},
        {"const": "published", "title": "Published"},
    ]
