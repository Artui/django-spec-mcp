from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_mcp.tasks.types.task_record import TaskRecord
from django_spec_mcp.tasks.types.task_store import TaskStore


@dataclass(frozen=True)
class TaskAnswer:
    """What one ``tasks/update`` gives its task, read and not yet written: ``record`` holds the
    answers so far, and ``resumes`` is whether they answer the question the task's run asked."""

    store: TaskStore
    record: TaskRecord
    accepted: dict[str, Any]
    remaining: dict[str, Any]
    resumes: bool


__all__ = ["TaskAnswer"]
