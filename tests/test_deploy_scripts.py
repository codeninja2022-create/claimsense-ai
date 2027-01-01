"""Module 12.3: what reaches Terraform, and that the load balancer sends every API route to the API."""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

import pytest

from api.claimsense_api.app import app
from scripts.deploy import entra_tfvars

PATHS = json.loads((Path(__file__).resolve().parents[1] / "infra" / "api_paths.json").read_text(encoding="utf-8"))
DOCS_ROUTES = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}     # not exposed on the deployed stack
ENV = {"ENTRA_TENANT_ID": "t", "ENTRA_WEB_CLIENT_ID": "w", "ENTRA_API_CLIENT_ID": "a", "ENTRA_MCP_CLIENT_ID": "m"}


def to_api(path: str) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in PATHS)


def test_every_api_route_is_sent_to_the_api():
    routes = {route.path for route in app.routes} - DOCS_ROUTES
    missed = [r for r in routes if not to_api(re.sub(r"\{[^}]+\}", "x", r))]
    assert routes and not missed


@pytest.mark.parametrize("path", ["/", "/index.html", "/assets/app.js", "/claimsx", "/docs"])
def test_everything_else_goes_to_the_web_app(path):
    assert not to_api(path)


def test_tfvars_carries_identifiers_only():
    text = entra_tfvars({**ENV, "ENTRA_API_CLIENT_SECRET": "do-not-copy", "OPENAI_API_KEY": "nor-this"})
    assert 'ENTRA_TENANT_ID = "t"' in text
    assert "do-not-copy" not in text and "nor-this" not in text and "SECRET" not in text


def test_tfvars_refuses_when_an_id_is_missing():
    with pytest.raises(SystemExit, match="ENTRA_MCP_CLIENT_ID"):
        entra_tfvars({**ENV, "ENTRA_MCP_CLIENT_ID": " "})
