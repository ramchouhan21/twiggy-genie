"""PostgreSQL-backed preview, confirmation, placement, and tracking tests."""

import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from auth import decode_access_token  # noqa: E402
from db import SessionLocal  # noqa: E402
from main import app  # noqa: E402
from models import Cart, CartItem, Order, OrderConfirmation, OrderItem, User  # noqa: E402
import orders as orders_module  # noqa: E402


@pytest.fixture
def api():
    user_ids: set[str] = set()
    with TestClient(app) as client:
        yield client, user_ids
    if user_ids:
        with SessionLocal.begin() as session:
            order_ids = select(Order.id).where(Order.user_id.in_(user_ids))
            cart_ids = select(Cart.id).where(Cart.user_id.in_(user_ids))
            session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
            session.execute(delete(Order).where(Order.user_id.in_(user_ids)))
            session.execute(delete(OrderConfirmation).where(OrderConfirmation.user_id.in_(user_ids)))
            session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
            session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
            session.execute(delete(User).where(User.id.in_(user_ids)))


def user_headers(client: TestClient, user_ids: set[str], *, diet="veg", allergens=None, budget=3000):
    response = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": "Bengaluru", "budget": budget},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    user_ids.add(decode_access_token(token)["sub"])
    return {"Authorization": f"Bearer {token}"}


def make_cart(client: TestClient, headers: dict, dish_id="D0001", quantity=1):
    response = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": quantity}
    )
    assert response.status_code == 201, response.text
    return response


def preview(client: TestClient, headers: dict):
    response = client.post("/api/orders/preview", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def place(client: TestClient, headers: dict, confirmation_id: str):
    return client.post(
        "/api/orders/place", headers=headers, json={"confirmation_id": confirmation_id}
    )


def test_preview_returns_secure_expiring_snapshot_bound_to_cart(api):
    client, user_ids = api
    headers = user_headers(client, user_ids)
    make_cart(client, headers, quantity=2)
    data = preview(client, headers)
    assert len(data["confirmation_id"]) >= 40
    assert data["snapshot"]["total"] == 686
    assert data["snapshot"]["cart_version"] == 1
    assert data["snapshot"]["items"][0]["dish_id"] == "D0001"
    expires = datetime.fromisoformat(data["expires_at"])
    assert datetime.now(timezone.utc) < expires <= datetime.now(timezone.utc) + timedelta(minutes=5, seconds=1)
    assert place(client, headers, data["confirmation_id"]).status_code == 201


def test_missing_invalid_expired_and_cross_user_confirmation_ids(api):
    client, user_ids = api
    first = user_headers(client, user_ids)
    second = user_headers(client, user_ids)
    make_cart(client, first)

    assert client.post("/api/orders/place", headers=first, json={}).status_code == 422
    assert place(client, first, "x" * 40).status_code == 404
    confirmation_id = preview(client, first)["confirmation_id"]
    assert place(client, second, confirmation_id).status_code == 404

    with SessionLocal.begin() as session:
        confirmation = session.get(OrderConfirmation, confirmation_id)
        confirmation.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert place(client, first, confirmation_id).status_code == 410


def test_changed_cart_and_new_allergen_trap_invalidate_confirmation(api):
    client, user_ids = api
    headers = user_headers(client, user_ids)
    make_cart(client, headers)
    confirmation_id = preview(client, headers)["confirmation_id"]
    make_cart(client, headers, "D0003")
    assert place(client, headers, confirmation_id).status_code == 409

    allergy_user = user_headers(client, user_ids)
    make_cart(client, allergy_user, "D0010")
    allergy_confirmation = preview(client, allergy_user)["confirmation_id"]
    profile_update = client.patch("/api/profile", headers=allergy_user, json={"allergens": ["peanuts"]})
    assert profile_update.status_code == 200
    rejected = place(client, allergy_user, allergy_confirmation)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["ineligible_items"][0]["reasons"] == ["allergen:peanut"]


def test_high_value_order_needs_second_explicit_confirmation_and_is_single_use(api):
    client, user_ids = api
    headers = user_headers(client, user_ids, budget=3000)
    make_cart(client, headers, quantity=6)  # 6 * ₹343 = ₹2,058
    preview_data = preview(client, headers)
    confirmation_id = preview_data["confirmation_id"]
    assert preview_data["snapshot"]["requires_additional_confirmation"] is True
    assert place(client, headers, confirmation_id).status_code == 409

    second_confirmation = client.post(
        "/api/orders/confirm-high-value",
        headers=headers,
        json={"confirmation_id": confirmation_id, "confirm": True},
    )
    assert second_confirmation.status_code == 200
    placed = place(client, headers, confirmation_id)
    assert placed.status_code == 201
    order_id = placed.json()["order_id"]
    assert placed.json()["status"] == "PLACED"
    assert place(client, headers, confirmation_id).status_code == 409
    with SessionLocal() as session:
        order = session.get(Order, order_id)
        assert order.total == 2058
        assert len(order.items) == 1
        assert order.items[0].quantity == 6
    cart = client.get("/api/cart", headers=headers)
    assert cart.status_code == 200 and cart.json()["items"] == []


def test_concurrent_duplicate_placement_creates_exactly_one_order(api):
    client, user_ids = api
    headers = user_headers(client, user_ids)
    make_cart(client, headers)
    confirmation_id = preview(client, headers)["confirmation_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: place(client, headers, confirmation_id), range(2)))
    assert sorted(response.status_code for response in responses) == [201, 409]
    with SessionLocal() as session:
        count = session.scalar(
            select(func.count()).select_from(Order).where(Order.user_id == next(iter(user_ids)))
        )
        assert count == 1


def test_tracking_reconciles_automatically_and_cancellation_is_terminal(api, monkeypatch):
    client, user_ids = api
    base = datetime(2032, 4, 5, 12, 0, tzinfo=timezone.utc)
    clock = [base]
    monkeypatch.setattr(orders_module, "utc_now", lambda: clock[0])
    monkeypatch.setattr(
        orders_module,
        "STATUS_TIMELINE_SECONDS",
        {"ACCEPTED": 10, "PREPARING": 20, "OUT_FOR_DELIVERY": 30, "DELIVERED": 40},
    )
    owner = user_headers(client, user_ids)
    other = user_headers(client, user_ids)
    make_cart(client, owner)
    placed = place(client, owner, preview(client, owner)["confirmation_id"])
    order_id = placed.json()["order_id"]
    assert client.get("/api/orders").status_code == 401
    assert client.get("/api/orders", headers=other).json() == {"orders": []}
    history = client.get("/api/orders", headers=owner).json()["orders"]
    assert [row["order_id"] for row in history] == [order_id]
    assert history[0]["items"] and history[0]["total"] > 0
    assert client.get(f"/api/orders/{order_id}/tracking", headers=other).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=other).status_code == 404

    tracked = client.get(f"/api/orders/{order_id}/tracking", headers=owner)
    assert tracked.status_code == 200 and tracked.json()["status"] == "PLACED"
    clock[0] = base + timedelta(seconds=10)
    advanced = client.get(f"/api/orders/{order_id}/tracking", headers=owner)
    assert advanced.status_code == 200 and advanced.json()["status"] == "ACCEPTED"
    assert datetime.fromisoformat(advanced.json()["timestamps"]["accepted"]) == base + timedelta(seconds=10)
    clock[0] += timedelta(seconds=5)
    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=owner)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["timestamps"]["cancelled"] is not None
    clock[0] = base + timedelta(seconds=100)
    assert client.get(f"/api/orders/{order_id}/tracking", headers=owner).json()["status"] == "CANCELLED"


def test_tracking_automatically_progresses_all_statuses_and_cancellation_reconciles(api, monkeypatch):
    client, user_ids = api
    base = datetime(2032, 4, 5, 12, 0, tzinfo=timezone.utc)
    clock = [base]
    monkeypatch.setattr(orders_module, "utc_now", lambda: clock[0])
    monkeypatch.setattr(
        orders_module,
        "STATUS_TIMELINE_SECONDS",
        {"ACCEPTED": 10, "PREPARING": 20, "OUT_FOR_DELIVERY": 30, "DELIVERED": 40},
    )
    headers = user_headers(client, user_ids)
    make_cart(client, headers)
    order_id = place(client, headers, preview(client, headers)["confirmation_id"]).json()["order_id"]
    statuses = []
    for seconds, expected in ((9, "PLACED"), (10, "ACCEPTED"), (20, "PREPARING"), (30, "OUT_FOR_DELIVERY"), (40, "DELIVERED")):
        clock[0] = base + timedelta(seconds=seconds)
        response = client.get(f"/api/orders/{order_id}/tracking", headers=headers)
        assert response.status_code == 200
        statuses.append(response.json()["status"])
        assert response.json()["status"] == expected
    assert statuses == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert client.post(f"/api/orders/{order_id}/cancel", headers=headers).status_code == 409
    delivered = client.get(f"/api/orders/{order_id}/tracking", headers=headers)
    stamps = delivered.json()["timestamps"]
    ordered = [stamps[key] for key in ("placed", "accepted", "preparing", "out_for_delivery", "delivered")]
    assert all(value is not None for value in ordered)
    assert ordered == sorted(ordered)

    headers2 = user_headers(client, user_ids)
    order2_base = base + timedelta(seconds=100)
    clock[0] = order2_base
    make_cart(client, headers2)
    order2 = place(client, headers2, preview(client, headers2)["confirmation_id"]).json()["order_id"]
    clock[0] = order2_base + timedelta(seconds=25)
    denied = client.post(f"/api/orders/{order2}/cancel", headers=headers2)
    assert denied.status_code == 409
    assert client.get(f"/api/orders/{order2}/tracking", headers=headers2).json()["status"] == "PREPARING"


def test_confirmation_cannot_be_placed_after_profile_budget_changes(api):
    client, user_ids = api
    headers = user_headers(client, user_ids, budget=1000)
    make_cart(client, headers, quantity=2)
    confirmation_id = preview(client, headers)["confirmation_id"]
    changed = client.patch("/api/profile", headers=headers, json={"default_budget": 500})
    assert changed.status_code == 200
    assert place(client, headers, confirmation_id).status_code == 409


def test_address_change_invalidates_preview(api):
    client, ids = api
    headers = user_headers(client, ids)
    make_cart(client, headers)
    assert client.patch("/api/profile", headers=headers, json={"address": "First road"}).status_code == 200
    old = preview(client, headers)
    assert old["snapshot"]["profile"]["address"] == "First road"
    assert client.patch("/api/profile", headers=headers, json={"address": "Other road"}).status_code == 200
    assert place(client, headers, old["confirmation_id"]).status_code == 409
