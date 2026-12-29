"""Only non-secret, versioned metadata crosses these boundaries."""

from datetime import datetime
import json
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )

    @classmethod
    def decode(cls, data: bytes) -> Self:
        # Preserve JSON array semantics for strict tuples, rejecting duplicate names first.
        read_json(data)
        return cls.model_validate_json(data)


def _timestamp(value: str) -> str:
    datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    return value


ID = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Version = Annotated[str, Field(max_length=128, pattern=r"^v(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}$")]
Timestamp = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"),
                      AfterValidator(_timestamp)]
Platform = Literal["linux/amd64", "linux/arm64"]


class ReleaseRef(Record):
    manifest_format: Literal["split/1", "product/2", "smart-home.release/3"]
    product: Literal["home", "wall"]
    version: Version
    platform: Platform
    manifest_sha256: Digest


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def read_json(data: bytes) -> dict:
    """Do not accept duplicate fields with conflicting meanings."""
    parsed = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(parsed, dict):
        raise ValueError("expected a JSON object")
    return parsed
