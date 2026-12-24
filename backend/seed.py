"""Idempotently import the official local JSON dataset into PostgreSQL."""

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from db import Base, engine
from models import Dish, Restaurant

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load_records(filename: str) -> list[dict]:
    path = DATA_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {path}")
    with path.open(encoding="utf-8") as dataset_file:
        records = json.load(dataset_file)
    if not isinstance(records, list):
        raise ValueError(f"Expected a JSON array in {path}")
    return records


def upsert_records(connection, model, records: list[dict]) -> None:
    table = model.__table__
    mutable_columns = [column.name for column in table.columns if not column.primary_key]
    for offset in range(0, len(records), 500):
        batch = records[offset : offset + 500]
        statement = insert(table).values(batch)
        statement = statement.on_conflict_do_update(
            index_elements=[table.c.id],
            set_={column: getattr(statement.excluded, column) for column in mutable_columns},
        )
        connection.execute(statement)


def main() -> None:
    restaurants = load_records("restaurants.json")
    dishes = load_records("dishes.json")
    if len(restaurants) != 120 or len(dishes) != 3000:
        raise ValueError(
            f"Unexpected dataset size: {len(restaurants)} restaurants, {len(dishes)} dishes"
        )
    restaurant_ids = {row["id"] for row in restaurants}
    if len(restaurant_ids) != len(restaurants):
        raise ValueError("Restaurant IDs are not unique")
    if len({row["id"] for row in dishes}) != len(dishes):
        raise ValueError("Dish IDs are not unique")
    unresolved = sorted({row["restaurant_id"] for row in dishes} - restaurant_ids)
    if unresolved:
        raise ValueError(f"Dish records reference unknown restaurants: {unresolved}")
    dish_counts = {restaurant_id: 0 for restaurant_id in restaurant_ids}
    for dish in dishes:
        dish_counts[dish["restaurant_id"]] += 1
    if set(dish_counts.values()) != {25}:
        raise ValueError("Expected exactly 25 dishes per restaurant")

    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        upsert_records(connection, Restaurant, restaurants)
        upsert_records(connection, Dish, dishes)

    with engine.connect() as connection:
        restaurant_count = connection.execute(
            select(func.count()).select_from(Restaurant.__table__)
        ).scalar_one()
        dish_count = connection.execute(
            select(func.count()).select_from(Dish.__table__)
        ).scalar_one()
    if restaurant_count != 120 or dish_count != 3000:
        raise RuntimeError(
            f"Database verification failed: {restaurant_count} restaurants, {dish_count} dishes"
        )
    print(f"Seed complete: {restaurant_count} restaurants, {dish_count} dishes.")


if __name__ == "__main__":
    main()
