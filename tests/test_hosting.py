"""Deployment boundary tests. These never call the model provider."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from hosting import configure, Window
from main import app


def test_browser_origin_is_exact(monkeypatch):
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://demo.example.org")
    demo = FastAPI()
    configure(demo)
    with TestClient(demo) as client:
        for origin, status in [("https://demo.example.org", 200), ("https://other.example.org", 400)]:
            response = client.options("/api/profile", headers={
                "Origin": origin, "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "Authorization, Content-Type"})
            assert response.status_code == status
            assert response.headers.get("Access-Control-Allow-Origin") == (origin if status == 200 else None)
    for origin in ("*", "https://*.example.org", "http://demo.example.org", "https://example.org/path"):
        monkeypatch.setenv("FRONTEND_ORIGIN", origin)
        with pytest.raises(RuntimeError):
            configure(FastAPI())


def test_account_burst_limits_and_expiry(monkeypatch):
    monkeypatch.setenv("ACCOUNT_REQUESTS_PER_MINUTE", "1")
    demo = FastAPI()
    configure(demo)
    with TestClient(demo) as client:
        assert client.post("/api/auth/signup").status_code == 404
        assert client.post("/api/eval/token").status_code == 429
        assert client.get("/health").status_code == 404
    now = [1]
    monkeypatch.setattr("hosting.time.monotonic", lambda: now[0])
    quota = Window(1)
    assert quota.allow() and not quota.allow()
    now[0] += 61
    assert quota.allow()


def test_password_never_echoed_in_validation():
    with TestClient(app) as client:
        response = client.post("/api/auth/signup", json={"email": "invalid", "password": "canary123"})
        assert response.status_code == 422
        assert "canary123" not in response.text
