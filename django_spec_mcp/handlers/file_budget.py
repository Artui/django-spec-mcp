from __future__ import annotations

from typing import Any

from django_spec_mcp.output.encode_json import encode_json


def file_budget(ceiling: int | None, envelope: Any) -> int | None:
    """The most bytes whose base64, in ``envelope`` around no file, keeps it under ``ceiling``."""
    if ceiling is None:
        return None
    spare = ceiling - len(encode_json(envelope).encode("utf-8"))
    return max(spare, 0) // 4 * 3


__all__ = ["file_budget"]
