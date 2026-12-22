from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from django.utils import timezone

from jobs.models import Job


def start_job(*, duration_seconds: int, request: Any) -> Job:
    """``request`` is the call's own, whose session id is where the push goes."""
    job: Job = Job.objects.create(duration_seconds=duration_seconds)

    from job_status.urls import server  # noqa: PLC0415 - urls imports this module

    session_id: str | None = request.headers.get("Mcp-Session-Id")

    threading.Thread(
        target=_run_in_background,
        args=(job.id, session_id, server),
        daemon=True,
    ).start()
    return job


def _run_in_background(job_id: Any, session_id: str | None, server: Any) -> None:
    """``notify`` is a coroutine, bridged by a short loop; an async worker awaits it."""
    try:
        job: Job = Job.objects.get(pk=job_id)
        job.status = "running"
        job.save(update_fields=["status"])

        time.sleep(job.duration_seconds)

        job.status = "done"
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at"])
    except Exception as exc:  # noqa: BLE001
        Job.objects.filter(pk=job_id).update(status="failed", error=str(exc))

    if session_id:
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": "notifications/jobs/done",
            "params": {"job_id": str(job_id)},
        }
        asyncio.run(server.notify(session_id, payload))
