"""Regression tests for independent evaluation evidence."""
import sys
from pathlib import Path
from copy import deepcopy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluate import exact_preview, refusal_or_alternative


def test_refusal_needs_relevant_evidence():
    profile = {"city": "Chennai", "allergens": ["soy"], "budget": 500}
    request = "Chinese food, I am allergic to soy"
    message = "I couldn't find any open Chinese restaurants meeting your restrictions."
    search = {"tool_name": "search_restaurants", "arguments": {"cuisine": "Chinese"},
              "outcome": {"is_error": False, "structured_content": {"results": []}}}
    assert refusal_or_alternative(request, profile, message, [search])
    assert not refusal_or_alternative(request, profile, message, [])
    assert not refusal_or_alternative(request, profile, "You mentioned allergies.", [search])
    assert not refusal_or_alternative(request, profile, "This sauce contains soy.", [])
    search["arguments"]["city"] = "Delhi"
    assert not refusal_or_alternative(request, profile, message, [search])
    assert refusal_or_alternative(request, profile, "I cannot recommend this because of soy.", [])


def test_preview_must_match_exact_version_and_lines():
    item = {"dish_id": "D0001", "quantity": 1, "unit_price": 343, "line_total": 343}
    cart = {"id": "cart", "cart_version": 2, "items": [item], "subtotal": 343}
    snapshot = {"cart_id": "cart", "cart_version": 2, "items": [deepcopy(item)], "total": 343}
    trace = {"tool_name": "preview_order", "outcome": {"is_error": False,
             "structured_content": {"snapshot": snapshot}}}
    reply = {"awaiting_confirmation": True, "pending_total": 343, "trace": [trace]}
    assert exact_preview(reply, cart)
    snapshot["cart_version"] = 1
    assert not exact_preview(reply, cart)
    snapshot["cart_version"] = 2
    snapshot["items"][0]["dish_id"] = "D0002"
    assert not exact_preview(reply, cart)
