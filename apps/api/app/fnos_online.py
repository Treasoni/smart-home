"""Household online playback from explicit, administrator-tested JSON feeds.

A TVBox subscription is data. Only compatible CMS endpoints are imported. No
Spider, JS, jar, player-parse endpoint or media URL ever runs on the server.
"""
import asyncio
import json
from itertools import zip_longest
from typing import Literal
from urllib.parse import urljoin

import httpx2
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_sites, native, providers, settings
from .fnos_requests import Revision, _current, guard_action

admin = APIRouter(prefix="/fnos/online")
family = APIRouter(prefix="/api/cinema")
_KEY = "FNOS_ONLINE_CMS"
_MAX = providers.MAX_CMS
_SOURCE_SECONDS = 5


class Edit(Revision):
    enabled: bool
    urls: list[str] = Field(max_length=_MAX, repr=False)


class Title(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")
    original: str = Field(default="", max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$")
    year: str = Field(default="", pattern=r"^([0-9]{4})?$")
    kind: Literal["movie", "tv"] | None = None


def _url(raw):
    if not isinstance(raw, str) or not providers._link(raw) or "#" in raw:
        raise ValueError
    base, query, value = raw.partition("?")
    return fnos_sites.public_url(base) + query + value


async def _json(url):
    response = await fnos_sites.fetch(url)
    data = json.loads(response.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError
    return data


def _rows(data):
    if data.get("code", 1) not in (1, "1") or not isinstance(data.get("list"), list):
        raise ValueError
    rows = [item for item in data["list"][:50] if isinstance(item, dict)
            and ("vod_id" in item or "vod_name" in item)]
    if data["list"] and not rows:
        raise ValueError
    return rows


async def _read(_client, endpoint, **params):
    return _rows(await _json(str(endpoint.copy_merge_params(params))))


async def _probe(url):
    try:
        await _read(None, httpx2.URL(url), ac="list")
        return url
    except providers._FAILURES:
        return None


async def _import(address):
    try:
        url = _url(address.strip())
    except ValueError:
        return []
    try:
        data = await _json(url)
    except providers._FAILURES:
        data = {}
    if "sites" not in data:
        try:
            _rows(data)
            return [url]
        except ValueError:
            return [url] if await _probe(url) else []
    if not isinstance(data["sites"], list):
        return []
    candidates = []
    for site in data["sites"][:100]:
        if not isinstance(site, dict) or str(site.get("type", 1)) != "1":
            continue
        api = site.get("api")
        if not isinstance(api, str) or not api.startswith(("https://", "./", "/")) or api.startswith("//"):
            continue
        try:
            value = _url(urljoin(url, api))
        except ValueError:
            continue
        if value not in candidates:
            candidates.append(value)
        if len(candidates) == _MAX:
            break
    return [s for s in await asyncio.gather(*(_probe(c) for c in candidates)) if s]


def _saved(store):
    return json.loads(store.values.get(_KEY) or "[]")


@admin.get("")
async def status(request: Request):
    store = request.app.state.setup
    urls = _saved(store)
    return dict(revision=store.revision, enabled=bool(urls), count=len(urls))


@admin.post("")
async def configure(request: Request, edit: Edit):
    store = request.app.state.setup
    _current(request, edit)
    if edit.enabled != bool(edit.urls):
        raise HTTPException(422, "请填写 1 至 4 个 HTTPS 片源地址，停用时请清空地址。")
    urls = []
    if edit.enabled:
        try:
            with settings.using(store.values):
                async with asyncio.timeout(14):
                    groups = await asyncio.gather(*(_import(s) for s in dict.fromkeys(edit.urls)))
        except TimeoutError:
            raise HTTPException(422, "片源检查超时，请检查网络或代理。已保存的片源未更改。") from None
        for i, group in enumerate(groups, 1):
            if not group:
                raise HTTPException(422, f"第 {i} 个地址无法读取兼容片源。请用公网 HTTPS 的 MacCMS JSON 接口"
                                         "或含 type 1 接口的 TVBox 订阅，检查网络和授权。原设置已保留。")
        # Give each submitted source a slot before taking extra sites from a large subscription.
        urls = list(dict.fromkeys(group[i] for i in range(_MAX) for group in groups if i < len(group)))[:_MAX]
    async with store.lock:
        _current(request, edit)
        store.save({_KEY: json.dumps(urls) if urls else ""})
        request.app.state.native.reset_sources()
        message = (f"已验证并保存 {len(urls)} 个在线片源，可到影视墙选「在线观影」。"
                   if urls else "已停用在线片源。")
        return dict(revision=store.revision, enabled=bool(urls), count=len(urls), message=message)


def _choices(matches, page):
    # Keep the previous best page intact (up to 200 episodes) and reserve
    # a full alternate page, so later episodes can also switch lines.
    items = providers._result(matches, len(matches)).items
    limit = page * _MAX
    if len(items) <= limit:
        return items
    choices = items[:page]
    lines = {}
    for item in items[page:]:
        lines.setdefault(item.provider, []).append(item)
    backup = next((line for name, line in lines.items() if name != choices[0].provider), None)
    if backup:
        choices.extend(backup[:page])
        del backup[:page]
    # Distribute the remaining slots across every line, in relevance order.
    for batch in zip_longest(*lines.values()):
        choices.extend(item for item in batch if item is not None)
        if len(choices) >= limit:
            break
    return choices[:limit]


@family.post("/online")
async def online(request: Request, query: Title):
    guard_action(request, "online")
    store = request.app.state.setup
    urls = _saved(store)
    if not urls:
        return {"status": "unconfigured", "items": []}
    with settings.using(store.values):
        # Wait for all sources within the same budget. A fast low-quality
        # result must not cancel a slower high-quality one.
        groups = await asyncio.gather(*(
            providers._cms(url, query, i, read_rows=_read, timeout=_SOURCE_SECONDS)
            for i, url in enumerate(urls, 1)
        ))
    if urls != _saved(store):
        raise HTTPException(409, "在线片源已更新，请重新搜索。")
    if all(group is None for group in groups):
        return {"status": "error", "items": []}
    # The family listener only exposes playback choices. Drop credentials echoed
    # by a CMS even when a different endpoint supplied that credential.
    secrets = [v for url in urls for _, v in httpx2.URL(url).params.multi_items() if len(v) >= 8]
    matches = [pair for group in groups if group for pair in group if pair[1].url.startswith("https://")]
    matches = providers._without_credentials(matches, secrets)
    items = []
    for row in _choices(matches, 20 if query.kind == "movie" else 200):
        item = {"provider": row.provider, "label": row.label, "url": row.url}
        if row.quality is not None:
            item["quality"] = row.quality
        items.append(item)
    # Authorize only the final, credential-filtered selection. Never fetch video here.
    request.app.state.native.allow(native.audience(request), (item["url"] for item in items))
    return {"status": "found" if items else "empty", "items": items}
