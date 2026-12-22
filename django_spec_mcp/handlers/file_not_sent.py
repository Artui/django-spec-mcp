from __future__ import annotations

from django_service_specs import (
    FileResult,
    FileTooLarge,
)

from django_spec_mcp.observability.get_logger import get_logger

# The name operators already filter on, from before this module was split out.
logger = get_logger("django_spec_mcp.handlers.kernel_utils")


def file_not_sent(label: str, file: FileResult, ceiling: int | None, exc: FileTooLarge) -> str:
    """The note for a file over the ceiling, worded as django-spec-agents words its own."""
    size = f"{file.size} bytes" if file.size is not None else f"at least {exc.max_bytes + 1} bytes"
    logger.warning(
        "Result bound exceeded: %s produced a %s file over a %s byte ceiling", label, size, ceiling
    )
    return (
        f"[{file.filename}] is a {file.content_type} file ({size}), over the {ceiling}-byte "
        "limit for returning a file's contents once base64-encoded; it was described rather "
        "than sent."
    )


__all__ = ["file_not_sent"]
