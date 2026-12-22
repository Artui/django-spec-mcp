from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_service_specs import (
    CallSeeds,
    Grant,
)


@dataclass(frozen=True)
class KernelAdmission:
    """A kernel call its spec's class-level checks admitted, as ``dispatch`` is to run it."""

    principal: Any
    grant: Grant | None
    call_context: dict[str, Any]
    seeds: CallSeeds | None
    refusal: Exception | None = None
    """What ``dispatch`` is left to refuse the call with, the checks' own ``ServiceError`` say."""


__all__ = ["KernelAdmission"]
