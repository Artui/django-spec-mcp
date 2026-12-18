from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.http import Http404
from django.test import Client, override_settings
from django_service_specs import (
    NON_FIELD_ERRORS,
    ActionUnavailable,
    AdditionalInputRequired,
    DataclassValidator,
    DispatchError,
    InvalidArguments,
    NotPermitted,
    PermissionCheck,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
    ServiceValidationError,
    Unrestricted,
    unanswered_refusals,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers.answer_kernel_refusal import answer_kernel_refusal
from django_spec_mcp.handlers.kernel_refusals import KERNEL_REFUSALS
from django_spec_mcp.handlers.types.kernel_refusal_scene import KernelRefusalScene
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.protocol.types.tool_result import ToolResult
from django_spec_mcp.schema.types.agent_conventions import AgentConventions
from tests.kernel_client import KernelClient
from tests.testapp.kernel_shapes import InvoiceInput
from tests.testapp.mcp import build_kernel_server
from tests.testapp.urlconf_for import urlconf_for

pytestmark = pytest.mark.django_db(transaction=True)


_ACCOUNT: dict[str, Any] = {"account": {"type": "string"}}


class _Deny(PermissionCheck):
    def has_permission(self, *args: Any, **kwargs: Any) -> bool:
        return False


def _raising(exc: BaseException) -> Any:
    def service(**_: Any) -> None:
        raise exc

    return service


@dataclass
class _Line:
    number: str
    amount_cents: int


class _CappedLines(DataclassValidator):
    """A Validator that refuses the list it is handed as a whole, as a cap on its length would."""

    def validated_many(
        self, rows: Mapping[int, Mapping[str, Any]], *args: Any, **kwargs: Any
    ) -> Any:
        raise InvalidArguments({NON_FIELD_ERRORS: ["Too many lines."]})


@dataclass
class _Account:
    """What a service asking for an ``account`` declares, so the answer is an argument it takes."""

    account: str = ""


def _service(exc: BaseException) -> ServiceSpec:
    return ServiceSpec(
        service=_raising(exc),
        validator=DataclassValidator(_Account),
        permissions=[Unrestricted()],
    )


def _build() -> MCPServer:
    server = build_kernel_server()
    server.register_tool(ServiceSpec(service=lambda: None, permissions=[_Deny()]), name="denied")
    server.register_tool(
        ServiceSpec(
            service=lambda **_: None,
            validator=DataclassValidator(InvoiceInput),
            permissions=[Unrestricted()],
        ),
        name="validated",
    )
    server.register_tool(
        ServiceSpec(
            service=lambda *, data: data,
            many=True,
            validator=_CappedLines(_Line),
            permissions=[Unrestricted()],
        ),
        name="bulk",
    )
    server.register_tool(
        ServiceSpec(
            service=lambda *, data: data,
            many=True,
            validator=DataclassValidator(_Line),
            permissions=[Unrestricted()],
        ),
        name="many",
    )
    server.register_tool(_service(DispatchError("the call cannot run")), name="bare")
    server.register_tool(
        _service(AdditionalInputRequired("Which account?", schema=_ACCOUNT)),
        name="asks",
    )
    server.register_tool(_service(ServiceValidationError("Too late to amend")), name="late")
    server.register_tool(_service(ServiceError("The ledger is closed")), name="closed")
    server.register_tool(
        _service(ActionUnavailable("Already sent", code="already_sent")), name="sent"
    )
    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=_raising(Http404("no parent")),
            permissions=[Unrestricted()],
        ),
        name="gone",
    )
    return server


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def kernel(request: pytest.FixtureRequest, client: Client) -> Iterator[KernelClient]:
    with override_settings(ROOT_URLCONF=urlconf_for(_build(), is_async=request.param)):
        caller = KernelClient(client)
        caller.initialize()
        yield caller


def _error(body: dict[str, Any]) -> dict[str, Any]:
    result = body["result"]
    assert result["isError"] is True
    return json.loads(result["content"][0]["text"])["error"]


def test_the_map_answers_every_kernel_refusal() -> None:
    assert unanswered_refusals(tuple(KERNEL_REFUSALS.items())) == ()


def test_a_denied_principal_is_insufficient_permission(kernel: KernelClient) -> None:
    assert kernel.call("denied") == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32006, "message": "Insufficient permission"},
    }


def test_a_deactivated_principal_is_insufficient_permission(client: Client) -> None:
    get_user_model().objects.create_user(username="gone", is_active=False)
    with override_settings(ROOT_URLCONF=urlconf_for(_build())):
        caller = KernelClient(client, user="gone")
        caller.initialize()
        body = caller.call("invoices.get", {"pk": 1})
    assert body["error"] == {"code": -32006, "message": "Insufficient permission"}


def test_invalid_arguments_carry_their_per_field_detail(kernel: KernelClient) -> None:
    error = _error(kernel.call("validated", {"amount_cents": 3}))
    assert error["type"] == "validation_error"
    assert error["message"] == "Missing required argument(s): `number`."
    # The refusal's own map, not the non-field sentence a bare DispatchError gets.
    assert error["detail"] == {"number": ["This field is required."]}


def test_a_many_call_refused_by_row_and_as_a_whole_is_a_validation_result(
    kernel: KernelClient,
) -> None:
    # Row 1 fails the shape check and the Validator refuses the list it is handed,
    lines = [{"number": "A", "amount_cents": 1}, {"number": "B", "amount_cents": "x"}]

    body = kernel.call("bulk", {"items": lines})

    error = _error(body)
    assert error["type"] == "validation_error"
    assert error["detail"] == {
        "items": {
            "1": {"amount_cents": ["Expected an integer."]},
            "non_field_errors": ["Too many lines."],
        }
    }
    assert list(error["detail"]["items"]) == ["1", "non_field_errors"]


def test_a_many_calls_refused_rows_are_listed_in_index_order(kernel: KernelClient) -> None:
    # Rows 2 and 10 fail: the text a model reads lists them as the kernel does,
    lines = [{"number": str(n), "amount_cents": 1} for n in range(12)]
    lines[2]["amount_cents"] = "x"
    lines[10]["amount_cents"] = "x"

    error = _error(kernel.call("many", {"items": lines}))

    assert list(error["detail"]["items"]) == ["2", "10"]


def test_a_bare_dispatch_error_is_a_validation_result(kernel: KernelClient) -> None:
    assert _error(kernel.call("bare")) == {
        "type": "validation_error",
        "message": "Invalid arguments",
        "detail": {"non_field_errors": ["the call cannot run"]},
    }


def test_additional_input_required_asks_for_input(kernel: KernelClient) -> None:
    # A client that cannot be asked gets MRTR's degraded answer, which names the
    assert _error(kernel.call("asks")) == {
        "type": "input_required",
        "message": "Which account?",
        "requestedInput": _ACCOUNT,
    }


def test_a_list_not_found_is_worded_as_a_list(kernel: KernelClient) -> None:
    assert _error(kernel.call("gone")) == {"type": "not_found", "message": "gone: not found"}


def test_a_retrieve_not_found_is_worded_as_a_missing_instance(kernel: KernelClient) -> None:
    assert _error(kernel.call("invoices.get", {"pk": 999})) == {
        "type": "not_found",
        "message": "invoices.get: no matching instance found",
    }


def _refused(error: dict[str, Any]) -> dict[str, Any]:
    """The JSON-RPC body of a tool result refusing the call with ``error``."""
    text = json.dumps({"error": error}, indent=2)
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": text}],
            "isError": True,
            "resultType": "complete",
        },
    }


@pytest.mark.parametrize(
    ("exc", "name", "expected"),
    [
        (
            ServiceError("The ledger is closed"),
            "closed",
            _refused({"message": "The ledger is closed", "type": "service_error"}),
        ),
        (
            ActionUnavailable("Already sent", code="already_sent"),
            "sent",
            _refused({"code": "already_sent", "message": "Already sent", "type": "service_error"}),
        ),
        (
            ServiceValidationError("Too late to amend"),
            "late",
            _refused(
                {
                    "detail": "Too late to amend",
                    "message": "Too late to amend",
                    "type": "validation_error",
                }
            ),
        ),
        (
            AdditionalInputRequired("Which account?", schema=_ACCOUNT),
            "asks",
            _refused(
                {"message": "Which account?", "requestedInput": _ACCOUNT, "type": "input_required"}
            ),
        ),
    ],
)
def test_a_service_refusal_is_answered_with_its_wire_body(
    kernel: KernelClient, exc: ServiceError, name: str, expected: dict[str, Any]
) -> None:
    """``expected`` is what a tool whose service raises ``exc`` serves."""
    assert kernel.call(name) == expected


def _scene(*, denials_as_tool_errors: bool) -> KernelRefusalScene:
    return KernelRefusalScene(
        arguments={},
        config=build_mcp_config(),
        conventions=AgentConventions(),
        denials_as_tool_errors=denials_as_tool_errors,
    )


@pytest.mark.parametrize(
    ("message", "said"),
    [
        ("Closed for the day", "Closed for the day"),
        (None, NotPermitted.default_message),
        ("", "Insufficient permission"),
    ],
    ids=["own", "none", "empty"],
)
def test_a_denial_is_the_permission_denied_result_where_the_scene_asks(
    message: str | None, said: str
) -> None:
    answer = answer_kernel_refusal(NotPermitted(message), _scene(denials_as_tool_errors=True))

    assert isinstance(answer, ToolResult) and answer.is_error is True, answer
    text = answer.to_dict()["content"][0]["text"]
    assert json.loads(text) == {"error": {"type": "permission_denied", "message": said}}


def test_a_denial_is_insufficient_permission_where_the_scene_does_not_ask() -> None:
    answer = answer_kernel_refusal(NotPermitted("Closed"), _scene(denials_as_tool_errors=False))

    assert isinstance(answer, JsonRpcError), answer
    assert answer.to_dict() == {"code": -32006, "message": "Insufficient permission"}


@pytest.mark.parametrize("asks", [False, True], ids=["off", "on"])
def test_a_deactivated_principal_is_insufficient_permission_on_any_scene(asks: bool) -> None:
    answer = answer_kernel_refusal(PrincipalUnavailable(), _scene(denials_as_tool_errors=asks))

    assert isinstance(answer, JsonRpcError), answer
    assert answer.to_dict() == {"code": -32006, "message": "Insufficient permission"}
