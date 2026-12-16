"""Product boundaries: optional campaign add-on and service import direction."""

import ast
from pathlib import Path
from unittest.mock import MagicMock

from fastapi import FastAPI

from oikko_email.api.workspace_app import create_workspace_app_router

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "oikko_email"

# A package may not import any package listed against it.
FORBIDDEN = {
    "verification": ("campaigns", "finder", "pipeline", "ingest", "mcp", "api", "jobs", "saas"),
    "finder": ("campaigns", "pipeline", "api", "jobs", "saas", "mcp"),
    "ingest": ("campaigns", "verification", "finder", "pipeline", "api", "jobs", "saas", "mcp"),
}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def test_service_packages_respect_import_direction():
    violations = []
    for package, banned in FORBIDDEN.items():
        for path in (PACKAGE / package).rglob("*.py"):
            for module in imported_modules(path):
                parts = module.split(".")
                if parts[0] == "oikko_email" and len(parts) > 1 and parts[1] in banned:
                    violations.append(f"{path.relative_to(PACKAGE)} imports {module}")
    assert violations == []


def paths(router) -> set[str]:
    app = FastAPI()
    app.include_router(router)
    return set(app.openapi()["paths"])


def test_campaign_routes_are_registered_only_with_the_flag(monkeypatch):
    monkeypatch.setenv("OIKKO_FEATURE_CAMPAIGNS", "0")
    off = paths(create_workspace_app_router(MagicMock()))
    monkeypatch.setenv("OIKKO_FEATURE_CAMPAIGNS", "1")
    on = paths(create_workspace_app_router(MagicMock()))
    assert "/api/app/campaigns" not in off
    assert "/api/app/campaigns" in on
    assert "/api/app/runs/{job_id}/dns-recheck" in off
    assert "/api/app/features" in off
