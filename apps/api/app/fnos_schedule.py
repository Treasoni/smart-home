"""Complete, date-aware regular-episode directories for the fnOS wall."""
import asyncio
import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from time import monotonic

import httpx2 as httpx

from . import fnos_catalog, fnos_proxy, providers

MAX_SEASONS = 120
MAX_EPISODES = 6000
_PARALLEL = 4
_ORIGIN = "https://api.themoviedb.org/3/tv"
_BEIJING = timezone(timedelta(hours=8))
_SAMPLES = {"sample-orbit": (13, 13), "sample-rain": (4,), "sample-bamboo": (6, 3)}


def _today() -> date:
    return datetime.now(_BEIJING).date()


@dataclass(frozen=True)
class Episode:
    season: int
    episode: int
    air_date: str | None

    @property
    def aired(self) -> bool:
        return bool(self.air_date and date.fromisoformat(self.air_date) <= _today())


def _example(card: fnos_catalog.Card, release: int) -> list[Episode]:
    if fnos_catalog.SAMPLE_TITLES.get(card.id) != (card.title, card.year) or card.id not in _SAMPLES:
        raise ValueError("示例剧集不存在")
    counts = _SAMPLES[card.id]
    today = _today()
    first = today - timedelta(days=sum(counts) + 1)
    episodes = []
    for season, total in enumerate(counts, 1):
        for number in range(1, total + 1):
            episodes.append(Episode(season, number, (first + timedelta(days=len(episodes))).isoformat()))
    # Only the local release switch advances the fixture, even after a long shutdown.
    episodes.append(Episode(len(counts), counts[-1] + 1, (today - timedelta(days=1)).isoformat() if release else None))
    if release >= 2:
        episodes.append(Episode(len(counts) + 1, 1, today.isoformat()))
    return episodes


def _number(value, *, minimum=1, maximum=2_147_483_647) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError
    return value


def _date(value) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError
    return value


def _seasons(card, series):
    if _number(series.get("id")) != card.number or series.get("adult", False) is not False:
        raise ValueError
    premiere = _date(series.get("first_air_date"))
    if card.year and (not premiere or premiere[:4] != card.year):
        raise ValueError
    rows = series.get("seasons")
    if not isinstance(rows, list) or len(rows) > MAX_SEASONS + 1:
        raise ValueError
    seasons = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError
        season = _number(row.get("season_number"), minimum=0, maximum=9999)
        if not season:  # TMDB season zero is specials, not the main show.
            continue
        if season in seasons:
            raise ValueError
        count = _number(row.get("episode_count"), minimum=0, maximum=MAX_EPISODES)
        seasons[season] = (_number(row.get("id")), count)
    if not seasons or len(seasons) > MAX_SEASONS or len({n for n, _ in seasons.values()}) != len(seasons):
        raise ValueError
    total = sum(count for _, count in seasons.values())
    if (not 0 < total <= MAX_EPISODES
            or _number(series.get("number_of_seasons", len(seasons))) != len(seasons)
            or _number(series.get("number_of_episodes", total)) != total):
        raise ValueError
    return seasons


def _episodes(card, season, expected, data):
    season_id, count = expected
    rows = data.get("episodes")
    if (_number(data.get("season_number")) != season or _number(data.get("id")) != season_id
            or not isinstance(rows, list) or len(rows) != count):
        raise ValueError
    entries = {}
    for row in rows:
        if (not isinstance(row, dict) or _number(row.get("season_number")) != season
                or _number(row.get("show_id", card.number)) != card.number):
            raise ValueError
        number = _number(row.get("episode_number"), maximum=99999)
        if number in entries:
            raise ValueError
        entries[number] = Episode(season, number, _date(row.get("air_date")))
    # Preserve actual episode numbers, including gaps in a broadcaster's numbering.
    return [entries[n] for n in sorted(entries)]


def _client():
    if proxy := fnos_proxy.proxy():
        return httpx.AsyncClient(proxy=proxy, trust_env=False, follow_redirects=False,
                                 timeout=5, headers={"Accept-Encoding": "identity"})
    return providers._client()


# Successful pages of long shows survive a subsequent timeout. Cache only
# validated regular-episode numbers and dates, never raw responses or tokens.
_pages: OrderedDict[tuple, tuple[float, tuple[Episode, ...]]] = OrderedDict()


async def _fetch(card, token):
    async with asyncio.timeout(25), _client() as client:
        async def get(path):
            url = f"{_ORIGIN}/{card.number}{path}?language=zh-CN"
            if re.fullmatch(r"[0-9a-fA-F]{32}", token):
                return await providers._json(client, "GET", url + "&api_key=" + token, follow_redirects=False)
            return await providers._json(client, "GET", url, headers={"Authorization": f"Bearer {token}"},
                                         follow_redirects=False)

        seasons = _seasons(card, await get(""))
        numbers = sorted(seasons)
        large = len(numbers) > 12 or sum(n for _, n in seasons.values()) > 1000
        scope = card.number, card.year, hashlib.sha256(token.encode()).digest()

        async def page(number):
            key = scope, number, seasons[number]
            cached = _pages.get(key) if large else None
            if cached and cached[0] > monotonic():
                return cached[1]
            data = await get(f"/season/{number}")
            if not isinstance(data, dict):
                raise ValueError
            rows = tuple(_episodes(card, number, seasons[number], data))
            if large:
                # Keep enough time for the worker's two-minute retry interval.
                _pages[key] = monotonic() + 600, rows
                _pages.move_to_end(key)
                while len(_pages) > MAX_SEASONS * 2 or sum(len(v[1]) for v in _pages.values()) > 3 * MAX_EPISODES:
                    _pages.popitem(last=False)
            return rows

        episodes = []
        # Never publish a partial directory or schedule phantom gaps on failure.
        for start in range(0, len(numbers), _PARALLEL):
            group = numbers[start:start + _PARALLEL]
            pages = await asyncio.gather(*(page(n) for n in group), return_exceptions=True)
            for rows in pages:
                if not isinstance(rows, tuple):
                    raise ValueError
                episodes.extend(rows)
        # Once complete, only the shorter directory cache should govern freshness.
        if large:
            for number in numbers:
                _pages.pop((scope, number, seasons[number]), None)
        return episodes


# Cache successful complete lists only. Re-evaluate aired at each use, including midnight.
_cache: OrderedDict[tuple, tuple[float, tuple[Episode, ...]]] = OrderedDict()


async def schedule(card: fnos_catalog.Card, token: str, release: int = 0) -> list[Episode]:
    if card.kind != "tv" or type(release) is not int or release < 0:
        raise ValueError("请指定剧集")
    if card.id in fnos_catalog.EXAMPLES:
        return _example(card, release)
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
        raise ValueError("请先配置 TMDB")
    key = (card.number, card.year, hashlib.sha256(token.encode()).digest())
    cached = _cache.get(key)
    if cached and cached[0] > monotonic():
        return list(cached[1])
    try:
        episodes = await _fetch(card, token)
    except providers._FAILURES:
        raise ValueError("暂时无法核对完整的 TMDB 剧集目录") from None
    _cache[key] = monotonic() + 120, tuple(episodes)
    _cache.move_to_end(key)
    if len(_cache) > 32:
        _cache.popitem(last=False)
    return episodes
