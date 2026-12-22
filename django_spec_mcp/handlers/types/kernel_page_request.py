from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KernelPageRequest:
    """The page a paginated ``LIST`` tool was asked for, before clamping."""

    page: int
    limit: int
    max_page_size: int | None
    include_total: bool = False


__all__ = ["KernelPageRequest"]
