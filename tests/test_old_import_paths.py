from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

import django_spec_mcp

# What the published 0.24.0 defined in each module that has since been renamed or split.
_MOVED: dict[str, list[str]] = {
    "_compat.tracing": ["span"],
    "adapters.ui_to_resource": ["ui_view_to_resource"],
    "auth.audience": ["audience_matches"],
    "auth.insufficient_scope_response": ["build_insufficient_scope_response"],
    "auth.types.auth_backend": ["MCPAuthBackend"],
    "auth.unauthenticated_response": ["build_unauthenticated_response"],
    "handlers.async_dispatch": ["adispatch"],
    "handlers.handle_initialize": ["build_capabilities"],
    "handlers.input_dispatch": [
        "TOOLS_CALL_METHOD",
        "ask_for_input",
        "refusal_result",
        "resolve_prior_input",
    ],
    "handlers.invalidation_dispatch": [
        "announce_invalidations",
        "announce_invalidations_async",
        "render_uncut",
    ],
    "handlers.kernel_utils": [
        "logger",
        "AdmittedCall",
        "KernelAdmission",
        "KernelPageRequest",
        "acaller_context",
        "admit_kernel_call",
        "admit_kernel_read",
        "admit_kernel_tool_call",
        "admits_tool",
        "admits_without_arguments",
        "admitted_arguments",
        "ask_call_context_base",
        "base_in_time",
        "bound_unpaginated_rows",
        "call_context",
        "caller_context",
        "carry_token",
        "copy_request",
        "denial_as_tool_error",
        "denies_as_tool_errors",
        "found_no_row",
        "gate_in_time",
        "invalid_arguments_error",
        "not_found_result",
        "on_the_wire",
        "page_request",
        "present_tool_result",
        "principal_of",
        "ran_under",
        "raw_values_request",
        "refuses_without_arguments",
        "resolve_tool_call",
        "resource_read_result",
        "resource_refusal",
        "seat",
        "tool_call_context",
        "tool_named",
        "tool_refusal_scene",
        "tool_result",
        "unguarded_grant",
        "without_raw_values",
    ],
    "handlers.offered_tools": ["declares_operation_conditions", "unavailable_tools"],
    "handlers.pagination": ["paginate"],
    "handlers.render_prompt_messages": ["normalize_render_result"],
    "handlers.task_dispatch": ["maybe_create_task"],
    "handlers.tasks_utils": [
        "TaskAnswer",
        "declares_tasks_extension",
        "missing_capability_error",
        "owned_by_caller",
        "owned_task",
        "read_task_answer",
        "resolve_task_id",
        "unknown_task_error",
    ],
    "handlers.types.context": ["MCPCallContext"],
    "output.error_tool_result": ["build_error_tool_result"],
    "output.tool_result": ["build_tool_result"],
    "schema.agent_conventions": [
        "HANDLE_DESCRIPTION",
        "HANDLE_LINE",
        "MISSING_ARGUMENTS",
        "PAGED_QUERY_PARAM_SCOPE",
        "PAGED_QUERY_PARAM_SCOPE_WITH_TOTAL",
        "append_agent_conventions",
    ],
    "server.utils": ["UnguardedToolWarning"],
    "subscriptions.publish_after_task": ["publish_task_status"],
    "subscriptions.publish_invalidations": ["publish_after_commit", "resource_updated"],
    "transport.origin_validation": ["is_origin_allowed"],
    "transport.progress_dispatch": [
        "can_report_progress",
        "preflight_admission",
        "preflight_in_time",
        "progress_token",
        "stream_with_progress",
    ],
    "transport.protocol_version": ["resolve_protocol_version"],
    "transport.response_stream": ["logger", "build_response_stream"],
    "transport.sse_response": [
        "build_sse_response",
        "format_event",
        "keepalive_interval_seconds",
        "stream_events",
    ],
    "transport.subscription_stream": ["build_subscription_stream", "subscription_closed_response"],
}


@pytest.mark.parametrize(
    ("module", "name"), [(module, name) for module, names in _MOVED.items() for name in names]
)
def test_a_name_that_moved_still_imports_from_its_old_path(module: str, name: str) -> None:
    old = importlib.import_module(f"django_spec_mcp.{module}")
    assert name in old.__all__
    assert getattr(old, name) is not None


def _imports_from_elsewhere() -> set[tuple[str, str, str]]:
    # (file, module, name) for a name the package reads off a module that only re-exports it.
    root = Path(django_spec_mcp.__path__[0])
    found = set()
    for path in root.rglob("*.py"):
        if path.name == "__init__.py" or _module_of(path, root) in _MOVED:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                old = _MOVED.get(node.module.removeprefix("django_spec_mcp."), [])
                found |= {(path.name, node.module, a.name) for a in node.names if a.name in old}
    return found


def _module_of(path: Path, root: Path) -> str:
    return ".".join(path.relative_to(root).with_suffix("").parts)


def test_the_package_itself_never_imports_from_an_old_path() -> None:
    assert _imports_from_elsewhere() == set()


@pytest.mark.parametrize("module", ["handlers.kernel_utils", "transport.response_stream"])
def test_a_moved_function_logs_under_the_name_it_had(module: str) -> None:
    old = importlib.import_module(f"django_spec_mcp.{module}")
    assert old.logger.name == f"django_spec_mcp.{module}"
