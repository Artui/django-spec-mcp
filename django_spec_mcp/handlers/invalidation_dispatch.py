from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction

from django_spec_mcp.handlers.types.context import MCPCallContext
from django_spec_mcp.registry.types.kernel_tool_binding import KernelToolBinding
from django_spec_mcp.subscriptions.publish_invalidations import publish_invalidations
from django_spec_mcp.subscriptions.render_invalidations import render_invalidations
from django_spec_mcp.subscriptions.types.subscription_broker import SubscriptionBroker
from django_spec_mcp.types.result_type import ResultType


def announce_invalidations(
    binding: Any,
    result: Any,
    arguments: Mapping[str, Any],
    context: MCPCallContext,
    uncut: Sequence[tuple[str, ...]],
) -> None:
    """Publish a binding's ``invalidates=`` URIs for a call that changed something."""
    if not _completed(result):
        return
    if uncut and isinstance(result.get("structuredContent"), dict):
        _publish_unrepeated(context.subscriptions, uncut[0])
        return
    uris = render_invalidations(binding.invalidates, payload=result, arguments=arguments)
    publish_invalidations(context.subscriptions, uris)


async def announce_invalidations_async(
    binding: Any,
    result: Any,
    arguments: Mapping[str, Any],
    context: MCPCallContext,
    uncut: Sequence[tuple[str, ...]],
) -> None:
    """The async transport's route to the same function."""
    await sync_to_async(announce_invalidations, thread_sensitive=True)(
        binding, result, arguments, context, uncut
    )


def render_uncut(
    binding: KernelToolBinding,
    arguments: Mapping[str, Any],
    context: MCPCallContext,
    uncut: list[tuple[str, ...]],
    payload: Any,
) -> None:
    """Keep in ``uncut`` the URIs an opted-in binding announces of ``payload``, and no more."""
    if (
        not binding.invalidates_may_reveal_cut_fields
        or context.subscriptions is None
        or not isinstance(payload, Mapping)
    ):
        return
    fields = {"structuredContent": dict(payload)}
    try:
        uris = render_invalidations(binding.invalidates, payload=fields, arguments=arguments)
    except Exception:
        raise ImproperlyConfigured(
            f"Tool {binding.name!r}: an invalidates= address could not be rendered."
        ) from None
    uncut.append(uris)


def _completed(result: Any) -> bool:
    """Whether ``result`` is the answer to a call that ran to its end with no error."""
    return (
        isinstance(result, dict)
        and not result.get("isError")
        and result.get("resultType", ResultType.COMPLETE.value) == ResultType.COMPLETE.value
    )


def _publish_unrepeated(broker: SubscriptionBroker | None, uris: tuple[str, ...]) -> None:
    """Publish after the commit, a broker's failure told without the text naming the address."""

    def publish() -> None:
        try:
            publish_invalidations(broker, uris)
        except Exception as exc:
            raise RuntimeError(
                f"The subscription broker failed with {type(exc).__name__}."
            ) from None

    transaction.on_commit(publish)


__all__ = ["announce_invalidations", "announce_invalidations_async", "render_uncut"]
