"""PostgreSQL-backed integration tests for signup, login, profiles, and eval tokens."""

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from auth import decode_access_token  # noqa: E402
from db import SessionLocal  # noqa: E402
from main import app  # noqa: E402
from models import User  # noqa: E402


def new_email() -> str:
    return f"auth-test-{uuid.uuid4().hex}@example.com"


def account_payload(email: str | None = None, **profile_overrides) -> dict:
    profile = {
        "address": "14 Test Road",
        "city": "Bengaluru",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "diet": "veg",
        "allergens": ["peanut"],
        "default_budget": 500,
    }
    profile.update(profile_overrides)
    return {"email": email or new_email(), "password": "correct horse battery 29!", "profile": profile}


@pytest.fixture
def api():
    created_ids: set[str] = set()
    with TestClient(app) as client:
        yield client, created_ids
    if created_ids:
        with SessionLocal.begin() as session:
            session.execute(delete(User).where(User.id.in_(created_ids)))


def track_token(token: str, created_ids: set[str]) -> str:
    user_id = decode_access_token(token)["sub"]
    created_ids.add(user_id)
    return user_id


def signup(client: TestClient, created_ids: set[str], payload: dict | None = None) -> tuple[str, str]:
    response = client.post("/api/auth/signup", json=payload or account_payload())
    assert response.status_code == 201, response.text
    token = response.json()["access_token"]
    return token, track_token(token, created_ids)


def test_signup_hashes_password_and_login_returns_bearer_token(api):
    client, created_ids = api
    payload = account_payload()
    token, user_id = signup(client, created_ids, payload)
    claims = decode_access_token(token)
    assert claims["sub"] == user_id
    assert claims["exp"] > claims["iat"]
    with SessionLocal() as session:
        user = session.get(User, user_id)
        assert user is not None
        assert user.password_hash != payload["password"]
        assert user.password_hash.startswith("$argon2id$")

    response = client.post(
        "/api/auth/login", json={"email": payload["email"].upper(), "password": payload["password"]}
    )
    assert response.status_code == 200
    login_token = response.json()["access_token"]
    assert decode_access_token(login_token)["sub"] == user_id


def test_login_rejects_wrong_and_unknown_credentials(api):
    client, created_ids = api
    payload = account_payload()
    signup(client, created_ids, payload)
    assert client.post(
        "/api/auth/login", json={"email": payload["email"], "password": "not the password"}
    ).status_code == 401
    assert client.post(
        "/api/auth/login", json={"email": new_email(), "password": "not the password"}
    ).status_code == 401


def test_profile_requires_authentication(api):
    client, _ = api
    assert client.get("/api/profile").status_code == 401
    assert client.patch("/api/profile", json={"city": "Mumbai"}).status_code == 401
    assert client.get("/api/profile", headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_profiles_are_isolated_and_update_validates_inputs(api):
    client, created_ids = api
    token_a, _ = signup(client, created_ids, account_payload(city="Bengaluru"))
    token_b, _ = signup(client, created_ids, account_payload(city="Mumbai", diet="jain"))
    auth_a = {"Authorization": f"Bearer {token_a}"}
    auth_b = {"Authorization": f"Bearer {token_b}"}

    changed = client.patch(
        "/api/profile", headers=auth_a, json={"city": "Delhi", "default_budget": 900}
    )
    assert changed.status_code == 200
    assert changed.json()["city"] == "Delhi"
    assert changed.json()["default_budget"] == 900
    other = client.get("/api/profile", headers=auth_b)
    assert other.status_code == 200
    assert other.json()["city"] == "Mumbai"
    assert other.json()["diet"] == "jain"

    assert client.patch("/api/profile", headers=auth_a, json={"latitude": 91}).status_code == 422
    assert client.patch("/api/profile", headers=auth_a, json={"allergens": ["unknown"]}).status_code == 422
    assert client.patch("/api/profile", headers=auth_a, json={"latitude": 10}).status_code == 422


def test_eval_endpoint_issues_fresh_isolated_users_and_exact_response(api):
    client, created_ids = api
    existing_token, existing_id = signup(client, created_ids)
    payload = {"diet": "eggetarian", "allergens": ["soy"], "city": "Chennai", "budget": 700}
    first = client.post("/api/eval/token", json=payload)
    second = client.post("/api/eval/token", json=payload)
    assert first.status_code == 200
    assert set(first.json()) == {"token"}
    first_id = track_token(first.json()["token"], created_ids)
    second_id = track_token(second.json()["token"], created_ids)
    assert len({existing_id, first_id, second_id}) == 3

    first_profile = client.get(
        "/api/profile", headers={"Authorization": f"Bearer {first.json()['token']}"}
    )
    assert first_profile.status_code == 200
    assert first_profile.json()["city"] == "Chennai"
    assert first_profile.json()["diet"] == "eggetarian"
    assert first_profile.json()["allergens"] == ["soy"]
    assert first_profile.json()["default_budget"] == 700


def test_invalid_profile_is_rejected_at_signup(api):
    client, _ = api
    payload = account_payload(latitude=91)
    assert client.post("/api/auth/signup", json=payload).status_code == 422


def test_health_checks_postgresql(api):
    client, _ = api
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_remote_mcp_host_and_origin_allowlist(monkeypatch):
    monkeypatch.setenv("MCP_PUBLIC_HOST", "twiggy-test.example.org")
    ids = set()
    try:
        with TestClient(app) as client:
            token, _ = signup(client, ids)
            headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream",
                       "Host": "twiggy-test.example.org", "Origin": "https://twiggy-test.example.org"}
            payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "test", "version": "1"}}}
            response = client.post("/mcp", headers=headers, json=payload)
            assert response.status_code == 200 and "serverInfo" in response.text
            foreign = client.post("/mcp", headers={**headers, "Host": "untrusted.example.org"}, json=payload)
            assert foreign.status_code in (400, 403, 421)
            blocked = client.post("/mcp", headers={**headers, "Origin": "https://untrusted.example.org"}, json=payload)
            assert blocked.status_code in (400, 403, 421)
    finally:
        if ids:
            with SessionLocal.begin() as session:
                session.execute(delete(User).where(User.id.in_(ids)))


def test_milk_alias_and_unsupported_allergies(api):
    client, ids = api
    token, user_id = signup(client, ids, account_payload(allergens=[" Milk ", "soy"]))
    headers = {"Authorization": f"Bearer {token}"}

    def allergies():
        return client.get("/api/profile", headers=headers).json()["allergens"]

    assert allergies() == ["dairy", "soy"]
    for values in (["milk", "unknown"], ["milk", "dairy"]):
        rejected = client.patch("/api/profile", headers=headers, json={"allergens": values})
        assert rejected.status_code == 422
        assert allergies() == ["dairy", "soy"]

    with SessionLocal.begin() as db:
        db.get(User, user_id).allergens = ["Milk", "Tree nuts", "Legacy value"]
    assert allergies() == ["dairy", "tree_nut", "Legacy value"]
    assert client.patch("/api/profile", headers=headers, json={"city": "Pune"}).status_code == 422
    assert allergies() == ["dairy", "tree_nut", "Legacy value"]
    result = client.patch("/api/profile", headers=headers, json={"allergens": ["milk", "tree_nut"]})
    assert result.status_code == 200
    assert allergies() == ["dairy", "tree_nut"]
