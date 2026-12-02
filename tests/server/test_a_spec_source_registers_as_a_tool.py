from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from django_service_specs import (
    DataclassValidator,
    RegisteredSpec,
    ServiceSpec,
    SpecRegistry,
    Unrestricted,
    kernel_spec,
)

from django_spec_mcp import MCPServer
from tests.utils import make_server


@dataclass
class _Greeting:
    name: str = "world"


def _greet(*, name: str = "world") -> dict[str, str]:
    return {"greeting": f"hello {name}"}


class _Source:
    """A ``SpecSource``: compiles to a kernel spec, but is not one."""

    def as_kernel_spec(self) -> ServiceSpec:
        return ServiceSpec(
            service=_greet,
            validator=DataclassValidator(_Greeting),
            permissions=[Unrestricted()],
            atomic=False,
        )


def _answer(server: MCPServer, name: str) -> dict[str, Any]:
    return server.call_tool(name, {"name": "ada"}, user=None).to_dict()


def test_a_source_registers_and_answers_as_its_compiled_spec() -> None:
    source = _Source()
    server = make_server()
    binding = server.register_tool(source, name="greet", description="Greet.")
    assert binding.spec is kernel_spec(source)
    direct = make_server()
    direct.register_tool(kernel_spec(source), name="greet", description="Greet.")
    assert _answer(server, "greet") == _answer(direct, "greet")
    assert _answer(server, "greet")["structuredContent"] == {"greeting": "hello ada"}


def test_a_registry_entry_holding_a_source_registers() -> None:
    source = _Source()
    server = make_server()
    (binding,) = server.register_tools(
        SpecRegistry([RegisteredSpec(name="greet", spec=source)]),
        overrides={"greet": {"description": "Greet."}},
    )
    assert binding.spec is kernel_spec(source)
    assert _answer(server, "greet")["structuredContent"] == {"greeting": "hello ada"}


def test_one_source_under_two_names_holds_one_spec_as_one_spec_twice_does() -> None:
    source = _Source()
    twice = make_server()
    twice.register_tool(kernel_spec(source), name="a", description="A.")
    twice.register_tool(kernel_spec(source), name="b", description="B.")
    server = make_server()
    first = server.register_tool(source, name="a", description="A.")
    second = server.register_tool(source, name="b", description="B.")
    assert first.spec is second.spec is kernel_spec(source)
    with pytest.raises(ValueError, match="no one tool name") as spec_twice:
        twice.tools.binding_of(source)
    with pytest.raises(ValueError, match="no one tool name") as source_twice:
        server.tools.binding_of(source)
    assert str(source_twice.value) == str(spec_twice.value)


def test_an_object_with_no_as_kernel_spec_is_still_a_type_error() -> None:
    with pytest.raises(TypeError, match="as_kernel_spec"):
        make_server().register_tool(object(), name="t")  # ty: ignore[invalid-argument-type]
