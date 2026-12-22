from __future__ import annotations

from typing import Any

from asgiref.sync import async_to_sync
from django.db import transaction

from django_spec_mcp.subscriptions.types.subscription_broker import SubscriptionBroker


def publish_after_commit(
    broker: SubscriptionBroker | None, topic: str, payload: dict[str, Any]
) -> None:
    """One notification, on the same terms as an invalidation."""
    if broker is None:
        return
    transaction.on_commit(lambda: _publish_one(broker, topic, payload))


def _publish_one(broker: SubscriptionBroker, topic: str, payload: dict[str, Any]) -> None:
    async_to_sync(broker.publish)(topic, payload)


__all__ = ["publish_after_commit"]
