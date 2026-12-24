"""Authenticated cart operations with server-side prices and profile checks."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from allergens import normalize_allergen
from auth import get_current_user, get_db
from cart_schemas import AddCartItem, SwapCartItem, UpdateCartItem
from models import Cart, CartItem, Dish, Restaurant, User

router = APIRouter(prefix="/api/cart", tags=["cart"])


def lock_user(session: Session, user_id: str) -> User:
    user = session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists")
    return user


def get_locked_cart(session: Session, user: User) -> Cart:
    session.execute(
        pg_insert(Cart)
        .values(id=str(uuid.uuid4()), user_id=user.id)
        .on_conflict_do_nothing(index_elements=[Cart.user_id])
    )
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id).with_for_update())
    if cart is None:
        raise HTTPException(status_code=500, detail="Could not create cart")
    return cart


def item_reasons(user: User, dish: Dish, restaurant: Restaurant) -> list[str]:
    reasons: list[str] = []
    if user.diet == "veg" and dish.veg_type != "veg":
        reasons.append("diet_restriction")
    elif user.diet == "eggetarian" and dish.veg_type not in {"veg", "egg"}:
        reasons.append("diet_restriction")
    elif user.diet == "jain" and (dish.veg_type != "veg" or not dish.jain_friendly):
        reasons.append("diet_restriction")

    blocked = {normalize_allergen(value) for value in (user.allergens or [])}
    present = {normalize_allergen(value) for value in (dish.allergens or [])}
    reasons.extend(f"allergen:{allergen}" for allergen in sorted(blocked & present))
    if restaurant.city.casefold() != user.city.casefold():
        reasons.append("city_mismatch")
    if not restaurant.is_open:
        reasons.append("restaurant_closed")
    return reasons


def cart_rows(session: Session, cart: Cart) -> list[tuple[CartItem, Dish, Restaurant]]:
    return list(
        session.execute(
            select(CartItem, Dish, Restaurant)
            .join(Dish, CartItem.dish_id == Dish.id)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(CartItem.cart_id == cart.id)
            .order_by(CartItem.id)
        ).all()
    )


def ineligible_items(
    user: User, rows: list[tuple[CartItem, Dish, Restaurant]], exclude_ids: set[str] | None = None
) -> list[dict]:
    excluded = exclude_ids or set()
    invalid = []
    for item, dish, restaurant in rows:
        if item.id in excluded:
            continue
        reasons = item_reasons(user, dish, restaurant)
        if reasons:
            invalid.append({"item_id": item.id, "dish_id": dish.id, "reasons": reasons})
    return invalid


def require_no_ineligible_items(invalid: list[dict]) -> None:
    if invalid:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cart contains items that no longer meet the current profile; remove or swap them first",
                "ineligible_items": invalid,
            },
        )


def lookup_dish(session: Session, dish_id: str) -> tuple[Dish, Restaurant]:
    row = session.execute(
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Dish.id == dish_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Dish not found")
    return row


def require_item_eligible(user: User, dish: Dish, restaurant: Restaurant) -> None:
    reasons = item_reasons(user, dish, restaurant)
    if reasons:
        raise HTTPException(
            status_code=409,
            detail={"message": "Dish is not eligible for this cart", "reasons": reasons},
        )


def next_budget_cap(user: User, cart: Cart, requested_budget: int | None) -> int | None:
    if requested_budget is None:
        return cart.budget_cap
    if requested_budget > user.default_budget:
        raise HTTPException(status_code=422, detail="Cart budget cannot exceed the profile default budget")
    if cart.budget_cap is None:
        return requested_budget
    return min(cart.budget_cap, requested_budget)


def effective_budget(user: User, budget_cap: int | None) -> int:
    return min(user.default_budget, budget_cap) if budget_cap is not None else user.default_budget


def require_within_budget(total: int, limit: int) -> None:
    if total > limit:
        raise HTTPException(
            status_code=409,
            detail={"message": "Cart total exceeds the applicable budget", "total": total, "budget_limit": limit},
        )


def render_cart(session: Session, user: User, cart: Cart) -> dict:
    rows = cart_rows(session, cart)
    items = []
    total = 0
    invalid = []
    for item, dish, restaurant in rows:
        line_total = dish.price * item.quantity
        total += line_total
        reasons = item_reasons(user, dish, restaurant)
        rendered = {
            "id": item.id,
            "dish_id": dish.id,
            "dish_name": dish.name,
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "quantity": item.quantity,
            "unit_price": dish.price,
            "line_total": line_total,
            "eligible": not reasons,
            "ineligibility_reasons": reasons,
        }
        items.append(rendered)
        if reasons:
            invalid.append({"item_id": item.id, "dish_id": dish.id, "reasons": reasons})
    limit = effective_budget(user, cart.budget_cap)
    return {
        "id": cart.id,
        "cart_version": cart.version,
        "items": items,
        "subtotal": total,
        "profile_budget": user.default_budget,
        "request_budget_cap": cart.budget_cap,
        "budget_limit": limit,
        "budget_remaining": max(0, limit - total),
        "over_budget": total > limit,
        "ineligible_items": invalid,
    }


def run_mutation(session: Session, operation):
    try:
        response = operation()
        session.commit()
        return response
    except Exception:
        session.rollback()
        raise


@router.get("")
def view_cart(
    session: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    def operation():
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        result = render_cart(session, current_user, cart)
        return result

    return run_mutation(session, operation)


@router.post("/items", status_code=201)
def add_item(
    payload: AddCartItem,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    def operation():
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        dish, restaurant = lookup_dish(session, payload.dish_id)
        require_item_eligible(current_user, dish, restaurant)
        rows = cart_rows(session, cart)
        require_no_ineligible_items(ineligible_items(current_user, rows))
        existing = next((item for item, old_dish, _ in rows if old_dish.id == dish.id), None)
        quantity = payload.quantity + (existing.quantity if existing else 0)
        if quantity > 99:
            raise HTTPException(status_code=422, detail="Cart item quantity cannot exceed 99")
        total = sum(old_dish.price * item.quantity for item, old_dish, _ in rows)
        if existing:
            total -= dish.price * existing.quantity
        total += dish.price * quantity
        budget_cap = next_budget_cap(current_user, cart, payload.budget)
        limit = effective_budget(current_user, budget_cap)
        require_within_budget(total, limit)
        cart.budget_cap = budget_cap
        cart.version += 1
        if existing:
            existing.quantity = quantity
        else:
            session.add(CartItem(id=str(uuid.uuid4()), cart_id=cart.id, dish_id=dish.id, quantity=quantity))
        session.flush()
        return render_cart(session, current_user, cart)

    return run_mutation(session, operation)


@router.patch("/items/{item_id}")
def update_item_quantity(
    item_id: str,
    payload: UpdateCartItem,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    def operation():
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        item = session.scalar(select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id))
        if item is None:
            raise HTTPException(status_code=404, detail="Cart item not found")
        rows = cart_rows(session, cart)
        selected = next(row for row in rows if row[0].id == item.id)
        require_item_eligible(current_user, selected[1], selected[2])
        require_no_ineligible_items(ineligible_items(current_user, rows, {item.id}))
        total = sum(dish.price * (payload.quantity if cart_item.id == item.id else cart_item.quantity)
                    for cart_item, dish, _ in rows)
        budget_cap = next_budget_cap(current_user, cart, payload.budget)
        limit = effective_budget(current_user, budget_cap)
        require_within_budget(total, limit)
        cart.budget_cap = budget_cap
        cart.version += 1
        item.quantity = payload.quantity
        session.flush()
        return render_cart(session, current_user, cart)

    return run_mutation(session, operation)


@router.delete("/items/{item_id}")
def remove_item(
    item_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    def operation():
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        item = session.scalar(select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id))
        if item is None:
            raise HTTPException(status_code=404, detail="Cart item not found")
        session.delete(item)
        cart.version += 1
        session.flush()
        return render_cart(session, current_user, cart)

    return run_mutation(session, operation)


@router.post("/items/{item_id}/swap")
def swap_item(
    item_id: str,
    payload: SwapCartItem,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    def operation():
        current_user = lock_user(session, user.id)
        cart = get_locked_cart(session, current_user)
        item = session.scalar(select(CartItem).where(CartItem.id == item_id, CartItem.cart_id == cart.id))
        if item is None:
            raise HTTPException(status_code=404, detail="Cart item not found")

        # Resolve and validate the replacement before changing or deleting the old item.
        replacement, restaurant = lookup_dish(session, payload.replacement_dish_id)
        require_item_eligible(current_user, replacement, restaurant)
        rows = cart_rows(session, cart)
        require_no_ineligible_items(ineligible_items(current_user, rows, {item.id}))
        old_row = next(row for row in rows if row[0].id == item.id)
        quantity = payload.quantity if payload.quantity is not None else item.quantity
        existing_target = next(
            (cart_item for cart_item, dish, _ in rows if cart_item.id != item.id and dish.id == replacement.id),
            None,
        )
        if existing_target is not None:
            quantity += existing_target.quantity
        if quantity > 99:
            raise HTTPException(status_code=422, detail="Cart item quantity cannot exceed 99")
        total = sum(dish.price * cart_item.quantity for cart_item, dish, _ in rows)
        total -= old_row[1].price * item.quantity
        total += replacement.price * quantity
        budget_cap = next_budget_cap(current_user, cart, payload.budget)
        limit = effective_budget(current_user, budget_cap)
        require_within_budget(total, limit)

        cart.budget_cap = budget_cap
        cart.version += 1
        if existing_target is not None:
            existing_target.quantity = quantity
            session.delete(item)
        else:
            item.dish_id = replacement.id
            item.quantity = quantity
        session.flush()
        return render_cart(session, current_user, cart)

    return run_mutation(session, operation)
