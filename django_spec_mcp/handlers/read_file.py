from __future__ import annotations

from django_service_specs import (
    FileResult,
    FileTooLarge,
)


def read_file(file: FileResult, budget: int | None) -> FileResult | FileTooLarge | TypeError:
    """``file`` read up to ``budget`` bytes, or why it was not; it is closed."""
    try:
        return FileResult(file.read(budget), filename=file.filename, content_type=file.content_type)
    except (FileTooLarge, TypeError) as exc:
        return exc


__all__ = ["read_file"]
