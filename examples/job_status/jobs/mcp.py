from __future__ import annotations

import django_filters
from django_service_specs import (
    DataclassPresenter,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_mcp import InMemorySessionStore, MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from jobs.models import Job
from jobs.selectors import get_job, list_jobs
from jobs.services import start_job
from jobs.shapes import JobOutput

# Deliberately open, and saying so: a spec declaring no permissions is refused
# at registration. Swap it for a real ``PermissionCheck`` in anything real.
OPEN = [Unrestricted()]

JOB = DataclassPresenter(JobOutput)


class JobFilterSet(django_filters.FilterSet):
    status = django_filters.ChoiceFilter(choices=Job.STATUS_CHOICES)
    # Read as an array of public names: newest first is ``ordering: ["-created"]``.
    ordering = django_filters.OrderingFilter(fields=(("created_at", "created"),))

    class Meta:
        model = Job
        fields = ["status"]


def build_server() -> MCPServer:
    server = MCPServer(
        name="job-status-example",
        version="0.0.1",
        auth_backend=AllowAnyBackend(),
        session_store=InMemorySessionStore(),
    )

    server.register_tool(
        ServiceSpec(
            service=start_job,
            reads=Parameters(
                [Parameter("duration_seconds", "integer", required=True, minimum=1, maximum=60)]
            ),
            presenter=JOB,
            # ``atomic=False``: the worker thread must see the row, so no transaction holds it.
            atomic=False,
            permissions=OPEN,
        ),
        name="jobs.start",
        description="Start a job and return immediately with its id.",
    )

    server.register_resource(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=get_job,
            reads=Parameters([Parameter("job_id", "string", format="uuid", required=True)]),
            presenter=JOB,
            permissions=OPEN,
        ),
        name="job",
        uri_template="jobs://{job_id}",
        description="Read the latest status of a single job.",
    )

    server.register_tool(
        SelectorSpec(
            kind=SelectorKind.LIST,
            selector=list_jobs,
            filter_set=JobFilterSet,
            presenter=JOB,
            permissions=OPEN,
        ),
        name="jobs.list",
        description="List jobs, optionally filtered by status, ordered, paginated.",
        paginate=True,
    )

    return server
