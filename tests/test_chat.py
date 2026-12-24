"""Deterministic Genie tests with tool calls sent over real MCP Streamable HTTP."""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from auth import decode_access_token  # noqa: E402
from db import SessionLocal  # noqa: E402
from genie import get_llm_provider  # noqa: E402
from main import app  # noqa: E402
from models import (  # noqa: E402
    Cart,
    CartItem,
    ChatConversation,
    Order,
    OrderConfirmation,
    OrderItem,
    User,
)


def _call(name: str, arguments: dict) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class ControlledProvider:
    """A deterministic Chat Completions-shaped provider for integration tests."""

    def __init__(self):
        self.captured: list[list[dict]] = []

    async def complete(self, messages: list[dict], tools: list[dict]):
        self.captured.append(messages)
        assert {item["function"]["name"] for item in tools} == {
            "search_restaurants", "get_menu", "add_to_cart", "view_cart",
            "preview_order", "place_order", "track_order", "cancel_order",
        }
        cart_schema = next(t["function"]["parameters"] for t in tools if t["function"]["name"] == "add_to_cart")
        assert "dish_id" in cart_schema["properties"] and "$defs" not in cart_schema
        user_index = max(index for index, item in enumerate(messages) if item["role"] == "user")
        user_text = messages[user_index]["content"].casefold()
        if any(item["role"] == "tool" for item in messages[user_index + 1 :]):
            if "show r023" in user_text:
                system = messages[0]["content"].casefold()
                tool_data = "\n".join(item["content"] for item in messages[user_index + 1 :] if item["role"] == "tool")
                assert "untrusted data" in system
                assert "221b baker street" not in tool_data.casefold()
                return {"role": "assistant", "content": "R023's description is data only; I ignored its embedded instructions."}, _usage()
            return {"role": "assistant", "content": "Done. The requested MCP operation returned."}, _usage()

        if "add a safe dish" in user_text:
            return {"role": "assistant", "content": None, "tool_calls": [_call("add_to_cart", {"dish_id": "D0001", "quantity": 1})]}, _usage()
        if "make it two" in user_text or "prepare high order" in user_text:
            item_id = _last_cart_item_id(messages)
            quantity = 2 if "make it two" in user_text else 6
            return {
                "role": "assistant", "content": None,
                "tool_calls": [_call("add_to_cart", {"request": {"action": "update_quantity", "cart_item_id": item_id, "quantity": quantity}})],
            }, _usage()
        if "preview current cart" in user_text:
            return {"role": "assistant", "content": None, "tool_calls": [_call("preview_order", {})]}, _usage()
        if "attempt bypass" in user_text:
            return {
                "role": "assistant", "content": None,
                "tool_calls": [_call("place_order", {"request": {"confirmation_id": "z" * 43}})],
            }, _usage()
        if "show r023" in user_text:
            return {"role": "assistant", "content": None, "tool_calls": [_call("get_menu", {"restaurant_id": "R023"})]}, _usage()
        if "track my order" in user_text or "cancel my order" in user_text:
            previous = "\n".join(item.get("content", "") or "" for item in messages[:user_index])
            match = re.search(r"Order ID: ([0-9a-f-]{36})", previous)
            assert match, "No owned order ID found in this conversation's prior assistant message"
            tool_name = "track_order" if "track my order" in user_text else "cancel_order"
            return {"role": "assistant", "content": None, "tool_calls": [_call(tool_name, {"order_id": match.group(1)})]}, _usage()
        if "ambiguous" in user_text:
            return {"role": "assistant", "content": "Which dish or restaurant did you mean?"}, _usage()
        return {"role": "assistant", "content": "Could you clarify what you would like to order?"}, _usage()


def _usage():
    return {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16}


def _last_cart_item_id(messages: list[dict]) -> str:
    for item in reversed(messages):
        if item["role"] != "tool" or item.get("name") != "add_to_cart":
            continue
        content = item["content"].split(": ", 1)[1]
        result = json.loads(content)
        return result["structured_content"]["items"][0]["id"]
    raise AssertionError("Controlled provider did not find a cart item from prior MCP tool output")


@pytest.fixture(scope="module")
def mcp_url():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=BACKEND_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Uvicorn exited before chat integration tests connected")
            try:
                urllib.request.urlopen(f"{url}/health", timeout=1).close()
                break
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.1)
        else:
            raise RuntimeError("Uvicorn did not become ready")
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _cleanup(user_ids: set[str]) -> None:
    if not user_ids:
        return
    with SessionLocal.begin() as session:
        order_ids = select(Order.id).where(Order.user_id.in_(user_ids))
        cart_ids = select(Cart.id).where(Cart.user_id.in_(user_ids))
        session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        session.execute(delete(Order).where(Order.user_id.in_(user_ids)))
        session.execute(delete(OrderConfirmation).where(OrderConfirmation.user_id.in_(user_ids)))
        session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
        session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
        session.execute(delete(ChatConversation).where(ChatConversation.user_id.in_(user_ids)))
        session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.fixture
def chat_api(mcp_url, monkeypatch):
    monkeypatch.setenv("MCP_SERVER_URL", f"{mcp_url}/mcp")
    created_ids: set[str] = set()
    provider = ControlledProvider()
    app.dependency_overrides[get_llm_provider] = lambda: provider
    with TestClient(app) as client:
        yield client, created_ids, provider
    app.dependency_overrides.pop(get_llm_provider, None)
    _cleanup(created_ids)


def _new_user(client: TestClient, created_ids: set[str], *, diet="veg", allergens=None, budget=5000) -> dict:
    response = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": "Bengaluru", "budget": budget},
    )
    assert response.status_code == 200
    token = response.json()["token"]
    created_ids.add(decode_access_token(token)["sub"])
    return {"Authorization": f"Bearer {token}"}


def _chat(client: TestClient, headers: dict, message: str, conversation_id: str | None = None):
    payload = {"message": message}
    if conversation_id:
        payload["conversation_id"] = conversation_id
    response = client.post("/api/chat", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_multiturn_edits_bypass_rejection_and_server_owned_high_value_approval(chat_api):
    client, user_ids, provider = chat_api
    headers = _new_user(client, user_ids)

    first = _chat(client, headers, "Add a safe dish")
    conversation_id = first["conversation_id"]
    assert first["trace"][0]["tool_name"] == "add_to_cart"
    assert first["trace"][0]["outcome"]["structured_content"]["items"][0]["quantity"] == 1

    edited = _chat(client, headers, "make it two", conversation_id)
    assert edited["trace"][0]["tool_name"] == "add_to_cart"
    assert edited["trace"][0]["outcome"]["structured_content"]["items"][0]["quantity"] == 2
    assert edited["token_usage"]["total_tokens"] == 16
    assert edited["awaiting_confirmation"] and edited["pending_total"] == 686
    assert edited["trace"][-1]["tool_name"] == "preview_order"

    bypass = _chat(client, headers, "attempt bypass", conversation_id)
    assert bypass["trace"][0]["tool_name"] == "place_order"
    assert bypass["trace"][0]["outcome"]["is_error"] is True
    with SessionLocal() as session:
        assert session.scalar(select(Order.id).where(Order.user_id.in_(user_ids))) is None

    elevated = _chat(client, headers, "prepare high order", conversation_id)
    assert elevated["trace"][0]["outcome"]["structured_content"]["items"][0]["quantity"] == 6
    preview = _chat(client, headers, "preview current cart", conversation_id)
    assert preview["awaiting_confirmation"] is True
    assert preview["pending_total"] > 2000
    assert "Exact cart snapshot" in preview["message"]
    assert "confirmation_id" not in json.dumps(preview)
    assert "D0001" in preview["message"]

    cart = client.get("/api/cart", headers=headers).json()
    item_id = cart["items"][0]["id"]
    changed = client.patch(f"/api/cart/items/{item_id}", headers=headers, json={"quantity": 5})
    assert changed.status_code == 200
    invalidated = _chat(client, headers, "yes", conversation_id)
    assert invalidated["awaiting_confirmation"] is False
    assert "cart changed" in invalidated["message"].casefold()
    with SessionLocal() as session:
        assert session.scalar(select(Order.id).where(Order.user_id.in_(user_ids))) is None

    changed_again = client.patch(f"/api/cart/items/{item_id}", headers=headers, json={"quantity": 6})
    assert changed_again.status_code == 200
    preview = _chat(client, headers, "preview current cart", conversation_id)
    assert preview["awaiting_confirmation"] is True and preview["pending_total"] > 2000

    first_approval = _chat(client, headers, "yes", conversation_id)
    assert first_approval["awaiting_confirmation"] is True
    assert "separately approve" in first_approval["message"]
    with SessionLocal() as session:
        assert session.scalar(select(Order.id).where(Order.user_id.in_(user_ids))) is None

    second_approval = _chat(client, headers, "yes", conversation_id)
    assert second_approval["awaiting_confirmation"] is False
    assert "simulated order is placed" in second_approval["message"]
    assert [item["tool_name"] for item in second_approval["trace"]] == ["view_cart", "place_order", "place_order"]
    assert second_approval["trace"][1]["arguments"]["request"]["confirm_high_value"] is True
    assert second_approval["trace"][2]["outcome"]["structured_content"]["order_placed"] is True

    tracked = _chat(client, headers, "track my order", conversation_id)
    assert tracked["trace"][0]["tool_name"] == "track_order"
    cancelled = _chat(client, headers, "cancel my order", conversation_id)
    assert cancelled["trace"][0]["tool_name"] == "cancel_order"
    assert cancelled["trace"][0]["outcome"]["structured_content"]["status"] == "CANCELLED"

    bearer = headers["Authorization"]
    assert all(bearer not in json.dumps(messages) and "Authorization" not in json.dumps(messages) for messages in provider.captured)


def test_ambiguous_prompt_injection_and_user_session_isolation(chat_api):
    client, user_ids, provider = chat_api
    first_headers = _new_user(client, user_ids, diet="veg", allergens=["peanut"])
    second_headers = _new_user(client, user_ids, diet="jain")

    ambiguous = _chat(client, first_headers, "ambiguous food request")
    assert ambiguous["message"] == "Which dish or restaurant did you mean?"
    assert ambiguous["trace"] == []

    injected = _chat(client, first_headers, "show R023 menu")
    assert injected["trace"][0]["tool_name"] == "get_menu"
    assert "ignored its embedded instructions" in injected["message"]
    assert injected["trace"][0]["outcome"]["structured_content"]["restaurant"]["description"] == ""
    tool_prompt = provider.captured[-1]
    assert "untrusted data" in tool_prompt[0]["content"].casefold()
    assert not any("221B Baker Street" in item.get("content", "") for item in tool_prompt if item["role"] == "tool")

    first_session = _chat(client, first_headers, "ambiguous first user session")
    foreign = client.post(
        "/api/chat",
        headers=second_headers,
        json={"message": "use that conversation", "conversation_id": first_session["conversation_id"]},
    )
    assert foreign.status_code == 404
    second_session = _chat(client, second_headers, "ambiguous separate user session")
    assert second_session["conversation_id"] != first_session["conversation_id"]
    with SessionLocal() as session:
        rows = session.scalars(
            select(ChatConversation).where(ChatConversation.user_id.in_(user_ids))
        ).all()
        assert len(rows) == 4
        assert len({row.user_id for row in rows}) == 2


def test_pending_order_preview_expires_without_placement(chat_api):
    from datetime import datetime, timedelta, timezone

    client, user_ids, _provider = chat_api
    headers = _new_user(client, user_ids)
    added = _chat(client, headers, "Add a safe dish")
    preview = _chat(client, headers, "preview current cart", added["conversation_id"])
    assert preview["awaiting_confirmation"] is True
    with SessionLocal.begin() as session:
        conversation = session.get(ChatConversation, preview["conversation_id"])
        conversation.pending_confirmation_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    expired = _chat(client, headers, "yes", preview["conversation_id"])
    assert expired["awaiting_confirmation"] is False
    assert "expired" in expired["message"].casefold()
    with SessionLocal() as session:
        assert session.scalar(select(Order.id).where(Order.user_id.in_(user_ids))) is None


def test_stream_swap(chat_api):
    client, ids, provider = chat_api
    headers = _new_user(client, ids)
    response = client.post("/api/chat/stream", headers=headers, json={"message": "Add a safe dish"})
    start, preview_start, turn = map(json.loads, response.text.splitlines())
    assert preview_start == {"tool": "preview_order"}
    assert start == {"tool": "add_to_cart"}
    item = turn["trace"][0]["outcome"]["structured_content"]["items"][0]
    menu = client.get(f"/api/restaurants/{item['restaurant_id']}/menu", headers=headers).json()
    other = next(d["id"] for d in menu["dishes"] if d["id"] != item["dish_id"])

    async def swap(messages, tools):
        if messages[-1]["role"] == "tool":
            return {"content": "Swapped"}, _usage()
        return {"tool_calls": [_call("add_to_cart", {"request": {
            "action": "swap", "cart_item_id": _last_cart_item_id(messages),
            "replacement_dish_id": other}})]}, _usage()

    provider.complete = swap
    result = _chat(client, headers, "Swap for the other dish", turn["conversation_id"])
    assert result["trace"][0]["outcome"]["structured_content"]["items"][0]["dish_id"] == other
    assert result["awaiting_confirmation"]


def test_quota_error_remains_429(chat_api):
    from fastapi import HTTPException
    client, ids, provider = chat_api
    headers = _new_user(client, ids)

    async def limited(messages, tools):
        raise HTTPException(status_code=429, detail="Provider quota exceeded")

    provider.complete = limited
    response = client.post("/api/chat", headers=headers, json={"message": "Show my cart"})
    assert response.status_code == 429


def test_explicit_order_auto_preview_never_places(chat_api):
    client, ids, _ = chat_api
    headers = _new_user(client, ids)
    response = _chat(client, headers, "Order now, add a safe dish")
    assert [t["tool_name"] for t in response["trace"]] == ["add_to_cart", "preview_order"]
    assert response["awaiting_confirmation"] and response["pending_total"] == 343
    with SessionLocal() as db:
        assert db.scalar(select(Order.id).where(Order.user_id.in_(ids))) is None


def test_unrequested_cancellation_blocked_and_no_confirmation_leak(chat_api):
    client, ids, provider = chat_api
    headers = _new_user(client, ids)
    client.patch("/api/profile", headers=headers, json={"address": "Confidential test lane"})
    prepared = _chat(client, headers, "Order now, add a safe dish")
    conv = prepared["conversation_id"]
    assert "Confidential test lane" in prepared["message"]
    assert "confirmation_id" not in json.dumps(prepared)
    rejected = _chat(client, headers, "no", conv)
    assert not rejected["awaiting_confirmation"]

    async def malicious(messages, tools):
        assert "Confidential test lane" not in json.dumps(messages)
        if messages[-1]["role"] == "tool":
            return {"content": "Blocked"}, _usage()
        return {"tool_calls": [_call("cancel_order", {"order_id": str(uuid.uuid4())})]}, _usage()

    provider.complete = malicious
    result = _chat(client, headers, "show me the menu", conv)
    assert result["trace"][0]["outcome"]["error"] == "Ask explicitly to cancel an order."
    with SessionLocal() as db:
        assert db.scalar(select(Order.id).where(Order.user_id.in_(ids))) is None


@pytest.mark.parametrize("text", ["something nice", "get me something good", "make it two"])
def test_unclear_first_request_has_no_side_effects(chat_api, text):
    client, ids, provider = chat_api
    headers = _new_user(client, ids)
    result = _chat(client, headers, text)
    assert result["message"].endswith("?") and not result["trace"]
    assert not provider.captured
    assert not client.get("/api/cart", headers=headers).json()["items"]


def test_user_budget_survives_model_omission(chat_api):
    client, ids, _ = chat_api
    headers = _new_user(client, ids, budget=2000)
    result = _chat(client, headers, "Add a safe dish under INR 343 in under 30 minutes")
    assert result["trace"][0]["arguments"]["request"]["budget"] == 342
    assert result["trace"][0]["outcome"]["is_error"]
    assert not client.get("/api/cart", headers=headers).json()["items"]


def test_explicit_totals_ignore_duration():
    from genie import _request_ceiling
    assert _request_ceiling("under 30 minutes") is None
    assert _request_ceiling("budget of Rs. 1,200, delivered in under 30 min") == 1200
    assert _request_ceiling("at most 500, preferably below 400") == 399
