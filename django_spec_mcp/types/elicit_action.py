from __future__ import annotations

from enum import Enum


class ElicitAction(str, Enum):  # noqa: UP042 - StrEnum changes what str() returns
    """What the user did with the form, per ``ElicitResult.action``."""

    ACCEPT = "accept"
    DECLINE = "decline"
    CANCEL = "cancel"
