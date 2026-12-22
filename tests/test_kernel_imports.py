from __future__ import annotations

import ast
from pathlib import Path

import django_service_specs

import django_spec_mcp


def _kernel_imports() -> set[tuple[str, str, str]]:
    # (file, module, name), with an empty name for ``import <module>``, which hides what is read.
    found = set()
    for path in Path(django_spec_mcp.__path__[0]).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                found |= {(path.name, node.module or "", alias.name) for alias in node.names}
            elif isinstance(node, ast.Import):
                found |= {(path.name, alias.name, "") for alias in node.names}
    return {entry for entry in found if entry[1].partition(".")[0] == "django_service_specs"}


def test_every_kernel_import_is_a_name_the_kernels_root_exports() -> None:
    # The import hook misses a subpackage taken as a name, and one read off the kernel's module.
    public = {("django_service_specs", name) for name in django_service_specs.__all__}
    taken = _kernel_imports()
    assert ("kernel_refusals.py", "django_service_specs", "DispatchError") in taken
    assert {entry for entry in taken if entry[1:] not in public} == set()
