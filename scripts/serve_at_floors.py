from __future__ import annotations

import json
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

import django
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.test import Client
from django.urls import path
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    FieldMarking,
    ServiceSpec,
    Unrestricted,
)

# Filled once Django is set up; ``ROOT_URLCONF`` is this module.
urlpatterns: list[Any] = []

_PROTOCOL = "2025-11-25"
_TOOL = "groups.create"


@dataclass
class _NewGroup:
    name: str
    number: int


@dataclass
class _GroupRow:
    id: Annotated[int, FieldMarking.handle()]
    name: Annotated[str, FieldMarking.label()]


def _check_the_floors() -> None:
    """Exit unless each dependency is installed at its floor, where ``4.2`` means ``4.2.0``."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    dependencies = tomllib.loads(pyproject.read_text())["project"]["dependencies"]
    above = []
    for entry in dependencies:
        found = re.match(r"([\w.-]+)(?:\[[^\]]*\])?>=([\d.]+)", entry)
        if found is None:
            sys.exit(f"FAILED: no floor to read in {entry!r}")
        name, floor = found[1], found[2]
        installed = version(name)
        print(f"{name} {installed}, declared floor {floor}")
        if re.sub(r"(\.0)+$", "", installed) != re.sub(r"(\.0)+$", "", floor):
            above.append(name)
    if above:
        sys.exit(f"FAILED: not installed at the declared floor: {', '.join(above)}")


def _mount() -> None:
    # The package imports auth's models, so it waits for ``django.setup()``.
    from django_spec_mcp import MCPServer  # noqa: PLC0415 - needs the app registry
    from django_spec_mcp.auth.backends.allow_any_backend import (  # noqa: PLC0415
        AllowAnyBackend,
    )

    group = apps.get_model("auth", "Group")

    def create_group(*, name: str, number: int) -> Any:
        return group.objects.create(name=f"{name}-{number}")

    server = MCPServer(name="floor", auth_backend=AllowAnyBackend())
    server.register_tool(
        ServiceSpec(
            service=create_group,
            permissions=[Unrestricted()],
            validator=DataclassValidator(_NewGroup),
            presenter=DataclassPresenter(_GroupRow),
        ),
        name=_TOOL,
        description="Create a numbered group.",
    )
    urlpatterns.append(path("mcp/", server.urls))


def _post(
    client: Client, method: str, params: dict[str, Any], **headers: str
) -> tuple[dict[str, Any], Any]:
    """Send one JSON-RPC request, and return its ``result`` and the response's headers."""
    body = {"jsonrpc": "2.0", "id": method, "method": method, "params": params}
    response = client.post(
        "/mcp/", data=json.dumps(body), content_type="application/json", headers=headers
    )
    assert response.status_code == 200, (response.status_code, response.content)
    answer = response.json()
    assert answer["jsonrpc"] == "2.0" and answer["id"] == method, answer
    assert "error" not in answer, answer
    return answer["result"], response.headers


def _serve() -> None:
    call_command("migrate", verbosity=0)
    groups = apps.get_model("auth", "Group").objects
    client = Client()

    hello = {
        "protocolVersion": _PROTOCOL,
        "capabilities": {},
        "clientInfo": {"name": "floor", "version": "0"},
    }
    initialized, headers = _post(client, "initialize", hello)
    assert initialized["protocolVersion"] == _PROTOCOL, initialized
    assert "tools" in initialized["capabilities"], initialized
    session = {"Mcp-Protocol-Version": _PROTOCOL, "Mcp-Session-Id": headers["Mcp-Session-Id"]}
    print("SERVED initialize:", initialized["serverInfo"])

    listed, _ = _post(client, "tools/list", {}, **session)
    (tool,) = listed["tools"]
    assert tool["name"] == _TOOL, tool
    assert tool["inputSchema"]["properties"]["number"]["type"] == "integer", tool
    print("SERVED tools/list:", tool["name"], sorted(tool["inputSchema"]["properties"]))

    call = {"name": _TOOL, "arguments": {"name": "editors", "number": 1}}
    called, _ = _post(client, "tools/call", call, **session)
    row = groups.get()
    assert not called.get("isError"), called
    assert row.name == "editors-1", row.name
    assert called["structuredContent"] == {"id": row.pk, "name": "editors-1"}, called
    print("SERVED tools/call:", called["structuredContent"])

    call = {"name": _TOOL, "arguments": {"name": "writers", "number": "two"}}
    refused, _ = _post(client, "tools/call", call, **session)
    assert refused.get("isError") is True, refused
    (content,) = refused["content"]
    error = json.loads(content["text"])["error"]
    assert error["type"] == "validation_error" and list(error["detail"]) == ["number"], refused
    assert groups.count() == 1, list(groups.values_list("name", flat=True))
    print("REFUSED invalid arguments:", error)


def main() -> None:
    _check_the_floors()
    with tempfile.TemporaryDirectory() as directory:
        database = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(Path(directory) / "floor.sqlite3"),
        }
        settings.configure(
            SECRET_KEY="x",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF=__name__,
            INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth"],
            DATABASES={"default": database},
        )
        django.setup()
        _mount()
        _serve()


if __name__ == "__main__":
    main()
