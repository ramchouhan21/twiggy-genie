"""Canonicalize allergen labels before comparing user and dish data."""

import re

_ALIASES = {
    "milk": "dairy",
    "peanuts": "peanut",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "shellfishes": "shellfish",
}


def normalize_allergen(value: str) -> str:
    normalized = re.sub(r"[\s-]+", "_", value.strip().casefold())
    return _ALIASES.get(normalized, normalized)
