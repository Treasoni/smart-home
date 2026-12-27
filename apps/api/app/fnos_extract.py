"""Conservative recognition of a single movie or episode in a share manifest."""
import re
import unicodedata
from dataclasses import replace
from pathlib import PurePosixPath

from . import catalog, fnos_acquire, fnos_drive, fnos_sources
from .fnos_catalog import Card
from .transfer_types import root_names


_BONUS = re.compile(r"混剪|解说|番外|彩蛋|片段|特典|幕后|样片|片花|特别篇|"
                    r"(?<![a-z])(?:sample|extra|preview|trailer|teaser|bonus|special|recap|featurette)s?\d*(?![a-z])", re.I)
_SEASON = re.compile(r"(?<!\w)(?:s(?:eason)?\s*(\d{1,4})|第\s*(\d{1,4})\s*季)(?!\w)")
_EPISODE = re.compile(r"(?<!\w)(?:e(?:p(?:isode)?)?\s*(\d{1,5})|第\s*(\d{1,5})\s*集)(?!\w)")
_CHINESE = re.compile(r"第\s*([一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])\s*([季集])")
# Unexplained words or numbers could be a different title, sequel or second episode.
_QUALITY = re.compile(r"(?:480|576|720|1080|1440|2160|4320)[ip]|[248]k|uhd|hd|fhd|"
                      r"web|dl|webdl|webrip|bluray|blu|ray|bdrip|remux|hdr10|hdr|sdr|dv|"
                      r"[xh]26[45]|av1|hevc|avc|aac|dts|flac|atmos|10bit|60fps|"
                      r"高清|超清|蓝光|正片|国语|粤语|中字|中文字幕|简中|繁中|中英双字|双语")


def _safe(part: str) -> bool:
    normalized = unicodedata.normalize("NFKC", part)
    return bool(root_names([normalized]) and normalized == normalized.strip()
                and not normalized.startswith(".") and not normalized.endswith(".")
                and not re.search(r'[:*?"<>|]', normalized))


def _chinese_number(match: re.Match) -> str:
    number, label = match.groups()
    digits = "零一二三四五六七八九"
    tens, sep, units = number.partition("十")
    value = (digits.index(tens or "一") * 10 + digits.index(units or "零")) if sep else digits.index(number)
    return f"第{value}{label}"


def _tokens(part: str) -> str:
    # Split adjoining markers before folding punctuation. S02E13 and 第2季第13集
    # each become two independent tokens, even immediately after a Chinese title.
    text = _CHINESE.sub(_chinese_number, unicodedata.normalize("NFKC", part).casefold())
    text = re.sub(r"(?<=季)(?=[全合]集)", " ", text)
    text = re.sub(r"(?<!\w)([hx])[.](26[45])(?!\w)", r"\1\2", text)
    return catalog._text(re.sub(r"(?<![a-z])(?=s(?:eason)?\d+|e(?:p)?\d+|第\s*\d+\s*[季集])", " ", text))


def _numbers(pattern: re.Pattern, text: str) -> list[int]:
    return [int(a or b) for a, b in pattern.findall(text)]


def suggested_name(card: Card, file: fnos_drive.File) -> str | None:
    """Return a safe basename, or None when any identity evidence conflicts.

    A different name is a requirement on the destination, never permission to
    move a bare episode into a flat library or to rename a file in place.
    """
    path = file.path or file.name
    parts = path.split("/")
    suffix = PurePosixPath(file.name).suffix
    title = _tokens(card.title)
    if (not card.year or not title or type(file.size) is not int or file.size <= 0
            or len(path) > 512 or len(parts) > fnos_drive.MAX_DEPTH + 1
            or parts[-1] != file.name or suffix.lower() not in fnos_sources._VIDEO
            or not all(map(_safe, parts)) or catalog.EXTRA.search(path) or _BONUS.search(path)):
        return None
    if card.kind == "tv" and (not card.season or not card.episode):
        return None

    parts[-1] = PurePosixPath(file.name).stem
    named = dated = False
    seasons = set()
    for i, part in enumerate(parts):
        leaf = i == len(parts) - 1
        text = " " + _tokens(part) + " "
        if f" {title} " in text:
            named = True
            text = text.replace(f" {title} ", " ", 1)
        dates = set(fnos_sources._YEAR.findall(text))
        if dates and dates != {card.year}:
            return None
        text = fnos_sources._YEAR.sub(" ", text)
        declared = _numbers(_SEASON, text)
        seasons.update(declared)
        episodes = _numbers(_EPISODE, text)
        text = _EPISODE.sub(" ", _SEASON.sub(" ", text)).strip()
        words = text.split()
        if leaf and card.kind == "tv" and not episodes and words and re.fullmatch(r"\d{1,3}", words[0]):
            episodes = [int(words.pop(0))]
        if episodes != ([card.episode] if leaf and card.kind == "tv" else []):
            return None
        # Generic outer folders are allowed, but cannot supply identity evidence.
        if not all(_QUALITY.fullmatch(word) or not leaf and word in {"合集", "全集"} for word in words):
            if leaf or named or dates or declared or re.search(r"第.{1,10}[季集]|season", text):
                return None
        dated |= bool(dates)

    if not named or not dated or seasons != ({card.season} if card.kind == "tv" else set()):
        return None
    if fnos_acquire.match(card, file):
        return file.name
    if card.kind != "tv" or not _safe(card.title):
        return None
    canonical = f"{card.title}.{card.year}.S{card.season:02d}E{card.episode:02d}{suffix}"
    if len(canonical.encode()) > 255 or not fnos_acquire.match(card, replace(file, name=canonical, path=canonical)):
        return None
    return canonical


def matches(card: Card, file: fnos_drive.File) -> bool:
    """Only names that retain identity after a plain, unrenamed move."""
    return suggested_name(card, file) == file.name
