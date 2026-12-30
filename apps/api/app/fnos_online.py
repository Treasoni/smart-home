"""Household online playback from explicit, administrator-tested subscriptions.

A TVBox subscription is data. Only compatible public endpoints are imported. No
Spider, JS, jar or player-parse endpoint ever runs on the server. Only media
selected from a verified search may use the separate, authenticated relay.
"""
import asyncio
import json
import secrets
from itertools import zip_longest
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_relay, native, providers, settings
from .fnos_requests import Revision, _current, guard_action
from . import fnos_tvbox as tvbox

admin = APIRouter(prefix="/fnos/online")
family = APIRouter(prefix="/api/cinema")
family.include_router(fnos_relay.router)
_KEY = "FNOS_ONLINE_CMS"
_MAX = providers.MAX_CMS
_SOURCE_SECONDS = 5
_PREVIEW_TTL = 300


class Preview(Revision):
    urls: list[Annotated[str, Field(max_length=4096)]] = Field(max_length=64, repr=False)
    upgrade: bool = False
    allow_http: bool = False
    public_dns: bool = False


class Edit(Preview):
    enabled: bool
    ticket: str = Field(default="", max_length=64, repr=False)
    selected: list[int] = Field(default_factory=list, max_length=_MAX)
    keep: list[int] | None = Field(default=None, max_length=_MAX)


class Title(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")
    original: str = Field(default="", max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$")
    year: str = Field(default="", pattern=r"^([0-9]{4})?$")
    kind: Literal["movie", "tv"] | None = None


def _saved(store):
    return json.loads(store.values.get(_KEY) or "[]")


@admin.get("")
async def status(request: Request):
    store = request.app.state.setup
    urls = _saved(store)
    return _status(store, urls)


def _status(store, urls):
    modes = [dict(http=s.allow_http, dns=s.public_dns) for s in map(tvbox.Source.decode, urls)]
    return dict(revision=store.revision, enabled=bool(urls), count=len(urls), modes=modes)


async def _inspect(request, edit):
    store = request.app.state.setup
    if edit.allow_http and edit.upgrade:
        raise HTTPException(422, "请选择按 HTTP 原址读取或检查 HTTPS 版本。")
    if not 1 <= sum(tvbox.input_line(line) for line in edit.urls) <= tvbox.MAX_INPUT:
        raise HTTPException(422, f"请填写 1 至 {tvbox.MAX_INPUT} 行片源地址。")
    with settings.using(store.values):
        reports = await tvbox.inspect(edit.urls, edit.upgrade, allow_http=edit.allow_http, public_dns=edit.public_dns)
    _current(request, edit)
    sources, options = tvbox.options(reports, _saved(store))
    return reports, sources, options


@admin.post("/preview")
async def preview(request: Request, edit: Preview):
    _current(request, edit)
    reports, sources, options = await _inspect(request, edit)
    store = request.app.state.setup
    # Keep addresses server-side. Only a short-lived opaque handle and slot
    # numbers cross the boundary, never a URL learned from a subscription.
    ticket = ""
    if sources:
        now = monotonic()
        cache = getattr(store, "online_previews", {})
        cache = {k: value for k, value in cache.items() if value[0] > now and value[1] == store.revision}
        if len(cache) >= 8:
            del cache[next(iter(cache))]
        ticket = secrets.token_urlsafe(24)
        cache[ticket] = (now + _PREVIEW_TTL, store.revision, sources)
        store.online_previews = cache
    return {"reports": [item.public() for item in reports], "options": options, "ticket": ticket}


def _choose(sources, indexes):
    if len(set(indexes)) != len(indexes) or any(i < 0 or i >= len(sources) for i in indexes):
        raise HTTPException(422, "请重新选择片源。")
    return [sources[i] for i in sorted(indexes)]


@admin.post("")
async def configure(request: Request, edit: Edit):
    store = request.app.state.setup
    _current(request, edit)
    old = _saved(store)
    urls = []
    if not edit.enabled:
        if edit.urls or edit.ticket or edit.keep or edit.selected:
            raise HTTPException(422, "停用时请清空地址。")
    elif edit.ticket:
        entry = getattr(store, "online_previews", {}).get(edit.ticket)
        if not entry or entry[0] <= monotonic() or entry[1] != store.revision:
            raise HTTPException(422, "片源检查已过期，请重新检查。原设置已保留。")
        if edit.urls or not edit.selected:
            raise HTTPException(422, "请勾选要添加的站点。")
        urls = old if edit.keep is None else _choose(old, edit.keep)
        # Only a fresh verified ticket can replace an existing station's permissions.
        additions = {tvbox.Source.decode(v).url: v for v in _choose(entry[2], edit.selected)}
        urls = [additions.pop(tvbox.Source.decode(v).url, v) for v in urls] + list(additions.values())
    elif edit.keep is not None and not edit.urls and not edit.selected:
        urls = _choose(old, edit.keep)
    elif edit.urls and edit.keep is None and not edit.selected:
        # Compatibility for older settings pages. Never evict an old source
        # when only part of a paste works.
        reports, additions, options = await _inspect(request, edit)
        additions = [v for v, option in zip(additions, options) if "replace" not in option]
        if not additions:
            notes = [note for report in reports for note in report.notes]
            raise HTTPException(422, (notes or ["未找到兼容站点"])[0] + "。原设置已保留。")
        urls = old + additions[:_MAX - len(old)]
        if urls == old:
            raise HTTPException(422, "已有四个片源，请先选择要替换的站点。")
    if edit.enabled and not 1 <= len(urls) <= _MAX:
        raise HTTPException(422, "请选择 1 至 4 个站点，原设置已保留。")
    async with store.lock:
        _current(request, edit)
        store.online_previews = {}
        store.save({_KEY: json.dumps(urls) if urls else ""})
        store.online_relay = None
        request.app.state.native.reset_sources()
        message = (f"已验证并保存 {len(urls)} 个在线片源，可到影视墙选「在线观影」。"
                   if urls else "已停用在线片源。")
        return {**_status(store, urls), "message": message}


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
    sources = [tvbox.Source.decode(entry) for entry in urls]
    private = [value for source in sources for value in source.private()]
    relay = getattr(store, "online_relay", None)
    if not relay or not relay.current(store):
        relay = store.online_relay = fnos_relay.Relay(store, private)
    with settings.using(store.values):
        # Wait for all sources within the same budget. A fast low-quality
        # result must not cancel a slower high-quality one.
        results = await asyncio.gather(*(
            tvbox.search(source, query, i, _SOURCE_SECONDS) for i, source in enumerate(sources, 1)
        ))
        groups = [rows for rows, _ in results]
    if not relay.current(store):
        raise HTTPException(409, "在线片源已更新，请重新搜索。")
    if all(group is None for group in groups):
        return {"status": "error", "items": []}
    # The family listener only exposes playback choices. Drop credentials echoed
    # by a CMS even when a different endpoint supplied that credential.
    permissions = {}
    matches = []
    for source, group in zip(sources, groups):
        for score, row in group or ():
            if row.url.startswith("https://") or (source.allow_http and row.url.startswith("http://")):
                matches.append((score, row))
                permissions[row.provider, row.url] = source
    matches = providers._without_credentials(matches, private)
    if not matches and any(matched for _, matched in results):
        return {"status": "incompatible", "items": []}
    if not matches and any(group is None for group in groups):
        return {"status": "partial", "items": []}
    owner = native.audience(request)
    session = fnos_relay.Session(owner)
    items = []
    for row in _choices(matches, 20 if query.kind == "movie" else 200):
        item = {"provider": row.provider, "label": row.label, "url": row.url}
        source = permissions[row.provider, row.url]
        path = relay.issue(session, row.url, source.allow_http, source.public_dns)
        if row.url.startswith("http://"):
            if not path:
                continue
            item["url"] = path
        elif path:
            item["relay"] = path
        if row.quality is not None:
            item["quality"] = row.quality
        items.append(item)
    # Authorize only the final, credential-filtered selection. Never fetch video here.
    if matches and not items:
        return {"status": "incompatible", "items": []}
    request.app.state.native.allow(owner, (item["url"] for item in items if item["url"].startswith("https://")))
    return {"status": "found" if items else "empty", "items": items}
