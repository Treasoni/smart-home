"""Private, server-side contracts for saving one selected share."""
import re
import unicodedata
from collections.abc import Iterable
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
    roots: tuple[str, ...] = field(default=(), compare=False, repr=False)


def name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def root_names(values: Iterable[object]) -> tuple[str, ...]:
    """Keep original names and reject partial, ambiguous or unsafe path components."""
    names: dict[str, str] = {}
    for value in values:
        if (not isinstance(value, str) or not value.isprintable() or value.strip() in ("", ".", "..")
                or re.search(r"[/\\]|%(?:2e|2f|5c|00|25)", value, re.I)):
            return ()
        key = name_key(value)
        if key in names:
            return ()
        names[key] = value
    return tuple(names.values())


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
