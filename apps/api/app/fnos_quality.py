"""Resolution hints from filenames. No claim about the actual video stream or bitrate."""
import re
from typing import Literal

Quality = Literal["4k", "1080p", "720p"]
LEVELS: tuple[Quality, ...] = ("4k", "1080p", "720p")
_MARKERS = (
    r"4k|2160p|uhd|(?:3840|4096)\s*[x×]\s*2160p?",
    r"1080p|fhd|1920\s*[x×]\s*1080p?",
    r"720p|1280\s*[x×]\s*720p?",
)
_PATTERNS = tuple(re.compile(r"(?<![a-z0-9])(?:" + marker + r")(?![a-z0-9])", re.I)
                  for marker in _MARKERS)


def resolution(filename: str) -> Quality | None:
    # Ambiguous labels such as “4K / 1080p” don't identify the quality of a file.
    grades = [q for q, pattern in zip(LEVELS, _PATTERNS, strict=True) if pattern.search(filename)]
    return grades[0] if len(grades) == 1 else None


def rank(grade: Quality | None) -> int:
    return LEVELS.index(grade) if grade else len(LEVELS)


def accepts(minimum: Quality | None, found: Quality | None) -> bool:
    return rank(found) <= rank(minimum)
