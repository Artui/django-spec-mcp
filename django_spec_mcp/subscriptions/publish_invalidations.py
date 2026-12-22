from __future__ import annotations

from asgiref.sync import async_to_sync
from django.db import transaction

from django_spec_mcp.subscriptions.publish_after_commit import publish_after_commit
from django_spec_mcp.subscriptions.resource_updated import resource_updated
from django_spec_mcp.subscriptions.types.subscription_broker import SubscriptionBroker
from django_spec_mcp.subscriptions.utils import topic_for_resource


def publish_invalidations(broker: SubscriptionBroker | None, uris: tuple[str, ...]) -> None:
    """Announce that ``uris`` changed — **after the transaction commits**."""
    if broker is None or not uris:
        return
    transaction.on_commit(lambda: _publish_now(broker, uris))


def _publish_now(broker: SubscriptionBroker, uris: tuple[str, ...]) -> None:
    """Run the publishes from a committed, loop-free thread."""
    async_to_sync(_publish_all)(broker, uris)


async def _publish_all(broker: SubscriptionBroker, uris: tuple[str, ...]) -> None:
    for uri in uris:
        await broker.publish(topic_for_resource(uri), resource_updated(uri))


__all__ = ["publish_after_commit", "publish_invalidations", "resource_updated"]
