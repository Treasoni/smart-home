"""Minimal native drive contract shared by the organizer and its fixed adapters."""
from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class Entry:
    id: str
    name: str
    folder: bool
    size: int = 0
    identity: str = ""  # Stable provider ID where paths are used as addresses.


class SkillError(Exception):
    """Only fixed, user-facing messages. Never include upstream data."""
