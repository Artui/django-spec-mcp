from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    DataclassPresenter,
    FilePresenter,
    Parameter,
    Parameters,
    RegisteredSpec,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    SpecRegistry,
    UnknownArguments,
    Unrestricted,
)

from django_spec_mcp import MCPServer
from django_spec_mcp.auth.types.token_info import TokenInfo
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from django_spec_mcp.handlers.handle_resources_list import handle_resources_list
from django_spec_mcp.handlers.handle_resources_templates_list import (
    handle_resources_templates_list,
)
from django_spec_mcp.handlers.utils import scope_verdict
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.types.resource_encoding import ResourceEncoding
from django_spec_mcp.types.task_policy import TaskPolicy
from django_spec_mcp.types.tool_content_kind import ToolContentKind
from tests.testapp.affordances import CANCEL_ORDER
from tests.testapp.auth_backend import HeaderAuthBackend
from tests.testapp.services import invoice_by_pk, list_invoices, record_invoice
from tests.utils import make_server

OPEN = [Unrestricted()]


@dataclass
class _Row:
    pk: int


def _server(**config: Any) -> MCPServer:
    return make_server(
        auth_backend=HeaderAuthBackend(), config=replace(build_mcp_config(), **config)
    )


def _service(**kwargs: Any) -> ServiceSpec:
    return ServiceSpec(service=record_invoice, permissions=OPEN, **kwargs)


def _selector(kind: SelectorKind = SelectorKind.LIST) -> SelectorSpec:
    if kind is SelectorKind.LIST:
        return SelectorSpec(kind=kind, selector=list_invoices, permissions=OPEN)
    return SelectorSpec(
        kind=kind,
        selector=invoice_by_pk,
        reads=Parameters([Parameter("pk", "integer", required=True)]),
        permissions=OPEN,
    )


@pytest.mark.parametrize(
    "spec",
    [
        record_invoice,
        object(),
        RegisteredSpec(name="t", spec=ServiceSpec(service=record_invoice, permissions=OPEN)),
    ],
    ids=["callable", "object", "registry-entry"],
)
@pytest.mark.parametrize("docstrings", [False, True], ids=["docstrings-off", "docstrings-on"])
def test_register_tool_refuses_anything_but_a_kernel_spec(spec: Any, docstrings: bool) -> None:
    server = _server(docstring_descriptions=docstrings)
    with pytest.raises(TypeError, match=r"or an object with as_kernel_spec\(\)"):
        server.register_tool(spec, name="t")


@pytest.mark.parametrize("knob", [{"paginate": True}, {"max_page_size": 5}])
def test_a_service_tool_refuses_each_selector_knob(knob: dict[str, Any]) -> None:
    with pytest.raises(ImproperlyConfigured, match="a service tool's result is never paginated"):
        _server().register_tool(_service(), name="t", **knob)


def test_a_selector_tool_refuses_invalidates() -> None:
    with pytest.raises(ImproperlyConfigured, match="invalidates belongs to a service tool"):
        _server().register_tool(_selector(), name="t", invalidates=("invoices://",))


@pytest.mark.parametrize("spec", [_service(), _selector()], ids=["service", "selector"])
def test_revealing_cut_fields_is_refused_where_no_address_is_announced(spec: Any) -> None:
    server = _server()
    with pytest.raises(ImproperlyConfigured, match="'t'.*belongs to a service tool registered"):
        server.register_tool(spec, name="t", invalidates_may_reveal_cut_fields=True)
    assert server.register_tool(spec, name="t", invalidates_may_reveal_cut_fields=False)


@pytest.mark.parametrize("value", ["false", 1, None], ids=["string", "int", "none"])
def test_revealing_cut_fields_takes_a_real_bool(value: Any) -> None:
    knobs = {"invalidates": ("invoices://{number}",), "invalidates_may_reveal_cut_fields": value}
    with pytest.raises(ImproperlyConfigured, match="'t'.*invalidates_may_reveal_cut_fields.*bool"):
        _server().register_tool(_service(), name="t", **knobs)
    registry = SpecRegistry([RegisteredSpec(name="t", spec=_service())])
    with pytest.raises(ImproperlyConfigured, match="'t'.*invalidates_may_reveal_cut_fields.*bool"):
        _server().register_tools(registry, overrides={"t": knobs})


@pytest.mark.parametrize("value", [True, False])
def test_revealing_cut_fields_accepts_each_bool(value: bool) -> None:
    knobs = {"invalidates": ("invoices://{number}",), "invalidates_may_reveal_cut_fields": value}
    binding = _server().register_tool(_service(), name="t", **knobs)
    assert binding.invalidates_may_reveal_cut_fields is value


@pytest.mark.parametrize("knob", [{"paginate": True}, {"max_page_size": 5}])
def test_a_retrieve_tool_refuses_each_page_knob(knob: dict[str, Any]) -> None:
    with pytest.raises(ImproperlyConfigured, match="a RETRIEVE answers one row"):
        _server().register_tool(_selector(SelectorKind.RETRIEVE), name="t", **knob)


_OFF_A_PAGE = "include_total belongs to a LIST selector tool registered with paginate=True"


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize(
    "spec",
    [_service(), _selector(SelectorKind.RETRIEVE), _selector()],
    ids=["service", "retrieve", "unpaged-list"],
)
def test_include_total_is_refused_off_a_paged_list(spec: Any, value: bool) -> None:
    with pytest.raises(ImproperlyConfigured, match=_OFF_A_PAGE):
        _server().register_tool(spec, name="t", include_total=value)


def test_register_tools_refuses_include_total_off_a_paged_list() -> None:
    registry = SpecRegistry()
    registry.register("t", _selector())
    with pytest.raises(ImproperlyConfigured, match=_OFF_A_PAGE):
        _server().register_tools(registry, overrides={"t": {"include_total": True}})


def test_a_paged_list_tool_takes_include_total() -> None:
    binding = _server().register_tool(_selector(), name="t", paginate=True, include_total=True)

    assert binding.include_total is True


def test_a_list_tool_takes_the_page_knobs() -> None:
    binding = _server().register_tool(_selector(), name="t", paginate=True, max_page_size=5)
    assert (binding.paginate, binding.max_page_size, binding.kind) == (True, 5, SelectorKind.LIST)
    assert binding.is_selector is True


@pytest.mark.parametrize("policy", [TaskPolicy.OPTIONAL, TaskPolicy.REQUIRED])
@pytest.mark.parametrize("kind", ["service", "selector"])
def test_a_task_policy_is_kept_on_the_binding(policy: TaskPolicy, kind: str) -> None:
    # The binding is what ``maybe_create_task`` reads, so the policy has to reach it
    spec = _service() if kind == "service" else _selector(SelectorKind.RETRIEVE)
    binding = _server().register_tool(spec, name="t", task_policy=policy)
    assert binding.task_policy is policy


def test_register_tools_takes_a_task_policy_among_its_overrides() -> None:
    registry = SpecRegistry([RegisteredSpec(name="slow", spec=_service())])

    (binding,) = _server().register_tools(
        registry, overrides={"slow": {"task_policy": TaskPolicy.REQUIRED}}
    )
    assert binding.task_policy is TaskPolicy.REQUIRED


def test_an_empty_scope_tuple_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="scopes=\\(\\) permits every caller"):
        _server().register_tool(_service(), name="t", scopes=())


def test_scopes_become_the_scope_gate_and_none_is_no_gate() -> None:
    gated = _server().register_tool(_service(), name="t", scopes=("invoices:write", "ledger"))
    assert gated.scopes == ("invoices:write", "ledger")
    one_short = TokenInfo(user=None, scopes=("ledger",))
    assert scope_verdict(gated.scopes, one_short) == (False, ["invoices:write", "ledger"])
    both = TokenInfo(user=None, scopes=("ledger", "invoices:write"))
    assert scope_verdict(gated.scopes, both) == (True, [])
    assert _server().register_tool(_service(), name="t").scopes is None
    assert scope_verdict(None, TokenInfo(user=None)) == (True, [])


def test_passthrough_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="PASSTHROUGH is not honoured"):
        _server().register_tool(
            _service(), name="t", unknown_arguments=UnknownArguments.PASSTHROUGH
        )


def test_an_unguarded_spec_is_refused_and_a_scope_gate_does_not_guard_it() -> None:
    server = _server(require_tool_permissions=True)
    with pytest.raises(ImproperlyConfigured):
        server.register_tool(
            ServiceSpec(service=record_invoice), name="t", scopes=("invoices:write",)
        )


def test_the_hints_are_derived_and_an_explicit_one_wins() -> None:
    server = _server()
    assert server.register_tool(_service(idempotent=True), name="a").annotations == {
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
    }
    assert server.register_tool(
        _service(), name="b", annotations={"destructiveHint": False}
    ).annotations == {"readOnlyHint": False, "destructiveHint": False}
    retrieve = server.register_tool(_selector(SelectorKind.RETRIEVE), name="c")
    assert retrieve.annotations == {"readOnlyHint": True}
    assert retrieve.is_selector is True
    assert retrieve.kind is SelectorKind.RETRIEVE


def test_the_binding_refuses_an_output_schema_without_structured_content() -> None:
    with pytest.raises(ImproperlyConfigured, match="include_output_schema=True is incompatible"):
        _server().register_tool(
            _service(), name="t", include_output_schema=True, include_structured_content=False
        )


@pytest.mark.parametrize(
    ("output_schema", "structured"), [(True, True), (True, None), (False, False)]
)
def test_the_binding_takes_either_half_of_the_refused_pair_alone(
    output_schema: bool | None, structured: bool | None
) -> None:
    binding = _server().register_tool(
        _service(),
        name="t",
        include_output_schema=output_schema,
        include_structured_content=structured,
    )
    assert binding.include_output_schema is output_schema
    assert binding.include_structured_content is structured


def test_register_tools_registers_every_entry_with_its_overrides() -> None:
    registry = SpecRegistry(
        [
            RegisteredSpec(name="invoices.create", spec=_service()),
            RegisteredSpec(name="invoices.list", spec=_selector()),
        ]
    )
    server = _server()
    bindings = server.register_tools(
        registry, overrides={"invoices.list": {"paginate": True, "title": "Invoices"}}
    )
    assert [(b.name, b.paginate, b.title) for b in bindings] == [
        ("invoices.create", False, None),
        ("invoices.list", True, "Invoices"),
    ]
    assert all(isinstance(b, KernelToolBinding) for b in bindings)


def test_a_registry_entry_and_a_direct_registration_are_the_same_tool() -> None:
    """Bulk registration is less boilerplate, never a different binding."""
    knobs: dict[str, Any] = {"paginate": True, "title": "Invoices", "description": "All."}
    registry = SpecRegistry([RegisteredSpec(name="invoices.list", spec=_selector())])
    (bulk,) = _server().register_tools(registry, overrides={"invoices.list": knobs})
    direct = _server().register_tool(
        registry.get("invoices.list").spec, name="invoices.list", **knobs
    )
    assert bulk == direct


def test_an_empty_registry_registers_nothing() -> None:
    server = _server()
    assert server.register_tools(SpecRegistry([])) == ()
    assert len(server.tools) == 0


def test_register_tools_refuses_a_name_the_server_already_holds() -> None:
    server = _server()
    server.register_tool(_service(), name="invoices.create", description="d")
    registry = SpecRegistry([RegisteredSpec(name="invoices.create", spec=_service())])
    with pytest.raises(ValueError, match=r"Duplicate MCP tool name\(s\): \['invoices.create'\]"):
        server.register_tools(registry)


def test_register_tools_refuses_an_override_for_a_name_it_does_not_hold() -> None:
    registry = SpecRegistry([RegisteredSpec(name="invoices.create", spec=_service())])
    with pytest.raises(ValueError, match="overrides name specs not in this SpecRegistry"):
        _server().register_tools(registry, overrides={"invoices.creat": {}})


def test_the_content_knobs_reach_the_binding() -> None:
    # Knobs agreeing with the spec's file still register: the migration path for a bytes tool.
    binding = _server().register_tool(
        ServiceSpec(
            service=lambda: b"",
            permissions=OPEN,
            presenter=FilePresenter("image/png", filename="p.png"),
        ),
        name="t",
        content_kind=ToolContentKind.IMAGE,
        content_mime_type="image/png",
    )
    assert (binding.content_kind, binding.content_mime_type) == (
        ToolContentKind.IMAGE,
        "image/png",
    )


def test_register_resource_refuses_anything_but_a_kernel_selector() -> None:
    with pytest.raises(
        TypeError, match="register_resource takes a django_service_specs SelectorSpec"
    ):
        _server().register_resource(_service(), name="r", uri_template="r://{pk}")


def test_register_resource_refuses_a_list() -> None:
    with pytest.raises(ImproperlyConfigured, match="its SelectorSpec is a RETRIEVE, not a LIST"):
        _server().register_resource(_selector(), name="r", uri_template="r://")


def test_register_resource_refuses_an_empty_scope_tuple() -> None:
    with pytest.raises(ImproperlyConfigured, match="scopes=\\(\\) permits every caller"):
        _server().register_resource(
            _selector(SelectorKind.RETRIEVE), name="r", uri_template="r://{pk}", scopes=()
        )


def test_the_kernel_form_takes_a_mime_type_and_an_encoding() -> None:
    binding = _server().register_resource(
        _selector(SelectorKind.RETRIEVE),
        name="r",
        uri_template="r://{pk}",
        mime_type="text/markdown",
        encoding=ResourceEncoding.TEXT,
    )
    assert (binding.mime_type, binding.encoding) == ("text/markdown", ResourceEncoding.TEXT)


_PNG_FILE = FilePresenter("image/png", filename="logo.png")


def _retrieve(**fields: Any) -> SelectorSpec:
    return replace(_selector(SelectorKind.RETRIEVE), **fields)


_NOT_JSON = pytest.mark.parametrize(
    "encoding", [ResourceEncoding.TEXT, ResourceEncoding.BLOB], ids=["text", "blob"]
)


def test_a_text_encoding_beside_affordances_is_refused() -> None:
    # The kernel projects each affordance into the presented object, so a
    with pytest.raises(ImproperlyConfigured, match="encoding=TEXT cannot sit beside affordances"):
        _server().register_resource(
            _retrieve(presenter=DataclassPresenter(_Row), affordances={"cancel": CANCEL_ORDER}),
            name="r",
            uri_template="r://{pk}",
            encoding=ResourceEncoding.TEXT,
        )


def test_a_file_beside_affordances_is_refused_naming_the_resource() -> None:
    # The kernel's file_output refuses it; the refusal is prefixed with the resource.
    with pytest.raises(ImproperlyConfigured, match="Resource 'r': .*affordances"):
        _server().register_resource(
            _retrieve(presenter=_PNG_FILE, affordances={"cancel": CANCEL_ORDER}),
            name="r",
            uri_template="r://{pk}",
        )


@pytest.mark.parametrize(
    ("encoding", "advice"),
    [
        (ResourceEncoding.TEXT, "resource-not-found, or serve it as JSON\\.$"),
        (ResourceEncoding.BLOB, "resource-not-found\\.$"),
    ],
    ids=["text", "blob"],
)
def test_a_non_json_encoding_beside_allow_none_is_refused(
    encoding: ResourceEncoding, advice: str
) -> None:
    # A file cannot be served as JSON, so its refusal does not advise it.
    with pytest.raises(
        ImproperlyConfigured,
        match=f"encoding={encoding.name} cannot sit beside allow_none.*{advice}",
    ):
        _server().register_resource(
            _retrieve(
                allow_none=True,
                presenter=_PNG_FILE if encoding is ResourceEncoding.BLOB else None,
            ),
            name="r",
            uri_template="r://{pk}",
            encoding=encoding,
        )


def test_the_spec_is_checked_for_a_resource_before_its_encoding() -> None:
    # A spec that is no resource at all is told so, not that its affordances
    affordances = {"cancel": CANCEL_ORDER}
    with pytest.raises(TypeError, match="register_resource takes a django_service_specs"):
        _server().register_resource(
            _service(affordances=list(CANCEL_ORDER.affordances or ())),
            name="r",
            uri_template="r://{pk}",
            encoding=ResourceEncoding.TEXT,
        )
    with pytest.raises(ImproperlyConfigured, match="its SelectorSpec is a RETRIEVE, not a LIST"):
        _server().register_resource(
            replace(_selector(), presenter=DataclassPresenter(_Row), affordances=affordances),
            name="r",
            uri_template="r://",
            encoding=ResourceEncoding.TEXT,
        )


def test_a_json_resource_keeps_affordances_and_allow_none() -> None:
    # The control for both refusals: under JSON, a presented object with its
    binding = _server().register_resource(
        _retrieve(
            presenter=DataclassPresenter(_Row),
            affordances={"cancel": CANCEL_ORDER},
            allow_none=True,
        ),
        name="r",
        uri_template="r://{pk}",
    )
    assert binding.encoding is ResourceEncoding.JSON


def test_a_kernel_resource_defaults_to_json() -> None:
    binding = _server().register_resource(
        _selector(SelectorKind.RETRIEVE), name="r", uri_template="r://{pk}"
    )
    assert (binding.mime_type, binding.encoding) == ("application/json", ResourceEncoding.JSON)


def test_both_listings_report_a_kernel_resources_mime_type() -> None:
    server = _server()
    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=lambda: b"", permissions=OPEN, presenter=_PNG_FILE
        ),
        name="logo",
        uri_template="brand://logo",
    )
    server.register_resource(
        _selector(SelectorKind.RETRIEVE),
        name="invoice",
        uri_template="invoices://{pk}",
        mime_type="text/markdown",
        encoding=ResourceEncoding.TEXT,
    )
    context = server._call_context(user=None)
    listed = handle_resources_list(None, context)
    templates = handle_resources_templates_list(None, context)
    assert [(r["uri"], r["mimeType"]) for r in listed["resources"]] == [
        ("brand://logo", "image/png")
    ]
    assert [(t["uriTemplate"], t["mimeType"]) for t in templates["resourceTemplates"]] == [
        ("invoices://{pk}", "text/markdown")
    ]


def test_a_kernel_resource_carries_its_scope_gate() -> None:
    binding = _server().register_resource(
        _selector(SelectorKind.RETRIEVE), name="r", uri_template="r://{pk}", scopes=("read",)
    )
    assert binding.scopes == ("read",)
    assert binding.permissions == ()


def test_a_bare_string_scope_is_one_scope() -> None:
    server = _server()
    tool = server.register_tool(_service(), name="t", scopes="billing")
    resource = server.register_resource(
        _selector(SelectorKind.RETRIEVE), name="r", uri_template="r://{pk}", scopes="billing"
    )
    assert tool.scopes == resource.scopes == ("billing",)


def test_a_guarded_kernel_spec_registers_under_require_tool_permissions() -> None:
    """The spec's own permissions are what the guard check reads."""
    server = _server(require_tool_permissions=True)
    assert server.register_tool(_service(), name="guarded").name == "guarded"
    assert (
        server.register_resource(
            _selector(SelectorKind.RETRIEVE), name="guarded", uri_template="g://{pk}"
        ).name
        == "guarded"
    )
    with pytest.raises(ImproperlyConfigured, match="declares no permissions"):
        server.register_resource(
            SelectorSpec(
                kind=SelectorKind.RETRIEVE,
                selector=invoice_by_pk,
                reads=Parameters([Parameter("pk", "integer", required=True)]),
            ),
            name="unguarded",
            uri_template="u://{pk}",
        )


def test_a_kernel_resource_refuses_a_completion_for_no_variable() -> None:
    with pytest.raises(ImproperlyConfigured, match="completions name argument"):
        _server().register_resource(
            _selector(SelectorKind.RETRIEVE),
            name="r",
            uri_template="r://{pk}",
            completions={"nope": lambda value: ["1"]},
        )


@pytest.mark.parametrize(
    ("late", "overrides", "refusal", "match"),
    [
        pytest.param(
            _service(),
            {"late": {"paginate": True}},
            ImproperlyConfigured,
            "paginate",
            id="knob",
        ),
        # Refused by the tool registry's own check rather than the binding's, so
        pytest.param(
            _service(),
            {"late": {"server_arguments": ServerArguments(values={"tenant": 1})}},
            ImproperlyConfigured,
            "ServerArguments names tenant, which the spec does not declare",
            id="server-arguments",
        ),
        pytest.param(_service(), {}, ValueError, "Duplicate MCP tool name", id="name-taken"),
        pytest.param(
            ServiceSpec(service=lambda *, other: other, permissions=OPEN),
            {},
            ImproperlyConfigured,
            r"MCP tool 'late': .*\['other'\], which nothing fills",
            id="a-keyword-nothing-fills",
        ),
    ],
)
def test_register_tools_registers_nothing_when_an_entry_is_refused(
    late: Any, overrides: dict[str, Any], refusal: type[Exception], match: str
) -> None:
    server = _server()
    server.register_tool(_service(), name="taken")
    registry = SpecRegistry(
        [
            RegisteredSpec(name="early", spec=_service()),
            RegisteredSpec(name="taken" if refusal is ValueError else "late", spec=late),
        ]
    )
    with pytest.raises(refusal, match=match):
        server.register_tools(registry, overrides=overrides)
    assert [binding.name for binding in server.tools.all()] == ["taken"]


def test_the_kernel_bindings_are_exported_beside_the_others() -> None:
    from django_spec_mcp.registry import types
    from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding

    assert types.KernelToolBinding is KernelToolBinding
    assert types.KernelResourceBinding is KernelResourceBinding
    assert {"KernelToolBinding", "KernelResourceBinding"} <= set(types.__all__)


def test_a_binding_built_by_hand_reads_a_bare_string_scope_as_one() -> None:
    binding = KernelToolBinding(name="t", description="d", spec=_service(), scopes="billing")
    assert binding.scopes == ("billing",)
