"""Contracts shared by library matching and optional search adapters."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .transfer_types import Reason


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    kind: Literal["movie", "tv"]
    tmdb_id: int = Field(gt=0, le=2_147_483_647)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")
    original: str = Field(default="", max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$")
    year: str = Field(default="", pattern=r"^([0-9]{4})?$")
    external_only: bool = False


class TransferState(BaseModel):
    status: Literal["ready", "running", "saved", "submitted", "unknown", "failed"]
    reason: Reason = "other"


class TransferOffer(TransferState):
    ticket: str
    destination: str


class Choice(BaseModel):
    label: str
    url: str
    code: str = ""
    provider: str = ""
    transfer: TransferOffer | None = Field(default=None, exclude_if=lambda value: value is None)


class Source(BaseModel):
    status: Literal["found", "empty", "unconfigured", "error", "skipped"]
    items: list[Choice] = Field(default_factory=list)


class Resolution(BaseModel):
    library: Source
    online: Source
    drives: Source
