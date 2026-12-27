"""Read one fnOS library through its Emby-compatible API. fnOS owns directory scanning."""
import asyncio
import ipaddress
import re
from uuid import uuid4

import httpx2
from pydantic import Field, field_validator

from . import fnos, fnos_catalog as catalog, providers

_PAGE = 100
_MAX_PAGES = 100
_UNAVAILABLE = "飞牛影视查库失败，请核对兼容接口、证书和账号权限"
_FAILURES = (ValueError, OSError, RecursionError, OverflowError, httpx2.HTTPError, httpx2.InvalidURL)


def _origin(raw: str) -> str:
    link = providers._link(raw)
    if (not link or link.scheme != "https" or link.path not in ("", "/", "/v", "/v/")
            or "?" in raw or "#" in raw or not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", link.netloc)):
        raise ValueError("请填写飞牛 NAS 的 HTTPS 地址")
    try:
        ip = ipaddress.ip_address(link.hostname)
    except ValueError:
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", link.hostname):
            raise ValueError("请检查飞牛地址") from None
    else:
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise ValueError("请检查飞牛地址")
    host = f"[{link.hostname}]" if ":" in link.hostname else link.hostname
    port = f":{link.port}" if link.port not in (None, 443) else ""
    if link.netloc.lower() != host + (f":{link.port}" if link.port else ""):
        raise ValueError("请检查飞牛地址")
    return f"https://{host}{port}"


class Config(fnos.Record):
    url: str = Field(max_length=1024)
    token: str = Field(min_length=1, max_length=4096, repr=False)
    library_id: fnos.Guid

    @field_validator("url")
    @classmethod
    def url_root(cls, value):
        return _origin(value)

    @property
    def home_url(self):
        return self.url + "/v/"


class _Session(fnos.Record):
    """Opaque to callers. Preserve the authenticated user and device across restarts."""
    origin: str
    user: fnos.Guid
    device: fnos.Guid
    access: str = Field(pattern=r"^[A-Za-z0-9._~+-]{1,2048}={0,2}$", repr=False)


def _client():
    return providers._client()


def _identify(device: str) -> dict:
    claim = f'Emby Client="Smart Home", Device="Server", DeviceId="{device}", Version="1.0"'
    return {"Authorization": claim, "X-Emby-Authorization": claim}


async def authorize(url: str, username: str, password: str) -> str:
    """Exchange credentials once. Only the session is returned for encrypted storage."""
    try:
        origin = _origin(url)
        if not username.strip() or not password:
            raise ValueError
        device = uuid4().hex
        async with asyncio.timeout(8), _client() as client:
            data = await providers._json(
                client, "POST", origin + "/emby/Users/AuthenticateByName", headers=_identify(device),
                json={"Username": username.strip(), "Pw": password}, follow_redirects=False,
            )
        user = data.get("User")
        if (not isinstance(user, dict) or data.get("AccessToken") == password
                or user.get("Id") == password):
            raise ValueError
        return _Session(origin=origin, user=user.get("Id"), device=device, access=data.get("AccessToken")).model_dump_json()
    except _FAILURES:
        raise ValueError("无法登录飞牛影视，请检查 HTTPS 地址、影视账号和兼容接口") from None


async def _open(client, url, token):
    origin = _origin(url)
    stored = token.startswith("{")
    if stored:
        session = _Session.model_validate_json(token)
        if session.origin != origin:
            raise ValueError
    else:
        # Some compatible deployments provide a user token directly.
        session = _Session(origin=origin, user="me", device="smart-home", access=token)
    headers = {**_identify(session.device), "X-Emby-Token": session.access}
    if not stored:
        me = await providers._json(client, "GET", origin + "/emby/Users/Me", headers=headers, follow_redirects=False)
        session = _Session(origin=origin, user=me.get("Id"), device=session.device, access=token)
    base = origin + "/emby/Users/" + session.user
    headers["Authorization"] += f', UserId="{session.user}"'
    headers["X-Emby-Authorization"] = headers["Authorization"]
    data = await providers._json(client, "GET", base + "/Views", headers=headers, follow_redirects=False)
    rows = data.get("Items")
    total = data.get("TotalRecordCount", 0 if not isinstance(rows, list) else len(rows))
    if (not isinstance(rows, list) or len(rows) > 250 or type(total) is not int or total != len(rows)
            or data.get("StartIndex", 0) != 0):
        raise ValueError
    views = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError
        guid, title = row.get("Id"), providers._label(row.get("Name"))
        if (not isinstance(guid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", guid)
                or not title or guid in views or session.access in guid or session.access in title):
            raise ValueError
        if (row.get("CollectionType") in (None, "", "mixed", "movies", "tvshows")
                and row.get("PlayAccess", "Full") == "Full"):
            views[guid] = title
    return headers, base, views


async def libraries(url: str, token: str) -> list[dict]:
    try:
        async with asyncio.timeout(8), _client() as client:
            _, _, views = await _open(client, url, token)
            return [{"id": guid, "name": title} for guid, title in views.items()]
    except _FAILURES:
        raise ValueError(_UNAVAILABLE) from None


async def _rows(client, base, headers, views, **params):
    rows = {}
    expected = None
    for _ in range(_MAX_PAGES):
        offset = len(rows)
        page = await providers._json(
            client, "GET", base + "/Items", headers=headers, follow_redirects=False,
            params={**params, "Limit": _PAGE, "StartIndex": offset, "EnableImages": False,
                    "EnableUserData": False, "Fields": "ProviderIds,ParentId,PlayAccess"},
        )
        total, items = page.get("TotalRecordCount"), page.get("Items")
        if (not isinstance(items, list) or len(items) > _PAGE or type(total) is not int
                or not offset + len(items) <= total <= _MAX_PAGES * _PAGE
                or page.get("StartIndex", offset) != offset or expected is not None and expected != total):
            raise ValueError
        expected = total
        for row in items:
            if not isinstance(row, dict):
                raise ValueError
            guid = row.get("Id")
            if not isinstance(guid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", guid) or guid in rows:
                raise ValueError
            # A public route must never reflect an account, library or login secret.
            if (guid in views or guid in (base.rsplit("/", 1)[-1], params["ParentId"])
                    or headers["X-Emby-Token"] in guid):
                raise ValueError
            rows[guid] = row
        if len(rows) == total:
            return rows.values()
        if not items:
            raise ValueError
    raise ValueError


def _readable(row):
    return (row.get("PlayAccess") == "Full" and row.get("LocationType") != "Virtual"
            and not any(row.get(flag) for flag in ("IsVirtualItem", "IsMissing", "IsMissingEpisode", "IsPlaceHolder")))


def _item(row, library):
    if (row.get("Type") not in ("Movie", "Series")
            or row.get("TopParentId", row.get("ParentId", library)) != library):
        raise ValueError
    ids = row.get("ProviderIds", {})
    if not isinstance(ids, dict):
        raise ValueError
    values = {str(value) for key, value in ids.items() if key.lower() == "tmdb"}
    if len(values) > 1 or any(not re.fullmatch("[1-9][0-9]{0,9}", v) for v in values):
        raise ValueError
    tmdb = next(iter(values), "")
    year = row.get("ProductionYear")
    return fnos.Item(guid=row["Id"], kind="movie" if row["Type"] == "Movie" else "tv",
                     title=row.get("Name"), tmdb_id=int(tmdb) if tmdb else None,
                     year=str(year) if year else None, readable=bool(year) and _readable(row))


async def _snapshot(config, targets):
    async with asyncio.timeout(15), _client() as client:
        headers, base, views = await _open(client, config.url, config.token)
        if config.library_id not in views:
            raise ValueError
        # Search hits alone cannot prove absence. Validate a complete, scoped
        # movie/series index first and expand only requested series.
        rows = await _rows(client, base, headers, views, ParentId=config.library_id, Recursive=True,
                           IncludeItemTypes="Movie,Series", CollapseBoxSetItems=False, SortBy="SortName")
        items = []
        for row in rows:
            title = _item(row, config.library_id)
            if title.readable and title.kind == "tv" and title.tmdb_id in targets:
                episodes = []
                for ep in await _rows(client, base, headers, views, ParentId=title.guid,
                                      Recursive=True, IncludeItemTypes="Episode"):
                    if (ep.get("Type") != "Episode" or ep.get("SeriesId") != title.guid
                            or ep.get("TopParentId", config.library_id) != config.library_id):
                        raise ValueError
                    episodes.append(fnos.Episode(guid=ep["Id"], season=ep.get("ParentIndexNumber"),
                                                 episode=ep.get("IndexNumber"), readable=_readable(ep)))
                title = title.model_copy(update={"episodes": tuple(episodes), "episodes_complete": True})
            items.append(title)
        return fnos.Snapshot(library_id=config.library_id, visible=True, complete=True,
                             detail_supported=True, items=tuple(items))


async def probe(config: Config) -> None:
    try:
        await _snapshot(config, set())
    except _FAILURES:
        raise ValueError(_UNAVAILABLE) from None


def _result(match, episodes=()):
    result = catalog._result(match, episodes)
    if match.status != "present" or match.entry != "detail":
        return result
    # Only expose routes observed in the fnOS web player. Other compatible
    # servers can return opaque IDs that are valid for matching but not navigation.
    route = re.fullmatch(r"/v/(movie|tv|tv/episode)/([a-fA-F0-9]{32})", match.detail_path or "")
    if not route:
        return dict(result, entry="home", reason="已核对入库，请从飞牛影视首页搜索片名")
    result["detail_path"] = route[0]
    if route[1] != "tv":
        result["play_path"] = "/v/video/" + route[2]
    return result


def _check(snapshot, card):
    if card.id in catalog.EXAMPLES or not card.year:
        return catalog._result(fnos.unknown("请使用带有年份的 TMDB 条目核对真实片库"))
    if snapshot is None:
        return catalog._result(fnos.unknown(_UNAVAILABLE))
    if card.kind == "tv" and card.episode is None:
        match = fnos.lookup(snapshot, fnos.Series(kind="tv", tmdb_id=card.number, title=card.title, year=card.year))
        if match.status == "present":
            show = next(i for i in snapshot.items if i.kind == "tv" and i.tmdb_id == card.number)
            return _result(match, show.episodes)
    else:
        match = fnos.lookup(snapshot, fnos.Target(
            kind=card.kind, tmdb_id=card.number, title=card.title, year=card.year,
            season=card.season, episode=card.episode,
        ))
    return _result(match)


async def availability(config: Config, batch: catalog.Batch) -> dict:
    real = [c for c in batch.targets if c.id not in catalog.EXAMPLES and c.year]
    snapshot = None
    if real:
        try:
            snapshot = await _snapshot(config, {card.number for card in real if card.kind == "tv"})
        except _FAILURES:
            pass  # Never interpret partial, denied or stale results as a missing episode.
    results = [_check(snapshot, card) for card in batch.targets]
    data = {"mode": "live", "configured": True, "results": results}
    if any(item["status"] == "present" for item in results):
        data["home_url"] = config.home_url
    return data
