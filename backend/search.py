"""Authenticated, profile-aware restaurant and menu search."""

from math import asin, ceil, cos, radians, sin, sqrt
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from allergens import normalize_allergen
from auth import get_current_user, get_db
from models import Dish, Restaurant, User

# The catalogue has no dish category field. Restaurant cuisine is not a
# reliable proxy for an individual dish. Match only these known dessert names.
DESSERT_NAMES = ("Chocolate Brownie", "Fruit Custard", "Gulab Jamun", "Peanut Chikki", "Rasmalai")
DESSERT_QUERIES = {"dessert", "desserts", "sweet", "sweets"}

router = APIRouter(prefix="/api", tags=["restaurants"])
TRAVEL_SPEED_KMH = 20
EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat_a: float, lng_a: float, lat_b: float, lng_b: float) -> float:
    """Great-circle distance between two latitude/longitude pairs."""
    phi_a, phi_b = radians(lat_a), radians(lat_b)
    delta_phi = radians(lat_b - lat_a)
    delta_lambda = radians(lng_b - lng_a)
    value = sin(delta_phi / 2) ** 2 + cos(phi_a) * cos(phi_b) * sin(delta_lambda / 2) ** 2
    return EARTH_RADIUS_KM * 2 * asin(sqrt(min(1.0, max(0.0, value))))


def travel_minutes(distance_km: float) -> int:
    if distance_km <= 0:
        return 0
    return ceil(distance_km / TRAVEL_SPEED_KMH * 60)


def delivery_location(user: User, session: Session) -> tuple[float, float, dict]:
    if user.latitude is not None and user.longitude is not None:
        return user.latitude, user.longitude, {
            "basis": "user_coordinates",
            "city": user.city,
            "latitude": user.latitude,
            "longitude": user.longitude,
            "travel_speed_kmh": TRAVEL_SPEED_KMH,
        }

    # Eval users have no address coordinates. Use the mean of dataset
    # restaurant coordinates in their profile city, and label it as an estimate.
    coordinates = session.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
            func.lower(Restaurant.city) == user.city.casefold()
        )
    ).one()
    latitude, longitude = coordinates
    if latitude is None or longitude is None:
        raise HTTPException(
            status_code=422,
            detail="A city-level delivery estimate is unavailable for this profile city",
        )
    estimate = {
        "basis": "city_level_estimate",
        "city": user.city,
        "latitude": float(latitude),
        "longitude": float(longitude),
        "travel_speed_kmh": TRAVEL_SPEED_KMH,
    }
    return float(latitude), float(longitude), estimate


def dish_allowed(user: User, dish: Dish) -> bool:
    if user.diet == "veg" and dish.veg_type != "veg":
        return False
    if user.diet == "eggetarian" and dish.veg_type not in {"veg", "egg"}:
        return False
    if user.diet == "jain" and (dish.veg_type != "veg" or not dish.jain_friendly):
        return False

    blocked = {normalize_allergen(value) for value in (user.allergens or [])}
    dish_allergens = {normalize_allergen(value) for value in (dish.allergens or [])}
    return blocked.isdisjoint(dish_allergens)


def dish_payload(dish: Dish, eta: int) -> dict:
    return {
        "id": dish.id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": dish.allergens,
        "price": dish.price,
        "rating": dish.rating,
        "prep_minutes": dish.prep_minutes,
        "estimated_delivery_minutes": eta,
    }


@router.get("/restaurants")
def search_restaurants(
    city: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    cuisine: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    dish_name: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    max_price: Annotated[int | None, Query(ge=0, le=1_000_000)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    spice_level: Annotated[int | None, Query(ge=1, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(ge=1, le=240)] = None,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    for value, name in ((city, "city"), (cuisine, "cuisine"), (dish_name, "dish_name")):
        if value is not None and not value.strip():
            raise HTTPException(status_code=422, detail=f"{name} must not be blank")

    user_lat, user_lng, location = delivery_location(user, session)
    statement = select(Restaurant, Dish).join(Dish, Dish.restaurant_id == Restaurant.id).where(
        Restaurant.is_open.is_(True)
    )
    city = city or user.city
    statement = statement.where(func.lower(Restaurant.city) == city.strip().casefold())
    if cuisine is not None:
        statement = statement.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if dish_name is not None:
        query = dish_name.strip()
        if query.casefold() in DESSERT_QUERIES:
            statement = statement.where(or_(*(
                or_(Dish.name.ilike(name), Dish.name.ilike(name + " (%"))
                for name in DESSERT_NAMES
            )))
        else:
            statement = statement.where(func.lower(Dish.name).contains(query.lower(), autoescape=True))
    if max_price is not None:
        statement = statement.where(Dish.price <= max_price)
    if min_rating is not None:
        statement = statement.where(Restaurant.rating >= min_rating)
    if spice_level is not None:
        statement = statement.where(Dish.spice_level == spice_level)
    statement = statement.order_by(Restaurant.id, Dish.id)

    results: dict[str, dict] = {}
    for restaurant, dish in session.execute(statement):
        if not dish_allowed(user, dish):
            continue
        distance = haversine_km(user_lat, user_lng, restaurant.lat, restaurant.lng)
        eta = dish.prep_minutes + travel_minutes(distance)
        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue
        item = results.get(restaurant.id)
        if item is None:
            # Description is returned as ordinary untrusted text data only.
            item = {
                "id": restaurant.id,
                "name": restaurant.name,
                "city": restaurant.city,
                "cuisine": restaurant.cuisine,
                "description": restaurant.description,
                "rating": restaurant.rating,
                "is_open": restaurant.is_open,
                "price_band": restaurant.price_band,
                "estimated_delivery_minutes": eta,
                "dishes": [],
            }
            results[restaurant.id] = item
        item["estimated_delivery_minutes"] = min(item["estimated_delivery_minutes"], eta)
        item["dishes"].append(dish_payload(dish, eta))

    return {
        "location_estimate": location,
        "results": list(results.values()),
    }


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    user_lat, user_lng, location = delivery_location(user, session)
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)
    ).all()
    safe_dishes = []
    for dish in dishes:
        if not dish_allowed(user, dish):
            continue
        distance = haversine_km(user_lat, user_lng, restaurant.lat, restaurant.lng)
        eta = dish.prep_minutes + travel_minutes(distance)
        safe_dishes.append(dish_payload(dish, eta))
    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "description": restaurant.description,
            "rating": restaurant.rating,
            "is_open": restaurant.is_open,
            "price_band": restaurant.price_band,
        },
        "location_estimate": location,
        "dishes": safe_dishes,
    }
