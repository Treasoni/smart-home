import asyncio
import http.client
import json
import re
from itertools import zip_longest
from math import ceil
from time import monotonic
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .settings import setting
from . import fnos_proxy

router = APIRouter(prefix="/api/cinema", tags=["cinema"])
Kind = Literal["movie", "tv"]
GENRES = {
    28: "动作", 12: "冒险", 16: "动画", 35: "喜剧", 80: "犯罪", 99: "纪录",
    18: "剧情", 10751: "家庭", 14: "奇幻", 36: "历史", 27: "恐怖", 10402: "音乐",
    9648: "悬疑", 10749: "爱情", 878: "科幻", 10770: "电视电影", 53: "惊悚",
    10752: "战争", 37: "西部", 10759: "动作冒险", 10762: "儿童", 10763: "新闻",
    10764: "真人秀", 10765: "科幻奇幻", 10766: "肥皂剧", 10767: "脱口秀",
    10768: "战争政治",
}
MAX_RESPONSE_BYTES = 1024 * 1024
CACHE_SECONDS = 900
RETRY_SECONDS = 20


class TMDBStatus(ValueError):
    """Only the HTTP number is safe to surface. URLs and response bodies may contain keys."""

    def __init__(self, status: int):
        self.status = status
        super().__init__("TMDB request failed")


class Film(BaseModel):
    id: str
    kind: Kind
    title: str
    original: str
    year: str
    released: str = Field(default="", exclude=True)
    genres: list[str]
    overview: str
    rating: float | None
    poster: str | None
    backdrop: str | None


class Trending(BaseModel):
    source: Literal["tmdb", "unconfigured"]
    items: list[Film]


def _text(value: object) -> str:
    # JSON may contain unpaired surrogates that cannot be sent as UTF-8.
    if not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value):
        return ""
    return value.strip()


def _image(path: object, size: str) -> str | None:
    if isinstance(path, str) and re.fullmatch(r"/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", path):
        return f"https://image.tmdb.org/t/p/{size}{path}"
    return None


def _films(rows: list, kind: Kind) -> list[Film]:
    name, date = ("title", "release_date") if kind == "movie" else ("name", "first_air_date")
    films = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("adult") is not False:
            continue
        if row.get("media_type", kind) != kind:
            continue
        number = row.get("id")
        title = _text(row.get(name))
        if type(number) is not int or number <= 0 or number in seen or not title:
            continue
        seen.add(number)
        released = _text(row.get(date))
        ids = row.get("genre_ids")
        genres = []
        if isinstance(ids, list):
            genres = [GENRES[g] for g in ids if type(g) is int and g in GENRES]
        score, votes = row.get("vote_average"), row.get("vote_count")
        rated = type(score) in (float, int) and 0 < score <= 10 and type(votes) is int and votes > 0
        films.append(Film(
            id=f"{kind}-{number}", kind=kind, title=title,
            original=_text(row.get(f"original_{name}")) or title,
            year=released[:4] if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", released) else "",
            released=released if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", released) else "",
            genres=genres, overview=_text(row.get("overview")),
            rating=round(score, 1) if rated else None,
            poster=_image(row.get("poster_path"), "w500"),
            backdrop=_image(row.get("backdrop_path"), "w1280"),
        ))
    return films


def _payload(path: str, token: str) -> dict:
    # A fixed HTTPS origin and no automatic redirects keep the bearer token on TMDB.
    connection = fnos_proxy.https("api.themoviedb.org")
    headers = {"Accept": "application/json"}
    if re.fullmatch(r"[0-9a-fA-F]{32}", token):
        path += ("&" if "?" in path else "?") + "api_key=" + token
    else:
        headers["Authorization"] = f"Bearer {token}"
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise TMDBStatus(response.status)
        body = response.read(MAX_RESPONSE_BYTES + 1)
    finally:
        connection.close()
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Oversized TMDB response")
    payload = json.loads(body)
    if (not isinstance(payload, dict) or payload.get("success") is False
            or not isinstance(payload.get("results"), list)):
        raise ValueError("Invalid TMDB response")
    return payload


def _request(path: str, token: str) -> list:
    rows = _payload(path, token)["results"]
    if rows and not any(isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0 for row in rows):
        raise ValueError("Invalid TMDB results")
    return rows


def _fetch(kind: Kind, token: str) -> list[Film]:
    return _films(_request(f"/3/trending/{kind}/week?language=zh-CN", token), kind)


class TitleSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")
    kind: Literal["all", "movie", "tv"] = "all"


@router.post("/search")
async def search(body: TitleSearch, request: Request, response: Response) -> Trending:
    """Search beyond the weekly lists. Never forward search terms to media providers here."""
    response.headers["Cache-Control"] = "private, no-store"
    token = request.app.state.trending.token
    if not token:
        return Trending(source="unconfigured", items=[])
    endpoint = "multi" if body.kind == "all" else body.kind
    query = urlencode({"query": body.query, "language": "zh-CN", "include_adult": "false"})
    try:
        async with asyncio.timeout(6):
            rows = await asyncio.to_thread(_request, f"/3/search/{endpoint}?{query}", token)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise HTTPException(503, "暂时无法搜索 TMDB") from None
    # Keep TMDB's ranking across movies and shows, excluding people.
    items = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = row.get("media_type") if body.kind == "all" else body.kind
        if kind in ("movie", "tv"):
            for film in _films([row], kind):
                items.setdefault(film.id, film)
    return Trending(source="tmdb", items=list(items.values()))


def _today(kind: Kind, token: str) -> list[Film]:
    return _films(_request(f"/3/trending/{kind}/day?language=zh-CN", token), kind)


class TrendingCache:
    def __init__(self, *, daily: bool = False):
        self.daily = daily
        self.token = setting("TMDB_READ_TOKEN").strip()
        self.lock = asyncio.Lock()
        self.expires = 0.0
        self.result: Trending | None = None

    async def get(self) -> Trending:
        if not self.token:
            return Trending(source="unconfigured", items=[])
        async with self.lock:
            if monotonic() >= self.expires:
                try:
                    async with asyncio.timeout(6):
                        fetch = _today if self.daily else _fetch
                        movies, shows = await asyncio.gather(
                            asyncio.to_thread(fetch, "movie", self.token),
                            asyncio.to_thread(fetch, "tv", self.token),
                        )
                    items = [item for pair in zip_longest(movies, shows) for item in pair if item]
                    self.result = Trending(source="tmdb", items=items) if items else None
                except (OSError, http.client.HTTPException, ValueError, RecursionError):
                    self.result = None
                self.expires = monotonic() + (CACHE_SECONDS if self.result else RETRY_SECONDS)
            if self.result is None:
                remaining = max(1, ceil(self.expires - monotonic()))
                raise HTTPException(503, "热门影视资料暂时不可用，请稍后再试",
                                    headers={"Retry-After": str(remaining)})
            return self.result


@router.get("/trending")
async def trending(request: Request) -> Trending:
    return await request.app.state.trending.get()
