from __future__ import annotations

from django.db.models import QuerySet

from jobs.models import Job


def list_jobs() -> QuerySet[Job]:
    return Job.objects.all()


def get_job(*, job_id: str) -> QuerySet[Job]:
    """A queryset, so a job that does not exist is the kernel's not-found."""
    return Job.objects.filter(pk=job_id)
