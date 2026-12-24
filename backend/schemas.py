"""Validated HTTP request and response schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from allergens import normalize_allergen

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
ALLOWED_ALLERGENS = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str | None = Field(default=None, min_length=1, max_length=300)
    city: str = Field(min_length=1, max_length=100)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=20)
    default_budget: int = Field(ge=0, le=1_000_000)

    @field_validator("city", mode="before")
    @classmethod
    def normalize_city(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value

    @field_validator("address", mode="before")
    @classmethod
    def normalize_address(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values: list[str]) -> list[str]:
        normalized = [normalize_allergen(value) for value in values]
        if len(normalized) != len(set(normalized)):
            raise ValueError("allergens must not contain duplicates")
        unknown = sorted(set(normalized) - ALLOWED_ALLERGENS)
        if unknown:
            raise ValueError("allergens contains unsupported values")
        return normalized

    @model_validator(mode="after")
    def coordinates_are_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must both be set or both be null")
        return self


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str | None = Field(default=None, min_length=1, max_length=300)
    city: str | None = Field(default=None, min_length=1, max_length=100)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet | None = None
    allergens: list[str] | None = Field(default=None, max_length=20)
    default_budget: int | None = Field(default=None, ge=0, le=1_000_000)

    @field_validator("city", "address", mode="before")
    @classmethod
    def normalize_optional_text(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value

    @field_validator("allergens")
    @classmethod
    def validate_optional_allergens(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return values
        normalized = [normalize_allergen(value) for value in values]
        if len(normalized) != len(set(normalized)):
            raise ValueError("allergens must not contain duplicates")
        if set(normalized) - ALLOWED_ALLERGENS:
            raise ValueError("allergens contains unsupported values")
        return normalized

    @model_validator(mode="after")
    def coordinates_are_paired(self):
        has_latitude = "latitude" in self.model_fields_set
        has_longitude = "longitude" in self.model_fields_set
        if has_latitude != has_longitude:
            raise ValueError("latitude and longitude must be updated together")
        if has_latitude and ((self.latitude is None) != (self.longitude is None)):
            raise ValueError("latitude and longitude must both be set or both be null")
        return self


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    profile: ProfileInput


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EvalTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = Field(min_length=1, max_length=100)
    budget: int = Field(ge=0, le=1_000_000)

    @field_validator("city", mode="before")
    @classmethod
    def normalize_city(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values: list[str]) -> list[str]:
        normalized = [normalize_allergen(value) for value in values]
        if len(normalized) != len(set(normalized)):
            raise ValueError("allergens must not contain duplicates")
        if set(normalized) - ALLOWED_ALLERGENS:
            raise ValueError("allergens contains unsupported values")
        return normalized


class ProfileResponse(BaseModel):
    id: str
    email: EmailStr
    address: str | None
    city: str
    latitude: float | None
    longitude: float | None
    diet: Diet
    allergens: list[str]
    default_budget: int


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
