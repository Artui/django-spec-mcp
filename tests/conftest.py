from __future__ import annotations

import json
import sys
from typing import Any

import pytest
from django.test import Client
from fakeredis import FakeAsyncRedis


@pytest.fixture
def client() -> Client:
    return Client()


def post_jsonrpc(
    client: Client,
    *,
    method: str,
    params: dict[str, Any] | None = None,
    request_id: int | str | None = 1,
    session_id: str | None = None,
    protocol_version: str | None = "2025-11-25",
    is_notification: bool = False,
) -> Any:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if not is_notification:
        body["id"] = request_id
    headers: dict[str, str] = {}
    if session_id is not None:
        headers["HTTP_MCP_SESSION_ID"] = session_id
    if protocol_version is not None:
        headers["HTTP_MCP_PROTOCOL_VERSION"] = protocol_version
    return client.post(
        "/mcp/",
        data=json.dumps(body),
        content_type="application/json",
        **headers,
    )


@pytest.fixture
def jsonrpc(client: Client):
    def _post(
        method: str,
        params: dict[str, Any] | None = None,
        *,
        request_id: int | str | None = 1,
        session_id: str | None = None,
        protocol_version: str | None = "2025-11-25",
        is_notification: bool = False,
    ):
        return post_jsonrpc(
            client,
            method=method,
            params=params,
            request_id=request_id,
            session_id=session_id,
            protocol_version=protocol_version,
            is_notification=is_notification,
        )

    return _post


@pytest.fixture
def initialized_session(client: Client) -> str:
    """Run an ``initialize`` and return the issued session id."""
    response = post_jsonrpc(
        client,
        method="initialize",
        params={
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0.0"},
        },
        protocol_version=None,
    )
    assert response.status_code == 200
    return response["Mcp-Session-Id"]


# On 3.11 coverage loses frames that redis 5's ``timeout(0)`` poll cancels through.
@pytest.fixture
def redis_poll_without_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    async def can_read_destructive(self: Any) -> bool:
        return await self.can_read(0)

    if sys.version_info < (3, 12):
        connection = FakeAsyncRedis().connection_pool.connection_class
        monkeypatch.setattr(connection, "can_read_destructive", can_read_destructive)
