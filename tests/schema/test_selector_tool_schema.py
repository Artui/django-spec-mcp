from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest
from django_service_specs import (
    DataclassPresenter,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.schema.append_agent_conventions import (
    PAGED_QUERY_PARAM_SCOPE,
    PAGED_QUERY_PARAM_SCOPE_WITH_TOTAL,
)
from django_spec_mcp.schema.types.agent_conventions import AgentConventions

OPEN = [Unrestricted()]


@dataclass
class _Widget:
    pk: int


_QUERY = Parameter("query", "string", help="django-restql fieldset, e.g. {id, name}")


def _schema(spec: Any, conventions: AgentConventions | None = None, **knobs: Any) -> dict[str, Any]:
    server = MCPServer(
        name="t",
        auth_backend=AllowAnyBackend(),
        session_store=None,
        **({"conventions": conventions} if conventions is not None else {}),
    )
    server.register_tool(spec, name="t", description="A tool.", **knobs)
    listed: Any = server.list_tools(user=None)
    (tool,) = listed["tools"]
    return tool["inputSchema"]


def _selector(kind: SelectorKind, **declared: Any) -> SelectorSpec:
    return SelectorSpec(
        kind=kind,
        selector=lambda **_: [],
        presenter=DataclassPresenter(_Widget),
        permissions=OPEN,
        **declared,
    )


def test_a_retrieves_reads_are_its_arguments() -> None:
    # Nothing is read off the selector's signature, so a
    spec = _selector(
        SelectorKind.RETRIEVE, reads=Parameters([Parameter("pk", "integer", required=True)])
    )

    assert _schema(spec) == {
        "type": "object",
        "properties": {"pk": {"type": "integer"}},
        "required": ["pk"],
        "additionalProperties": False,
    }


# ---------- what a shape applies to on a page ----------


def test_a_paged_tool_says_its_shape_applies_to_each_item() -> None:
    """The ``outputSchema`` shows the envelope, so the shape has to say it is not it."""
    schema = _schema(_selector(SelectorKind.LIST, shapes=Parameters([_QUERY])), paginate=True)

    assert schema["properties"]["query"] == {
        "type": "string",
        "description": f"django-restql fieldset, e.g. {{id, name}}. {PAGED_QUERY_PARAM_SCOPE}",
    }


def test_the_sentence_stands_alone_when_nothing_was_declared() -> None:
    bare = Parameter("fields", "string")

    schema = _schema(_selector(SelectorKind.LIST, shapes=Parameters([bare])), paginate=True)

    assert schema["properties"]["fields"]["description"] == PAGED_QUERY_PARAM_SCOPE


@pytest.mark.parametrize(
    ("conventions", "expected"),
    [
        (None, PAGED_QUERY_PARAM_SCOPE_WITH_TOTAL),
        (AgentConventions(query_param_on_pages="Per row."), "Per row."),
    ],
    ids=["default", "custom"],
)
def test_a_tool_sending_total_names_it_in_the_default_sentence(
    conventions: AgentConventions | None, expected: str
) -> None:
    spec = _selector(SelectorKind.LIST, shapes=Parameters([Parameter("fields", "string")]))

    schema = _schema(spec, conventions, paginate=True, include_total=True)

    assert schema["properties"]["fields"]["description"] == expected


def test_a_paged_tools_reads_are_advertised_as_declared() -> None:
    # A read selects rows, so it applies to the call rather than to each item.
    spec = _selector(SelectorKind.LIST, reads=Parameters([_QUERY]))

    schema = _schema(spec, paginate=True)

    assert schema["properties"]["query"]["description"] == "django-restql fieldset, e.g. {id, name}"


@pytest.mark.parametrize("kind", [SelectorKind.LIST, SelectorKind.RETRIEVE])
def test_an_unpaged_selector_advertises_the_shape_as_declared(kind: SelectorKind) -> None:
    # An unpaginated LIST and a RETRIEVE both answer rows with no envelope.
    schema = _schema(_selector(kind, shapes=Parameters([_QUERY])))

    assert schema["properties"]["query"]["description"] == "django-restql fieldset, e.g. {id, name}"


@dataclass
class _Touched:
    pk: int


def test_a_service_tool_advertises_the_shape_as_declared() -> None:
    spec = ServiceSpec(
        service=lambda: _Touched(pk=1),
        shapes=Parameters([_QUERY]),
        presenter=DataclassPresenter(_Touched),
        atomic=False,
        permissions=OPEN,
    )

    schema = _schema(spec)

    assert schema["properties"]["query"]["description"] == "django-restql fieldset, e.g. {id, name}"
    assert PAGED_QUERY_PARAM_SCOPE not in json.dumps(schema)
