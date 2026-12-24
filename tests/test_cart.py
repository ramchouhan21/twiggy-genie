"""PostgreSQL-backed authenticated cart integration tests."""

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from auth import decode_access_token  # noqa: E402
from db import SessionLocal  # noqa: E402
from main import app  # noqa: E402
from models import Cart, User  # noqa: E402


@pytest.fixture
def api():
    created_ids: set[str] = set()
    with TestClient(app) as client:
        yield client, created_ids
    if created_ids:
        with SessionLocal.begin() as session:
            session.execute(delete(Cart).where(Cart.user_id.in_(created_ids)))
            session.execute(delete(User).where(User.id.in_(created_ids)))


def new_user(client: TestClient, created_ids: set[str], *, diet="veg", allergens=None, city="Bengaluru", budget=2000):
    response = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    created_ids.add(decode_access_token(token)["sub"])
    return {"Authorization": f"Bearer {token}"}


def add_item(client: TestClient, headers: dict, dish_id="D0001", quantity=1, **extra):
    return client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish_id, "quantity": quantity, **extra},
    )


def test_server_prices_totals_and_make_it_two_quantity_edit(api):
    client, created_ids = api
    headers = new_user(client, created_ids, budget=2000)
    first = add_item(client, headers, "D0001")
    assert first.status_code == 201
    item_id = first.json()["items"][0]["id"]
    assert first.json()["subtotal"] == 343
    assert first.json()["items"][0]["unit_price"] == 343

    updated = client.patch(f"/api/cart/items/{item_id}", headers=headers, json={"quantity": 2})
    assert updated.status_code == 200
    assert updated.json()["items"][0]["quantity"] == 2
    assert updated.json()["items"][0]["line_total"] == 686
    assert updated.json()["subtotal"] == 686

    merged = add_item(client, headers, "D0001", quantity=1)
    assert merged.status_code == 201
    assert merged.json()["items"][0]["quantity"] == 3
    assert merged.json()["subtotal"] == 1029


def test_invalid_dish_and_client_supplied_prices_are_rejected(api):
    client, created_ids = api
    headers = new_user(client, created_ids)
    assert add_item(client, headers, "D9999").status_code == 404
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1, "price": 1}
    ).status_code == 422
    assert add_item(client, headers, "D0001", quantity=0).status_code == 422


def test_diet_allergen_city_closed_and_budget_are_enforced(api):
    client, created_ids = api
    veg = new_user(client, created_ids, diet="veg", allergens=["peanuts"], budget=300)
    assert add_item(client, veg, "D0002").status_code == 409  # non-veg
    assert add_item(client, veg, "D0010").status_code == 409  # peanut allergen
    assert add_item(client, veg, "D0027").status_code == 409  # Mumbai, not profile city
    assert add_item(client, veg, "D0301").status_code == 409  # closed restaurant
    assert add_item(client, veg, "D0001").status_code == 409  # actual price ₹343 > budget ₹300
    cart = client.get("/api/cart", headers=veg)
    assert cart.status_code == 200
    assert cart.json()["items"] == []


def test_atomic_swap_validates_replacement_before_changing_old_item(api):
    client, created_ids = api
    headers = new_user(client, created_ids, budget=1000)
    added = add_item(client, headers, "D0001")
    item_id = added.json()["items"][0]["id"]

    invalid = client.post(
        f"/api/cart/items/{item_id}/swap",
        headers=headers,
        json={"replacement_dish_id": "D0002"},
    )
    assert invalid.status_code == 409
    assert client.get("/api/cart", headers=headers).json()["items"][0]["dish_id"] == "D0001"

    missing = client.post(
        f"/api/cart/items/{item_id}/swap",
        headers=headers,
        json={"replacement_dish_id": "D9999"},
    )
    assert missing.status_code == 404
    assert client.get("/api/cart", headers=headers).json()["items"][0]["dish_id"] == "D0001"

    swapped = client.post(
        f"/api/cart/items/{item_id}/swap",
        headers=headers,
        json={"replacement_dish_id": "D0003"},
    )
    assert swapped.status_code == 200
    assert swapped.json()["items"][0]["dish_id"] == "D0003"
    assert swapped.json()["subtotal"] == 343


def test_swap_and_update_enforce_budget_without_losing_old_item(api):
    client, created_ids = api
    headers = new_user(client, created_ids, budget=300)
    added = add_item(client, headers, "D0010")  # ₹228
    item_id = added.json()["items"][0]["id"]
    assert added.status_code == 201
    assert client.patch(f"/api/cart/items/{item_id}", headers=headers, json={"quantity": 2}).status_code == 409
    swap = client.post(
        f"/api/cart/items/{item_id}/swap",
        headers=headers,
        json={"replacement_dish_id": "D0001"},
    )
    assert swap.status_code == 409
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["dish_id"] == "D0010"
    assert cart["subtotal"] == 228


def test_request_budget_can_only_tighten_and_is_persisted(api):
    client, created_ids = api
    headers = new_user(client, created_ids, budget=1000)
    response = add_item(client, headers, "D0010", budget=300)
    assert response.status_code == 201
    assert response.json()["budget_limit"] == 300
    assert client.patch(
        f"/api/cart/items/{response.json()['items'][0]['id']}",
        headers=headers,
        json={"quantity": 2},
    ).status_code == 409
    assert add_item(client, headers, "D0001", budget=900).status_code == 409
    assert client.get("/api/cart", headers=headers).json()["request_budget_cap"] == 300


def test_profile_changes_are_reported_and_invalid_items_can_be_removed(api):
    client, created_ids = api
    headers = new_user(client, created_ids, diet="nonveg", budget=1000)
    added = add_item(client, headers, "D0002")
    item_id = added.json()["items"][0]["id"]
    profile = client.patch("/api/profile", headers=headers, json={"diet": "veg"})
    assert profile.status_code == 200

    cart = client.get("/api/cart", headers=headers)
    assert cart.status_code == 200
    assert cart.json()["items"][0]["eligible"] is False
    assert "diet_restriction" in cart.json()["items"][0]["ineligibility_reasons"]
    assert add_item(client, headers, "D0001").status_code == 409

    removed = client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["items"] == []


def test_cart_ownership_isolated_between_users(api):
    client, created_ids = api
    first = new_user(client, created_ids)
    second = new_user(client, created_ids)
    added = add_item(client, first, "D0001")
    item_id = added.json()["items"][0]["id"]

    second_cart = client.get("/api/cart", headers=second)
    assert second_cart.status_code == 200
    assert second_cart.json()["items"] == []
    assert client.patch(f"/api/cart/items/{item_id}", headers=second, json={"quantity": 2}).status_code == 404
    assert client.delete(f"/api/cart/items/{item_id}", headers=second).status_code == 404
    assert client.get("/api/cart", headers=first).json()["subtotal"] == 343
