from __future__ import annotations

from django.urls import path
from jobs.mcp import build_server

server = build_server()

urlpatterns = [
    # ``async_urls``, so the SSE GET works.
    path("mcp/", server.async_urls),
]
