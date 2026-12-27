"""Official trailer metadata. Playback stays in the provider's embedded player."""
import asyncio
import http.client
import re
from time import monotonic

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import cinema, fnos_picks
from .fnos_requests import guard_action

family = APIRouter(prefix="/api/cinema")
_CURATED = {film.id for film in fnos_picks.SELECTION.items}
# Only published trailer IDs for the built-in collection. No third-party
# requests for these when TMDB is disabled, until the viewer presses play.
PRESETS = {
    "movie-693134": "Way9Dexny3w",  # Dune: Part Two, Warner Bros. Pictures
    "movie-129": "GAp2_0JJskk",     # Spirited Away, GKIDS
    "movie-157336": "2LqzF5WauAw",  # Interstellar, Paramount
    "movie-354912": "xlnPHQ3TLX8",  # Coco, Pixar
    "movie-671": "l91Km49W9qI",     # Harry Potter and the Philosopher's Stone, Wizarding World
    "movie-27205": "Qwe6qXFTdgc",   # Inception, Warner Bros. Entertainment
    "movie-372058": "ayi6VfCKBcA",  # Your Name, Crunchyroll
    "movie-76600": "d9MyW72ELq0",   # Avatar: The Way of Water, Avatar
    "movie-508442": "omcv4RdZg9M",  # Soul, Disney Pixar UK
    "movie-496243": "isOGD_7hNIY",  # Parasite, NEON
    "movie-329865": "tFMo3UJ4B4g",  # Arrival, Paramount
    "movie-140300": "10r9ozshGVE",  # Kung Fu Panda 3, Peacock Kids
    "movie-361743": "qSqVVswa420",  # Top Gun: Maverick, Paramount
    "movie-545611": "wxN1T1uxQ2g",  # Everything Everywhere All at Once, A24
    "movie-550": "BdJKm16Co6M",     # Fight Club, TMDB movie videos example
    "tv-66732": "qHRkh2wH39E",      # Stranger Things, Netflix Philippines
    "tv-1396": "XZ8daibM3AE",       # Breaking Bad, Sony Pics at Home UK
    "tv-100088": "uLtkt8BonwM",     # The Last of Us, Max
    "tv-87108": "s9APLXM9Ei8",      # Chernobyl, HBO
    "tv-1399": "BpJYNVhGf1s",       # Game of Thrones, TMDB series videos example
    "tv-1429": "HJaUvV9Hwgs",       # Attack on Titan, Crunchyroll Dubs
}
_KEYS = {"YouTube": r"[a-zA-Z0-9_-]{11}", "Vimeo": r"[1-9][0-9]{0,11}"}


class Title(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=r"^(?:movie|tv)-[1-9][0-9]{0,9}$")


async def _page(film: str, language: str, token: str):
    kind, number = film.split("-")
    path = f"/3/{kind}/{number}/videos?language={language}"
    try:
        async with asyncio.timeout(6):
            data = await asyncio.to_thread(cinema._payload, path, token)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return None
    if type(data.get("id")) is not int or data["id"] != int(number):
        return None
    return data["results"]


def _select(rows, token):
    # Never forward free-form upstream titles, URLs, or HTML. The site and key
    # are sufficient for the browser to build a URL on one of two fixed hosts.
    choices = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("official") is not True:
            continue
        lang, kind = row.get("iso_639_1"), row.get("type")
        site, key = row.get("site"), row.get("key")
        if (lang not in ("zh", "en") or kind not in ("Trailer", "Teaser")
                or not isinstance(site, str) or site not in _KEYS
                or not isinstance(key, str) or not re.fullmatch(_KEYS[site], key) or token in key):
            continue
        rank = (lang != "zh", kind != "Trailer")
        choices[site, key] = min(rank, choices.get((site, key), rank))
    items, counts = [], {}
    for (site, key), (english, teaser) in sorted(choices.items(), key=lambda x: x[1])[:4]:
        name = ("英文" if english else "中文") + ("先导预告" if teaser else "正式预告")
        counts[name] = counts.get(name, 0) + 1
        if counts[name] > 1:
            name += f" {counts[name]}"
        items.append({"site": site, "key": key, "name": name})
    return items


def _fallback(film, status):
    if key := PRESETS.get(film):
        return {"status": "found", "items": [{"site": "YouTube", "key": key, "name": "官方预告"}]}
    return {"status": status, "items": []}


class Trailers:
    """Small in-memory cache scoped to one configuration, discarded on edits."""

    def __init__(self, token: str):
        self.token = token
        self.cache = {}
        self.locks = [asyncio.Lock() for _ in range(3)]

    async def get(self, film: str):
        if not self.token:
            return _fallback(film, "unconfigured")
        # Both languages load concurrently. Coalesce requests for the same ID
        # and bound the household's simultaneous lookups without a per-ID lock map.
        try:
            async with asyncio.timeout(7), self.locks[hash(film) % len(self.locks)]:
                cached = self.cache.get(film)
                if cached and cached[0] > monotonic():
                    return cached[1]
                pages = await asyncio.gather(*(_page(film, lang, self.token) for lang in ("zh-CN", "en-US")))
                items = _select((row for page in pages if page for row in page), self.token)
                if not items and None in pages:
                    return _fallback(film, "error")
                result = {"status": "found", "items": items} if items else _fallback(film, "empty")
                if len(self.cache) >= 256:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[film] = monotonic() + cinema.CACHE_SECONDS, result
                return result
        except TimeoutError:
            return _fallback(film, "error")


@family.post("/trailer")
async def trailer(request: Request, response: Response, query: Title):
    guard_action(request, "trailer")
    response.headers["Cache-Control"] = "private, no-store"
    state = request.app.state
    if query.id not in state.jobs.seen and query.id not in _CURATED:
        raise HTTPException(404, "请先在影视墙查找这部影片")
    current = state.trailers
    result = await current.get(query.id)
    if current is not state.trailers:
        raise HTTPException(409, "影视资料设置已更新，请重新查看预告片")
    return result
