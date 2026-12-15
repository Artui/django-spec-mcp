from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django_service_specs import AFFORDANCES_KEY, FileResult, link_bindings

from django_spec_mcp._compat.reject_awaitable import reject_awaitable
from django_spec_mcp.output.encode_json import encode_json
from django_spec_mcp.registry.types.kernel_resource_binding import KernelResourceBinding
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding

# Sent to a task's client as its ``status_message``, so it carries nothing of the cause.
_CUT_FAULT: str = "The server's result_cut failed, or returned something of another shape."

# What ``with_tool_links`` adds to an answer, the arguments being the row's own values.
_LINK_KEYS: frozenset[str] = frozenset({"tool", "arguments"})

_SHAPES: tuple[tuple[type, ...], ...] = ((list, tuple), (Mapping,), (FileResult,))


def cut_result(
    hook: Callable[[Any, Any, Mapping[str, Any]], Any] | None,
    binding: KernelToolBinding | KernelResourceBinding,
    payload: Any,
    call_context: Mapping[str, Any],
) -> Any:
    """What a server's ``result_cut`` leaves of ``payload``, a failure of it a fault."""
    if hook is None or payload is None:
        return payload
    answer: Any = None
    try:
        links = link_bindings(binding.spec) if isinstance(binding, KernelToolBinding) else {}
        many = isinstance(payload, list | tuple)
        rows = payload if many else [payload]
        sent = [_sent_fields(row, links) for row in rows]
        answer = hook(binding, _copied(payload), call_context)
        _check_shape(payload, answer)
        answers = answer if many else [answer]
        kept = [
            _kept(row, left, before, links)
            for row, left, before in zip(rows, answers, sent, strict=True)
        ]
        return kept if many else kept[0]
    except Exception as exc:
        for held in (payload, answer):
            if isinstance(held, FileResult):
                with suppress(Exception):
                    held.close()
        raise ImproperlyConfigured(_CUT_FAULT) from exc


@dataclass(frozen=True)
class _ReplacedFile(FileResult):
    """The file a cut answered with, closing the one it was handed as well."""

    replaced: FileResult = field(kw_only=True)

    def close(self) -> None:
        try:
            super().close()
        finally:
            self.replaced.close()


def _copied(value: Any) -> Any:
    """``value`` for a hook to change in place; a file is handed over itself, unread."""
    if isinstance(value, Mapping):
        return {key: _copied(held) for key, held in value.items()}
    if isinstance(value, list | tuple):
        return [_copied(held) for held in value]
    if isinstance(value, memoryview):
        return bytes(value)
    return value if isinstance(value, FileResult) else deepcopy(value)


def _shape(value: Any) -> tuple[type, ...] | None:
    """Which of a list, a mapping or a file ``value`` is, ``None`` for anything else."""
    return next((shape for shape in _SHAPES if isinstance(value, shape)), None)


def _check_shape(handed: Any, answer: Any) -> None:
    """Refuse an ``answer`` to be awaited, or of another shape than what was ``handed``."""
    reject_awaitable(
        answer,
        call="result_cut",
        remedy="Make it a plain 'def'; the async transport runs it in a thread.",
        hazard="the payload would be sent uncut.",
    )
    if _shape(answer) != _shape(handed):
        raise TypeError(f"It returned {type(answer).__name__} for {type(handed).__name__}.")


def _kept(row: Any, answer: Any, sent: dict[str, str | None], links: dict[str, Any]) -> Any:
    """One row as the cut left it, or the whole payload when it is not a list."""
    _check_shape(row, answer)
    if isinstance(answer, Mapping):
        return _without_stale_links(dict(answer), sent, links)
    if isinstance(answer, FileResult):
        return _ReplacedFile(
            answer.content, answer.filename, answer.content_type, answer.size, replaced=row
        )
    return answer


def _sent_fields(row: Any, links: dict[str, Any]) -> dict[str, str | None]:
    """Each field a link reads as the JSON a client gets, so ``1`` and ``True`` differ."""
    if not isinstance(row, Mapping):
        return {}
    read = {name for reads in links.values() for name in reads.values()}
    return {name: encode_json(row[name]) if name in row else None for name in read}


def _without_stale_links(
    row: dict[str, Any], sent: dict[str, str | None], links: dict[str, Any]
) -> dict[str, Any]:
    """``row`` with no ``tool`` or ``arguments`` on a link reading a field the cut changed."""
    left = _sent_fields(row, links)
    changed = {name for name, value in sent.items() if left[name] != value}
    fresh = {name for name, reads in links.items() if changed.isdisjoint(reads.values())}
    if len(fresh) == len(links) or AFFORDANCES_KEY not in row:
        return row
    entries = row.pop(AFFORDANCES_KEY)
    if isinstance(entries, Mapping):
        row[AFFORDANCES_KEY] = {
            name: entry if name in fresh else _unlinked(entry)
            for name, entry in entries.items()
            if isinstance(entry, Mapping)
        }
    return row


def _unlinked(entry: Mapping[str, Any]) -> dict[str, Any]:
    """An affordance's answer, naming no tool."""
    return {key: value for key, value in entry.items() if key not in _LINK_KEYS}


__all__ = ["cut_result"]
