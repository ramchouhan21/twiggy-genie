"""Real Streamable HTTP MCP client tests against the running ASGI endpoint."""

import asyncio
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import httpx2
import pytest
from mcp import Client
from sqlalchemy import delete, select

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from auth import decode_access_token  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import Cart, CartItem, Order, OrderConfirmation, OrderItem, User  # noqa: E402


class BearerAuth(httpx2.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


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
                raise RuntimeError("Uvicorn exited before the MCP HTTP test connected")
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


def _eval_token(url: str, *, diet="veg", allergens=None, budget=5000) -> str:
    request = urllib.request.Request(
        f"{url}/api/eval/token",
        data=(
            '{"diet":"' + diet + '","allergens":' + __import__("json").dumps(allergens or [])
            + ',"city":"Bengaluru","budget":' + str(budget) + '}'
        ).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return __import__("json").loads(response.read())["token"]


def _created_user_ids(tokens: list[str]) -> set[str]:
    return {decode_access_token(token)["sub"] for token in tokens}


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
        session.execute(delete(User).where(User.id.in_(user_ids)))


def test_streamable_http_tools_auth_isolation_and_order_flow(mcp_url):
    tokens = [
        _eval_token(mcp_url, diet="veg", allergens=["peanuts"]),
        _eval_token(mcp_url, diet="jain", budget=5000),
    ]
    user_ids = _created_user_ids(tokens)
    try:
        async def exercise():
            async with httpx2.AsyncClient() as raw:
                missing = await raw.get(f"{mcp_url}/mcp")
                invalid = await raw.get(f"{mcp_url}/mcp", headers={"Authorization": "Bearer invalid"})
                assert missing.status_code == 401
                assert invalid.status_code == 401

            async with Client(f"{mcp_url}/mcp", auth=BearerAuth(tokens[0])) as first:
                assert first.protocol_version
                listed = await first.list_tools()
                names = {tool.name for tool in listed.tools}
                assert names == {
                    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
                    "preview_order", "place_order", "track_order", "cancel_order",
                }
                assert all(tool.input_schema.get("type") == "object" for tool in listed.tools)
                assert all(tool.output_schema for tool in listed.tools)

                menu = await first.call_tool("get_menu", {"restaurant_id": "R001"})
                assert not menu.is_error
                assert menu.structured_content["restaurant"]["id"] == "R001"

                add = await first.call_tool("add_to_cart", {"request": {"dish_id": "D0001", "quantity": 1}})
                assert not add.is_error
                item = add.structured_content["items"][0]
                assert item["dish_id"] == "D0001" and item["unit_price"] > 0
                safe_cart_item = item["id"]

                allergy = await first.call_tool(
                    "add_to_cart", {"request": {"dish_id": "D0010", "quantity": 1}}
                )
                assert allergy.is_error

                missing_confirmation = await first.call_tool("place_order", {"request": {}})
                assert missing_confirmation.is_error
                invalid_confirmation = await first.call_tool(
                    "place_order", {"request": {"confirmation_id": "x" * 43}}
                )
                assert invalid_confirmation.is_error
                preview = await first.call_tool("preview_order", {})
                confirmation_id = preview.structured_content["confirmation_id"]
                placed = await first.call_tool(
                    "place_order", {"request": {"confirmation_id": confirmation_id}}
                )
                assert not placed.is_error and placed.structured_content["order_placed"] is True
                order_id = placed.structured_content["order_id"]
                tracking = await first.call_tool("track_order", {"order_id": order_id})
                assert not tracking.is_error and tracking.structured_content["order_id"] == order_id
                cancelled = await first.call_tool("cancel_order", {"order_id": order_id})
                assert not cancelled.is_error and cancelled.structured_content["status"] == "CANCELLED"
                reused = await first.call_tool(
                    "place_order", {"request": {"confirmation_id": confirmation_id}}
                )
                assert reused.is_error

                cart_action = await first.call_tool(
                    "add_to_cart", {"request": {"dish_id": "D0001", "quantity": 1}}
                )
                action_item_id = cart_action.structured_content["items"][0]["id"]
                updated = await first.call_tool(
                    "add_to_cart", {"request": {"action": "update_quantity", "cart_item_id": action_item_id, "quantity": 2}}
                )
                assert not updated.is_error and updated.structured_content["items"][0]["quantity"] == 2
                swapped = await first.call_tool(
                    "add_to_cart", {"request": {"action": "swap", "cart_item_id": action_item_id, "replacement_dish_id": "D0003"}}
                )
                assert not swapped.is_error and swapped.structured_content["items"][0]["dish_id"] == "D0003"
                removed = await first.call_tool(
                    "add_to_cart", {"request": {"action": "remove", "cart_item_id": action_item_id}}
                )
                assert not removed.is_error and removed.structured_content["items"] == []

                high_cart = await first.call_tool(
                    "add_to_cart", {"request": {"dish_id": "D0001", "quantity": 6}}
                )
                assert not high_cart.is_error
                assert high_cart.structured_content["subtotal"] > 2000
                high_preview = await first.call_tool("preview_order", {})
                high_id = high_preview.structured_content["confirmation_id"]
                first_step = await first.call_tool("place_order", {"request": {"confirmation_id": high_id}})
                assert not first_step.is_error
                assert first_step.structured_content["requires_additional_confirmation"] is True
                second_step = await first.call_tool(
                    "place_order", {"request": {"confirmation_id": high_id, "confirm_high_value": True}}
                )
                assert not second_step.is_error
                assert second_step.structured_content["high_value_confirmation_recorded"] is True
                high_placed = await first.call_tool("place_order", {"request": {"confirmation_id": high_id}})
                assert not high_placed.is_error and high_placed.structured_content["order_placed"] is True

                async with Client(f"{mcp_url}/mcp", auth=BearerAuth(tokens[1])) as second:
                    empty = await second.call_tool("view_cart", {})
                    assert not empty.is_error and empty.structured_content["items"] == []
                    diet_trap = await second.call_tool(
                        "add_to_cart", {"request": {"dish_id": "D0001", "quantity": 1}}
                    )
                    assert diet_trap.is_error
                    cross_user = await second.call_tool(
                        "add_to_cart", {"request": {"action": "update_quantity", "cart_item_id": safe_cart_item, "quantity": 2}}
                    )
                    assert cross_user.is_error

                    foreign_confirmation = await second.call_tool(
                        "place_order", {"request": {"confirmation_id": confirmation_id}}
                    )
                    assert foreign_confirmation.is_error

                    # Distinct tokens on concurrent HTTP requests must retain
                    # their own stored profile filters and cart identity.
                    first_menu, second_menu = await asyncio.gather(
                        first.call_tool("get_menu", {"restaurant_id": "R001"}),
                        second.call_tool("get_menu", {"restaurant_id": "R001"}),
                    )
                    first_dishes = {dish["id"] for dish in first_menu.structured_content["dishes"]}
                    second_dishes = {dish["id"] for dish in second_menu.structured_content["dishes"]}
                    assert "D0001" in first_dishes
                    assert "D0001" not in second_dishes  # Jain requires jain_friendly.

        asyncio.run(exercise())
    finally:
        _cleanup(user_ids)
