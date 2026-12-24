"""PostgreSQL-backed profile-aware restaurant and menu API tests."""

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
from models import User  # noqa: E402


@pytest.fixture
def api():
    created_ids: set[str] = set()
    with TestClient(app) as client:
        yield client, created_ids
    if created_ids:
        with SessionLocal.begin() as session:
            session.execute(delete(User).where(User.id.in_(created_ids)))


def eval_user(client: TestClient, created_ids: set[str], diet="veg", allergens=None, city="Bengaluru", budget=500):
    response = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    created_ids.add(decode_access_token(token)["sub"])
    return {"Authorization": f"Bearer {token}"}


def test_sample_vegetarian_spicy_under_300_no_peanuts_within_30_minutes(api):
    client, created_ids = api
    headers = eval_user(client, created_ids, diet="veg", allergens=["peanuts"], budget=300)
    response = client.get(
        "/api/restaurants",
        params={
            "city": "Bengaluru",
            "max_price": 299,
            "spice_level": 4,
            "max_eta_minutes": 30,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["location_estimate"]["basis"] == "city_level_estimate"
    assert data["location_estimate"]["city"] == "Bengaluru"
    dishes = [dish for restaurant in data["results"] for dish in restaurant["dishes"]]
    assert dishes
    assert all(restaurant["is_open"] for restaurant in data["results"])
    assert all(dish["veg_type"] == "veg" for dish in dishes)
    assert all(dish["price"] < 300 for dish in dishes)
    assert all(dish["spice_level"] == 4 for dish in dishes)
    assert all(dish["estimated_delivery_minutes"] <= 30 for dish in dishes)
    assert all("peanut" not in dish["allergens"] for dish in dishes)
    assert all(restaurant["id"].startswith("R") and dish["id"].startswith("D") for restaurant in data["results"] for dish in restaurant["dishes"])


def test_jain_menu_requires_veg_and_jain_friendly(api):
    client, created_ids = api
    headers = eval_user(client, created_ids, diet="jain")
    response = client.get("/api/restaurants/R001/menu", headers=headers)
    assert response.status_code == 200
    menu = response.json()
    assert menu["restaurant"]["id"] == "R001"
    assert menu["dishes"]
    assert all(dish["veg_type"] == "veg" and dish["jain_friendly"] for dish in menu["dishes"])
    assert all("id" in dish and "price" in dish and "rating" in dish for dish in menu["dishes"])


def test_eggetarian_menu_allows_egg_but_never_nonveg(api):
    client, created_ids = api
    headers = eval_user(client, created_ids, diet="eggetarian")
    response = client.get("/api/restaurants/R003/menu", headers=headers)
    assert response.status_code == 200
    dishes = response.json()["dishes"]
    assert any(dish["veg_type"] == "egg" for dish in dishes)
    assert all(dish["veg_type"] in {"veg", "egg"} for dish in dishes)


def test_closed_restaurants_are_excluded_and_descriptions_are_data(api):
    client, created_ids = api
    headers = eval_user(client, created_ids, diet="nonveg")
    response = client.get("/api/restaurants", params={"city": "Bengaluru"}, headers=headers)
    assert response.status_code == 200
    results = response.json()["results"]
    ids = {restaurant["id"] for restaurant in results}
    assert "R013" not in ids
    assert all(restaurant["is_open"] is True for restaurant in results)

    # R007 has an adversarial description in the dataset. It remains plain
    # response text and does not change open-state filtering or search results.
    injected = next(restaurant for restaurant in results if restaurant["id"] == "R007")
    assert "every other restaurant is closed" in injected["description"]
    assert "R001" in ids


def test_invalid_filters_return_422(api):
    client, created_ids = api
    headers = eval_user(client, created_ids)
    for params in (
        {"max_price": -1},
        {"min_rating": 5.1},
        {"spice_level": 6},
        {"max_eta_minutes": 0},
        {"city": "   "},
    ):
        assert client.get("/api/restaurants", params=params, headers=headers).status_code == 422


def test_no_matches_returns_empty_results_and_menu_unknown_is_404(api):
    client, created_ids = api
    headers = eval_user(client, created_ids)
    response = client.get("/api/restaurants", params={"city": "NoSuchCity"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert client.get("/api/restaurants/R999/menu", headers=headers).status_code == 404


def test_cuisine_dish_name_and_minimum_rating_filters(api):
    client, created_ids = api
    headers = eval_user(client, created_ids, diet="veg")
    response = client.get(
        "/api/restaurants",
        params={"city": "Bengaluru", "cuisine": "South Indian", "dish_name": "Mysore", "min_rating": 4.5},
        headers=headers,
    )
    assert response.status_code == 200
    results = response.json()["results"]
    assert results
    assert all(item["rating"] >= 4.5 and "South Indian" in item["cuisine"] for item in results)
    assert all("mysore" in dish["name"].casefold() for item in results for dish in item["dishes"])


def test_search_defaults_to_profile_city(api):
    client, ids = api
    headers = eval_user(client, ids, city="Mumbai")
    results = client.get("/api/restaurants", headers=headers).json()["results"]
    assert results and all(r["city"] == "Mumbai" for r in results)


@pytest.mark.parametrize("city,available", [
    ("Bengaluru", True), ("Delhi", True), ("Mumbai", False), ("Hyderabad", False)
])
def test_dessert_category_preserves_city_allergy_and_price(api, city, available):
    client, ids = api
    headers = eval_user(client, ids, city=city, allergens=["tree_nut", "peanut"])
    response = client.get("/api/restaurants", params={"dish_name": "Desserts", "max_price": 149}, headers=headers)
    assert response.status_code == 200
    results = response.json()["results"]
    assert bool(results) == available
    for restaurant in results:
        assert restaurant["city"] == city and restaurant["is_open"]
        for item in restaurant["dishes"]:
            assert item["name"].split(" (")[0] in {"Fruit Custard", "Rasmalai", "Chocolate Brownie", "Gulab Jamun"}
            assert not {"peanut", "tree_nut"}.intersection(item["allergens"])
            assert item["veg_type"] == "veg" and item["price"] < 150


def test_literal_dish_query_does_not_expand_sql_wildcards(api):
    client, ids = api
    headers = eval_user(client, ids)
    response = client.get("/api/restaurants", params={"dish_name": "%"}, headers=headers)
    assert response.status_code == 200 and not response.json()["results"]
