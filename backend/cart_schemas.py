"""Cart request validation; prices are intentionally not accepted from clients."""

from pydantic import BaseModel, ConfigDict, Field


class AddCartItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(default=1, ge=1, le=99)
    # Optional request-specific cap. It can only tighten the profile budget.
    budget: int | None = Field(default=None, ge=0, le=1_000_000)


class UpdateCartItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=99)
    budget: int | None = Field(default=None, ge=0, le=1_000_000)


class SwapCartItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement_dish_id: str = Field(min_length=1, max_length=32)
    quantity: int | None = Field(default=None, ge=1, le=99)
    budget: int | None = Field(default=None, ge=0, le=1_000_000)
