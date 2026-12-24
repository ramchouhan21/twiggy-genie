"""Order confirmation and placement request schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ConfirmationIdRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=32, max_length=64)


class HighValueConfirmationRequest(ConfirmationIdRequest):
    confirm: Literal[True]
