from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    ActingFor,
    AdditionalInputRequired,
    DataclassValidator,
    Impersonating,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import MCPServer, SubscriptionFilter, TaskPolicy
from django_spec_mcp.auth.principal_for_token import principal_for_token
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.elicitation.fingerprint_request import fingerprint_request
from django_spec_mcp.elicitation.verify_request_state import verify_request_state
from django_spec_mcp.handlers.handle_tasks_cancel import handle_tasks_cancel
from django_spec_mcp.handlers.handle_tasks_get import handle_tasks_get
from django_spec_mcp.handlers.handle_tasks_update import handle_tasks_update
from django_spec_mcp.handlers.handle_tools_call import handle_tools_call
from django_spec_mcp.handlers.types.mcp_call_context import MCPCallContext
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError
from django_spec_mcp.subscriptions.grant_subscription import grant_subscription
from django_spec_mcp.subscriptions.in_memory_subscription_broker import (
    InMemorySubscriptionBroker,
)
from django_spec_mcp.subscriptions.utils import topic_for_task
from django_spec_mcp.tasks.django_cache_task_store import DjangoCacheTaskStore
from django_spec_mcp.tasks.in_memory_task_store import InMemoryTaskStore
from django_spec_mcp.tasks.utils import input_request_key
from django_spec_mcp.types.tasks_extension_id import TASKS_EXTENSION_ID
from tests.tasks.conftest import RecordingExecutor
from tests.testapp.impersonation_policy import POLICY
from tests.utils import call_context, make_server

pytestmark = pytest.mark.django_db


def _name(person: Any) -> str:
    if isinstance(person, ActingFor):
        return "+".join(link.username for link in person.chain)
    return getattr(person, "username", "") or type(person).__name__


def _who(*, user: Any, impersonator: Any) -> dict[str, str]:
    return {"who": f"{_name(user)}/{_name(impersonator)}"}


@dataclass
class _Confirm:
    confirmed: bool = False


def _confirm(*, user: Any, confirmed: bool = False) -> dict[str, str]:
    if not confirmed:
        raise AdditionalInputRequired("Sure?", schema={"confirmed": {"type": "boolean"}})
    return {"who": _name(user)}


@pytest.fixture
def staff() -> User:
    return User.objects.create(username="staff", is_staff=True)


@pytest.fixture
def customer() -> User:
    return User.objects.create(username="customer")


@pytest.fixture(autouse=True)
def _policy(settings: Any) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = POLICY


@pytest.fixture(params=[InMemoryTaskStore, DjangoCacheTaskStore])
def tasks(request: pytest.FixtureRequest) -> MCPServer:
    store = request.param()
    server = make_server(
        task_store=store,
        task_executor=RecordingExecutor(store),
        subscription_broker=InMemorySubscriptionBroker(),
    )
    for name, spec in (("who", _spec(_who)), ("confirm", _spec(_confirm, _Confirm))):
        server.register_tool(
            spec,
            name=name,
            task_policy=TaskPolicy.OPTIONAL,
        )
    return server


def _as(server: MCPServer, user: Any) -> MCPCallContext:
    return call_context(
        server,
        token=TokenInfo(user=user),
        task_executor=server.task_executor,
        client_capabilities={"extensions": {TASKS_EXTENSION_ID: {}}, "elicitation": {}},
    )


def _spec(service: Any, takes: Any = None) -> ServiceSpec:
    validator = None if takes is None else DataclassValidator(takes)
    return ServiceSpec(
        service=service, validator=validator, permissions=[Unrestricted()], atomic=False
    )


def _create(server: MCPServer, user: Any, tool: str = "who") -> str:
    created: Any = handle_tools_call({"name": tool, "arguments": {}}, _as(server, user))
    assert created["resultType"] == "task", created
    return created["taskId"]


def _get(server: MCPServer, user: Any, task_id: str) -> dict[str, Any]:
    answer: Any = handle_tasks_get({"taskId": task_id}, _as(server, user))
    assert isinstance(answer, dict), answer
    return answer


def _ran(server: MCPServer, user: Any) -> Any:
    task_id = _create(server, user)
    server.run_task(task_id)
    return _get(server, user, task_id)


def test_neither_person_alone_reads_changes_or_watches_the_pairs_task(
    tasks: MCPServer, staff: User, customer: User
) -> None:
    pair = Impersonating(staff, customer)
    task_id = _create(tasks, pair)
    watch = SubscriptionFilter(task_ids=(task_id,))
    for other in (
        staff,
        customer,
        AnonymousUser(),
        Impersonating(customer, staff),
        ActingFor((staff, customer)),
    ):
        context = _as(tasks, other)
        for handler in (handle_tasks_get, handle_tasks_cancel, handle_tasks_update):
            answer = handler({"taskId": task_id, "inputResponses": {}}, context)
            assert isinstance(answer, JsonRpcError), (other, handler)
            assert answer.message == f"Unknown task: {task_id!r}"
        assert grant_subscription(watch, context) == (SubscriptionFilter(), frozenset())
    assert _get(tasks, pair, task_id)["status"] == "working"
    granted = grant_subscription(watch, _as(tasks, Impersonating(staff, customer)))
    assert granted == (watch, frozenset([topic_for_task(task_id)]))


def test_a_task_runs_as_whom_its_token_named(tasks: MCPServer, staff: User, customer: User) -> None:
    answers = {
        "customer/staff": Impersonating(staff, customer),
        "staff+customer/NoneType": ActingFor((staff, customer)),
        "customer/NoneType": customer,
        "AnonymousUser/NoneType": AnonymousUser(),
    }
    for answer, user in answers.items():
        ran = _ran(tasks, user)
        assert ran["status"] == "completed", ran
        assert ran["result"]["structuredContent"] == {"who": answer}


def test_what_a_task_carries_of_its_people_survives_a_json_store(
    tasks: MCPServer, staff: User, customer: User
) -> None:
    carried = [
        tasks.task_store.get(_create(tasks, user)).user_pk  # ty: ignore
        for user in (Impersonating(staff, customer), ActingFor((staff, customer)), customer)
    ]
    assert carried == [
        {"actor": ["user", staff.pk], "subject": ["user", customer.pk]},
        {"acting_for": [["user", staff.pk], ["user", customer.pk]]},
        customer.pk,
    ]
    assert json.loads(json.dumps(carried)) == carried


@pytest.mark.parametrize("withdrawn", ["policy", "actor", "subject", "actor-deleted"])
def test_a_right_withdrawn_stops_a_queued_task(
    tasks: MCPServer, staff: User, customer: User, withdrawn: str, settings: Any
) -> None:
    pair = Impersonating(staff, customer)
    task_id = _create(tasks, pair)
    if withdrawn == "policy":
        settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
    elif withdrawn == "actor-deleted":
        User.objects.filter(pk=staff.pk).delete()
    else:
        User.objects.filter(pk=getattr(pair, withdrawn).pk).update(is_active=False)
    tasks.run_task(task_id)
    ended = tasks.task_store.get(task_id).task  # ty: ignore
    assert ended.status == "failed"
    assert ended.result is None
    assert ended.error == {"code": -32006, "message": "Insufficient permission"}
    assert ended.status_message == "Insufficient permission"


def test_a_refused_task_runs_no_hook_as_the_subject(
    staff: User, customer: User, settings: Any
) -> None:
    told: list[Any] = []

    def base(request: Any, token: Any) -> dict[str, Any]:
        told.append(request.user)
        return {}

    store = InMemoryTaskStore()
    server = make_server(
        task_store=store, task_executor=RecordingExecutor(store), call_context_base=base
    )
    server.register_tool(_spec(_who), name="who", task_policy=TaskPolicy.OPTIONAL)
    task_id = _create(server, Impersonating(staff, customer))
    told.clear()
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
    server.run_task(task_id)
    assert store.get(task_id).status == "failed"  # ty: ignore
    assert told == []


def test_a_policy_that_fails_fails_the_task_rather_than_leave_it_working(
    tasks: MCPServer, staff: User, customer: User, settings: Any, caplog: Any
) -> None:
    task_id = _create(tasks, Impersonating(staff, customer))
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.no.such.policy"
    with pytest.raises(ImproperlyConfigured, match="tests.no.such.policy"):
        tasks.run_task(task_id)
    ended = tasks.task_store.get(task_id).task  # ty: ignore
    assert ended.status == "failed"
    assert ended.status_message == "The server could not set up this task, so it was not run."
    (logged,) = [r for r in caplog.records if r.name == "django_spec_mcp.tasks.run_task"]
    assert logged.getMessage() == f"Could not build the context of task {task_id}"
    assert logged.exc_info is not None


@pytest.mark.parametrize("link", [0, 1])
def test_a_chain_with_a_link_gone_never_runs_as_anyone_else(
    tasks: MCPServer, staff: User, customer: User, link: int
) -> None:
    task_id = _create(tasks, ActingFor((staff, customer)))
    User.objects.filter(pk=(staff, customer)[link].pk).delete()
    tasks.run_task(task_id)
    ended = tasks.task_store.get(task_id).task  # ty: ignore
    assert (ended.status, ended.result) == ("failed", None)


def test_a_refused_run_is_told_to_a_watcher(
    tasks: MCPServer,
    staff: User,
    customer: User,
    settings: Any,
    monkeypatch: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    published: list[Any] = []

    async def publish(topic: str, payload: Any) -> int:
        published.append(topic)
        return 1

    monkeypatch.setattr(tasks.subscription_broker, "publish", publish)
    task_id = _create(tasks, Impersonating(staff, customer))
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = None
    with django_capture_on_commit_callbacks(execute=True):
        tasks.run_task(task_id)
    assert published == [topic_for_task(task_id)]


def test_a_question_asked_of_the_pair_is_answered_by_the_pair(
    tasks: MCPServer, staff: User, customer: User
) -> None:
    pair = Impersonating(staff, customer)
    task_id = _create(tasks, pair, tool="confirm")
    tasks.run_task(task_id)
    assert _get(tasks, pair, task_id)["status"] == "input_required"
    answers = {input_request_key(1): {"action": "accept", "content": {"confirmed": True}}}
    params = {"taskId": task_id, "inputResponses": answers}
    assert isinstance(handle_tasks_update(params, _as(tasks, customer)), JsonRpcError)
    assert handle_tasks_update(params, _as(tasks, pair)) == {}
    tasks.run_task(task_id)
    assert _get(tasks, pair, task_id)["result"]["structuredContent"] == {"who": "customer"}


class _Client:
    """An API client, which is no row of the user model."""

    pk = 5
    is_authenticated = True
    username = "client"


@pytest.mark.parametrize("other", [_Client(), AnonymousUser()], ids=["a-client", "anonymous"])
def test_a_person_no_worker_could_look_up_again_is_refused_before_the_task_exists(
    tasks: MCPServer, staff: User, other: Any
) -> None:
    """Queued without a kind the worker knows, it would run as a user who shares the key."""
    with pytest.raises(ImproperlyConfigured, match=type(other).__name__):
        _create(tasks, ActingFor((other, staff)))
    assert tasks.task_executor.enqueued == []  # ty: ignore


def test_an_inline_questions_state_is_the_pairs(
    tasks: MCPServer, staff: User, customer: User
) -> None:
    """The signed state names its caller, so a round it opened is resumed by no one else."""
    server = make_server()
    server.register_tool(_spec(_confirm, _Confirm), name="confirm")
    call: dict[str, Any] = {"name": "confirm", "arguments": {}}

    def ask(user: Any, **answered: Any) -> Any:
        context = _as(server, user)
        return handle_tools_call({**call, **answered}, context)

    state = ask(Impersonating(staff, customer))["requestState"]

    def reads(user: Any) -> bool:
        return (
            verify_request_state(
                state,
                principal=principal_for_token(_as(server, user).token),
                fingerprint=fingerprint_request("tools/call", call),
                max_age=60,
            )
            is not None
        )

    assert reads(Impersonating(staff, customer))
    assert not any(map(reads, (staff, customer, ActingFor((staff, customer)))))
