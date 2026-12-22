from __future__ import annotations

from django_service_specs import (
    FileResult,
)


def emptied_file(file: FileResult) -> FileResult:
    """``file``'s name and type around no bytes, to measure the answer around its content."""
    return FileResult(b"", filename=file.filename, content_type=file.content_type)


__all__ = ["emptied_file"]
