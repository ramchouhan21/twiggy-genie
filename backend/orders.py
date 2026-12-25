"""Simulation-only order preview, placement, tracking, and cancellation."""

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
import os

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from auth import get_current_user, get_db
from cart import (
    cart_rows,
    effective_budget,
    get_locked_cart,
    ineligible_items,
    lock_user,
    require_no_ineligible_items,
)
from models import Cart, CartItem, Order, OrderConfirmation, OrderItem, User
from order_schemas import ConfirmationIdRequest, HighValueConfirmationRequest
from search import delivery_location, haversine_km, travel_minutes

router = APIRouter(prefix="/api/orders", tags=["orders"])
CONFIRMATION_TTL = timedelta(minutes=5)
HIGH_VALUE_THRESHOLD = 2000
STATUS_SEQUENCE = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
STATUS_TIMELINE_SECONDS = {
    "ACCEPTED": int(os.getenv("ORDER_ACCEPTED_AFTER_SECONDS", "30")),
    "PREPARING": int(os.getenv("ORDER_PREPARING_AFTER_SECONDS", "120")),
    "OUT_FOR_DELIVERY": int(os.getenv("ORDER_OUT_FOR_DELIVERY_AFTER_SECONDS", "600")),
    "DELIVERED": int(os.getenv("ORDER_DELIVERED_AFTER_SECONDS", "1800")),
}
if any(value < 0 for value in STATUS_TIMELINE_SECONDS.values()) or list(STATUS_TIMELINE_SECONDS.values()) != sorted(set(STATUS_TIMELINE_SECONDS.values())):
    raise RuntimeError("Order status timeline thresholds must be nonnegative and strictly increasing.")
TIMESTAMP_FIELDS = {
    "PLACED": "placed_at",
    "ACCEPTED": "accepted_at",
    "PREPARING": "preparing_at",
    "OUT_FOR_DELIVERY": "out_for_delivery_at",
    "DELIVERED": "delivered_at",
    "CANCELLED": "cancelled_at",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def snapshot_hash(snapshot: dict) -> str:
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_current_snapshot(session: Session, user: User, cart: Cart) -> dict:
    rows = cart_rows(session, cart)
    if not rows:
        raise HTTPException(status_code=409, detail="Cannot preview an empty cart")
    require_no_ineligible_items(ineligible_items(user, rows))
    budget_limit = effective_budget(user, cart.budget_cap)
    latitude, longitude, location = delivery_location(user, session)
    total = 0
    eta_values = []
    item_snapshots = []
    for cart_item, dish, restaurant in rows:
        line_total = dish.price * cart_item.quantity
        total += line_total
        distance = haversine_km(latitude, longitude, restaurant.lat, restaurant.lng)
        eta = dish.prep_minutes + travel_minutes(distance)
        eta_values.append(eta)
        item_snapshots.append(
            {
                "cart_item_id": cart_item.id,
                "dish_id": dish.id,
                "dish_name": dish.name,
                "restaurant_id": restaurant.id,
                "restaurant_name": restaurant.name,
                "restaurant_city": restaurant.city,
                "quantity": cart_item.quantity,
                "unit_price": dish.price,
                "line_total": line_total,
                "prep_minutes": dish.prep_minutes,
                "estimated_delivery_minutes": eta,
            }
        )
    if total > budget_limit:
        raise HTTPException(
            status_code=409,
            detail={"message": "Cart total exceeds the applicable budget", "total": total, "budget_limit": budget_limit},
        )
    return {
        "cart_id": cart.id,
        "cart_version": cart.version,
        "profile": {
            "address": user.address,
            "city": user.city,
            "diet": user.diet,
            "allergens": sorted(user.allergens or []),
            "default_budget": user.default_budget,
            "budget_limit": budget_limit,
            "latitude": user.latitude,
            "longitude": user.longitude,
        },
        "location_estimate": location,
        "items": item_snapshots,
        "total": total,
        "estimated_delivery_minutes": max(eta_values),
        "requires_additional_confirmation": total > HIGH_VALUE_THRESHOLD,
    }


def ensure_confirmation_current(
    session: Session, user: User, confirmation: OrderConfirmation
) -> tuple[Cart, dict]:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id).with_for_update())
    if cart is None or cart.id != confirmation.cart_id:
        raise HTTPException(status_code=409, detail="Cart changed after preview; request a new preview")
    snapshot = build_current_snapshot(session, user, cart)
    if cart.version != confirmation.cart_version or snapshot_hash(snapshot) != confirmation.snapshot_hash:
        raise HTTPException(status_code=409, detail="Cart or profile changed after preview; request a new preview")
    return cart, snapshot


def get_owned_confirmation(
    session: Session, user: User, confirmation_id: str
) -> OrderConfirmation:
    confirmation = session.scalar(
        select(OrderConfirmation).where(OrderConfirmation.id == confirmation_id).with_for_update()
    )
    if confirmation is None or confirmation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Confirmation not found")
    if confirmation.consumed_at is not None:
        raise HTTPException(status_code=409, detail="Confirmation has already been used")
    if confirmation.expires_at <= utc_now():
        raise HTTPException(status_code=410, detail="Confirmation has expired; request a new preview")
    return confirmation


def order_payload(order: Order, include_items: bool = True) -> dict:
    timestamps = {name.lower(): getattr(order, field).isoformat() if getattr(order, field) else None
                  for name, field in TIMESTAMP_FIELDS.items()}
    result = {
        "order_id": order.id,
        "status": order.status,
        "total": order.total,
        "estimated_delivery_minutes": order.estimated_delivery_minutes,
        "timestamps": timestamps,
    }
    if include_items:
        result["items"] = [
            {
                "dish_id": item.dish_id,
                "dish_name": item.dish_name,
                "restaurant_id": item.restaurant_id,
                "restaurant_name": item.restaurant_name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.line_total,
                "prep_minutes": item.prep_minutes,
                "estimated_delivery_minutes": item.estimated_delivery_minutes,
            }
            for item in order.items
        ]
    return result


def reconcile_order_status(order: Order, now: datetime | None = None) -> bool:
    """Persist every timeline transition now due; terminal states never move."""
    if order.status in {"DELIVERED", "CANCELLED"}:
        return False
    current_time = now or utc_now()
    elapsed = max(0.0, (current_time - order.placed_at).total_seconds())
    current_index = STATUS_SEQUENCE.index(order.status)
    changed = False
    for index, status in enumerate(STATUS_SEQUENCE[1:], start=1):
        if index <= current_index or elapsed < STATUS_TIMELINE_SECONDS[status]:
            continue
        setattr(
            order,
            TIMESTAMP_FIELDS[status],
            order.placed_at + timedelta(seconds=STATUS_TIMELINE_SECONDS[status]),
        )
        order.status = status
        changed = True
    return changed


@router.post("/preview")
def preview_order(
    session: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    try:
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        snapshot = build_current_snapshot(session, current_user, cart)
        confirmation_id = secrets.token_urlsafe(32)
        expires_at = utc_now() + CONFIRMATION_TTL
        confirmation = OrderConfirmation(
            id=confirmation_id,
            user_id=current_user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            snapshot_hash=snapshot_hash(snapshot),
            snapshot=snapshot,
            expires_at=expires_at,
        )
        session.add(confirmation)
        session.commit()
        return {
            "confirmation_id": confirmation_id,
            "expires_at": expires_at.isoformat(),
            "snapshot": snapshot,
        }
    except Exception:
        session.rollback()
        raise


@router.post("/confirm-high-value")
def confirm_high_value(
    payload: HighValueConfirmationRequest,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    try:
        current_user = lock_user(session, user.id)
        confirmation = get_owned_confirmation(session, current_user, payload.confirmation_id)
        _, snapshot = ensure_confirmation_current(session, current_user, confirmation)
        if snapshot["total"] <= HIGH_VALUE_THRESHOLD:
            raise HTTPException(status_code=409, detail="Additional confirmation is only required above ₹2,000")
        if confirmation.high_value_confirmed_at is None:
            confirmation.high_value_confirmed_at = utc_now()
        session.commit()
        return {
            "confirmation_id": confirmation.id,
            "high_value_confirmed": True,
            "message": "The order can now be placed with this confirmation ID before it expires.",
        }
    except Exception:
        session.rollback()
        raise


@router.post("/place", status_code=201)
def place_order(
    payload: ConfirmationIdRequest,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    try:
        current_user = lock_user(session, user.id)
        confirmation = get_owned_confirmation(session, current_user, payload.confirmation_id)
        cart, snapshot = ensure_confirmation_current(session, current_user, confirmation)
        if snapshot["total"] > HIGH_VALUE_THRESHOLD and confirmation.high_value_confirmed_at is None:
            raise HTTPException(
                status_code=409,
                detail="Order total is above ₹2,000; ask the user for a second explicit confirmation first",
            )

        placed_at = utc_now()
        order = Order(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            confirmation_id=confirmation.id,
            status="PLACED",
            total=snapshot["total"],
            estimated_delivery_minutes=snapshot["estimated_delivery_minutes"],
            location_estimate=snapshot["location_estimate"],
            placed_at=placed_at,
        )
        for item in snapshot["items"]:
            order.items.append(
                OrderItem(
                    id=str(uuid.uuid4()),
                    dish_id=item["dish_id"],
                    dish_name=item["dish_name"],
                    restaurant_id=item["restaurant_id"],
                    restaurant_name=item["restaurant_name"],
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    line_total=item["line_total"],
                    prep_minutes=item["prep_minutes"],
                    estimated_delivery_minutes=item["estimated_delivery_minutes"],
                )
            )
        confirmation.consumed_at = placed_at
        session.add(order)
        session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.version += 1
        session.flush()
        response = {"order_id": order.id, "status": order.status}
        session.commit()
        return response
    except Exception:
        session.rollback()
        raise


@router.get("/{order_id}/tracking")
def track_order(
    order_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    order = session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if reconcile_order_status(order):
        session.commit()
        session.refresh(order)
    return order_payload(order)


@router.post("/{order_id}/cancel")
def cancel_order(
    order_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    order = session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    reconciled = reconcile_order_status(order)
    if order.status not in {"PLACED", "ACCEPTED"}:
        if reconciled:
            session.commit()
        raise HTTPException(status_code=409, detail="Cancellation is allowed only before preparation starts")
    prior_state_field = TIMESTAMP_FIELDS[order.status]
    prior_state_time = getattr(order, prior_state_field)
    cancelled_at = utc_now()
    if prior_state_time is not None and cancelled_at <= prior_state_time:
        cancelled_at = prior_state_time + timedelta(microseconds=1)
    order.cancelled_at = cancelled_at
    order.status = "CANCELLED"
    session.commit()
    session.refresh(order)
    return order_payload(order)


@router.get("")
def list_orders(
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Return only the authenticated customer's simulated orders, newest first."""
    orders = session.scalars(
        select(Order)
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc(), Order.id.desc())
        .options(selectinload(Order.items))
        .with_for_update()
    ).all()
    now = utc_now()
    changed = False
    for order in orders:
        if reconcile_order_status(order, now):
            changed = True
    result = {"orders": [order_payload(order) for order in orders]}
    if changed:
        session.commit()
    return result
