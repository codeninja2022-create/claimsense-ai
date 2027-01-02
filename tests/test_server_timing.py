"""A successful read says where its time went (Server-Timing); a refusal says nothing about it."""
from __future__ import annotations

from fastapi.testclient import TestClient

from api.claimsense_api import app as app_module
from scripts.load_test import server_timing

client = TestClient(app_module.app, base_url="http://localhost")


def get(monkeypatch, result):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setattr(app_module, "governed", lambda principal, tool, **args: result)
    monkeypatch.setattr(app_module, "audit", lambda *a, **k: None)
    return client.get("/claims", headers={"X-Dev-User": "alice"})


def test_a_successful_read_reports_its_steps(monkeypatch):
    response = get(monkeypatch, [])
    steps = server_timing(response.headers["Server-Timing"])
    assert response.status_code == 200 and {"tool", "audit", "total"} <= set(steps)
    assert steps["total"] >= steps["tool"]


def test_a_refused_read_reports_nothing(monkeypatch):
    response = get(monkeypatch, app_module.refused())
    assert response.status_code == 403 and "Server-Timing" not in response.headers


def test_health_check_has_no_timing_header():
    assert "Server-Timing" not in client.get("/healthz").headers
