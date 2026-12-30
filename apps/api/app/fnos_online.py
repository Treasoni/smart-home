"""Household online playback from explicit, administrator-tested subscriptions.

A TVBox subscription is data. Only compatible public endpoints are imported. No
Spider, JS, jar, player-parse endpoint or media URL ever runs on the server.
"""
import asyncio
import json
import secrets
from itertools import zip_longest
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_sites, native, providers, settings
from .fnos_requests import Revision, _current, guard_action
from . import fnos_tvbox as tvbox

admin = APIRouter(prefix="/fnos/online")
family = APIRouter(prefix="/api/cinema")
_KEY = "FNOS_ONLINE_CMS"
_MAX = providers.MAX_CMS
_SOURCE_SECONDS = 5
_PREVIEW_TTL = 300


class Preview(Revision):
    urls: list[Annotated[str, Field(max_length=4096)]] = Field(max_length=64, repr=False)
    upgrade: bool = False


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
    return dict(revision=store.revision, enabled=bool(urls), count=len(urls))


async def _inspect(request, edit):
    store = request.app.state.setup
    if not 1 <= sum(bool(line.strip()) for line in edit.urls) <= tvbox.MAX_INPUT:
        raise HTTPException(422, f"请填写 1 至 {tvbox.MAX_INPUT} 行片源地址。")
    with settings.using(store.values):
        reports = await tvbox.inspect(edit.urls, edit.upgrade)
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
        urls = urls + _choose(entry[2], edit.selected)
    elif edit.keep is not None and not edit.urls and not edit.selected:
        urls = _choose(old, edit.keep)
    elif edit.urls and edit.keep is None and not edit.selected:
        # Compatibility for older settings pages. Never evict an old source
        # when only part of a paste works.
        reports, additions, _ = await _inspect(request, edit)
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
        sources = [tvbox.Source.decode(entry) for entry in urls]
        results = await asyncio.gather(*(
            tvbox.search(source, query, i, _SOURCE_SECONDS) for i, source in enumerate(sources, 1)
        ))
        groups = [rows for rows, _ in results]
    if urls != _saved(store):
        raise HTTPException(409, "在线片源已更新，请重新搜索。")
    if all(group is None for group in groups):
        return {"status": "error", "items": []}
    # The family listener only exposes playback choices. Drop credentials echoed
    # by a CMS even when a different endpoint supplied that credential.
    private = [value for source in sources for value in source.private()]
    matches = [pair for group in groups if group for pair in group if pair[1].url.startswith("https://")]
    matches = providers._without_credentials(matches, private)
    if not matches and any(matched for _, matched in results):
        return {"status": "incompatible", "items": []}
    if not matches and any(group is None for group in groups):
        return {"status": "partial", "items": []}
    items = []
    for row in _choices(matches, 20 if query.kind == "movie" else 200):
        item = {"provider": row.provider, "label": row.label, "url": row.url}
        if row.quality is not None:
            item["quality"] = row.quality
        items.append(item)
    # Authorize only the final, credential-filtered selection. Never fetch video here.
    request.app.state.native.allow(native.audience(request), (item["url"] for item in items))
    return {"status": "found" if items else "empty", "items": items}
