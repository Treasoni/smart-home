"""Private, server-side contracts for saving one selected share."""
from dataclasses import dataclass, field
from typing import Literal

import httpx2

Drive = Literal["115", "quark", "baidu"]
Reason = Literal["auth", "code", "expired", "conflict", "limit", "service", "invalid", "blocked",
                 "network", "destination", "empty", "other"]


@dataclass(frozen=True)
class Share:
    share_id: str = field(repr=False)
    code: str = field(default="", repr=False)


@dataclass(frozen=True)
class Account:
    credential: str = field(repr=False)
    destination: str


@dataclass(frozen=True)
class Outcome:
    status: Literal["saved", "submitted", "failed", "unknown"]
    reason: Reason = "other"


async def read_json(response: httpx2.Response) -> dict:
    if not 200 <= response.status_code < 300 or len(response.content) > 2 * 1024 * 1024:
        raise ValueError("Unexpected drive response")
    try:
        data = response.json()
    except RecursionError:
        raise ValueError("Invalid drive response") from None
    if not isinstance(data, dict):
        raise ValueError("Invalid drive response")
    return data
