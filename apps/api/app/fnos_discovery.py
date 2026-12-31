"""Administrator-tested sources and bounded, read-only fallback for missing fnOS titles."""
import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from uuid import uuid4

from . import fnos_acquire as acquire, fnos_advisor as advisor, fnos_model, fnos_sites as sites, fnos_sources as sources
from .fnos_catalog import Card
from . import fnos_steward as steward
from .fnos_drive import File
from . import fnos_quality as quality, providers

MAX_SOURCES = 6
PRIMARY_SECONDS = 5
SITE_SECONDS = 3
ADVISOR_SECONDS = 2
BUNDLED_URL = sources.BUNDLED_URL
SITES = "FNOS_SOURCES"
AI = "FNOS_ADVISOR"
APPROVED_ROUTE = "FNOS_ADVISOR_ROUTE"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_search_log (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), trace BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS fn_search_exclusions (
    job TEXT NOT NULL REFERENCES fn_jobs(id), evidence BLOB NOT NULL, until INTEGER NOT NULL,
    expired INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS fn_exclusions_job ON fn_search_exclusions(job);
"""


def entries(store):
    return json.loads(store.values.get(SITES) or "[]")


def personal(store):
    return json.loads(store.values.get(AI) or "null")


def receiving_drives(store):
    return tuple(d for d in acquire.DRIVES if json.loads(store.values.get("FNOS_NATIVE_" + d) or "{}").get("receive"))


def preferred_drives(store):
    selected = tuple(d for d in store.values.get("FNOS_PLAYER_DRIVES", "").split() if d in acquire.DRIVES)
    if selected or store.values.get("FNOS_LIBRARY") and store.values.get("FNOS_WALL_ONLY") != "1":
        return selected
    return receiving_drives(store)


def needs_confirmation(store):
    """An old root URL may become billable for the first time after an upgrade."""
    config = personal(store)
    if not config:
        return False
    try:
        endpoint = fnos_model.endpoint(config["url"])
    except (KeyError, ValueError):
        return True
    return endpoint != config["url"] and endpoint != store.values.get(APPROVED_ROUTE)


def settings(store):
    config = personal(store) or {}
    return {"sources": entries(store), "catalog": "",
            "ai": {"url": config.get("url", ""), "model": config.get("model", ""), "has_key": bool(config),
                   **({"needs_confirmation": True} if needs_confirmation(store) else {})}}


def credentials(store, edit, *, listing=False):
    if not edit.enabled:
        return ""
    url = sites.public_url(edit.url.strip())
    endpoint = fnos_model.endpoint(url)
    saved = personal(store) or {}
    key = edit.key.strip() or (saved.get("key", "") if url == saved.get("url") else "")
    model = "" if listing else edit.model.strip()
    if (not key or not re.fullmatch(r"[!-~]+", key) or key in endpoint or key in model or
            not listing and not fnos_model.MODEL_ID.fullmatch(model)):
        raise ValueError
    return json.dumps({"url": url, "model": model, "key": key})


def plugin_reset(store, new_url, *, bundled=False):
    if (new_url == store.values.get("FNOS_PANSOU_URL", "")
            and bundled == (store.values.get("FNOS_PANSOU_BUNDLED") == "1")):
        return {}
    updated = [dict(row, enabled=False, status="服务已更改，请重新试搜") if row["kind"] == "plugin" else row
               for row in entries(store)]
    return {SITES: json.dumps(updated)}


def identity(row):
    return row["kind"], row["url"], row["parameter"], row["plugin"]


def label(row):
    return row["name"] if row["kind"] != "plugin" else "PanSou · " + row["plugin"]


def bundled_available():
    return os.getenv("FNOS_BUNDLED_PANSOU_URL") == BUNDLED_URL


def conflicts_with_bundle(url):
    if not bundled_available():
        return False
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        if os.getenv("FNOS_CONTROL_FD"):
            # The embedded service does not take over a Docker DNS name.
            return host in ("localhost", "127.0.0.1", "::1") and parsed.port == 8888
        return host == "pansou"
    except ValueError:
        return True


def paused(store):
    return store.values.get("FNOS_PANSOU_BUNDLED") == "1" and store.values.get("FNOS_PANSOU_PAUSED") == "1"


def _pan(store):
    if paused(store):
        return "", ""
    if store.values.get("FNOS_PANSOU_BUNDLED") == "1":
        return (BUNDLED_URL, "") if bundled_available() else ("", "")
    url = store.values.get("FNOS_PANSOU_URL", "")
    # Enabling the overlay must not silently route an existing external token
    # or household queries to the newly introduced Docker hostname.
    if conflicts_with_bundle(url):
        return "", ""
    return url, store.values.get("FNOS_PANSOU_TOKEN", "")


async def test(store, edit):
    title, name = edit.title.strip(), edit.name.strip()
    if not title or not title.isprintable() or (name and not name.isprintable()):
        raise ValueError
    # A generic probe accepts movie and episode labels. Real jobs always use their wall identity.
    card = Card(id="sample-orbit", title=title, kind="tv", year="")
    if edit.kind == "plugin":
        url, token = _pan(store)
        if not url or not edit.plugin or edit.url or edit.parameter:
            raise ValueError
        results = await sources.search(card, url, token, plugin=edit.plugin)
        rule = {"kind": "plugin", "plugin": edit.plugin, "url": "", "parameter": ""}
        name = name or edit.plugin
    else:
        config = personal(store)
        if edit.plugin:
            raise ValueError
        rule, results = await sites.probe(card, edit.url.strip(), edit.kind, edit.parameter.strip(),
                                          advisor=(lambda options: advisor.choose(config, options)) if config else None)
        rule = {**rule, "plugin": ""}
        name = name or urlsplit(rule["url"]).hostname
    if not results:
        raise LookupError
    previous = next((r for r in entries(store) if identity(r) == identity(rule)), None)
    entry = {**rule, "id": previous["id"] if previous else uuid4().hex, "name": name[:40],
             "enabled": False, "status": "试搜通过"}
    return entry, results


@dataclass
class Result:
    candidates: list = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    failure: bool = False
    refreshed: bool = False


def _strong(card, item, available):
    """Only a precise, supported filename can spare a request to the other sites.

    This heuristic never grants write permissions or claims a share is still readable.
    """
    if item.key.partition(":")[0] not in available:
        return False
    for path in item.files:
        name = PurePosixPath(path).name
        if (quality.accepts(card.quality, quality.resolution(name.replace(card.title, "")))
                and acquire.match(card, File("", name, 1, path))):
            return True
    return False


def _merge(card, items, available):
    best = {}
    for item in items:
        old = best.get(item.key)
        if old:
            # Do not mix codes or file lists from different sites, or extend a stated lifetime.
            deadlines = [t for t in (item.expires_at, old.expires_at) if t is not None]
            item = max((old, item), key=lambda c: (not c.manual_only, _strong(card, c, available),
                                                       bool(c.files), bool(c.code)))
            if deadlines:
                item = item.model_copy(update={"expires_at": min(deadlines)})
        best[item.key] = item
    return list(best.values())


async def find(store, card, batch, expired, unmatched, *, active, original="", aliases=(), absolute=None):
    revision = store.revision
    config = None if steward.mode(store) == "cautious" or needs_confirmation(store) else personal(store)
    url, token = _pan(store)
    enabled = [r for r in entries(store) if r["enabled"]]
    available = (acquire.configured(store) if acquire.live(store) and store.values.get("FNOS_WALL_ONLY") != "1"
                 else set(acquire.DRIVES))
    result = Result()
    withdrawn = set(expired)
    preferred = preferred_drives(store)
    others = tuple(d for d in providers.DRIVES if d not in preferred)
    retry_sources = []
    # Use the same budget for the built-in index as its read-only probe. A
    # preferred drive miss may need a second, uncached request to this index.
    primary_seconds = sources.BUNDLED_SECONDS if url == BUNDLED_URL else PRIMARY_SECONDS

    def owned(item):
        return not preferred or item.key.partition(":")[0] in preferred

    def meets(item):
        return (not item.manual_only and item.key not in unmatched
                and quality.accepts(card.quality, item.qualities[0] if item.qualities else None))

    def precise(item):
        return not item.manual_only and item.key not in unmatched and _strong(card, item, available)

    async def one(row=None, *, fallback=False, alias=""):
        name = label(row) if row else "PanSou"
        if store.revision != revision or ((row or preferred) and not active()):
            return [], "", False
        pan = not row or row["kind"] == "plugin"
        phase = ("其他网盘 · " if fallback else "已选网盘 · ") if preferred and pan else ""
        try:
            async with asyncio.timeout(SITE_SECONDS if row else primary_seconds):
                if pan:
                    options = {"plugin": row["plugin"]} if row else ({"batch": batch} if batch else {})
                    if original or alias:
                        options["original"] = card.title if alias else original
                    if absolute:
                        options["absolute"] = absolute
                    if preferred:
                        options["drives"] = others if fallback else preferred
                    query = card.model_copy(update={"title": alias}) if alias else card
                    items = await sources.search(query, url, token, **options)
                else:
                    items = await sites.search(card, row)
        except TimeoutError:
            return [], f"{name} · {phase}超时", False
        except (ValueError, OSError, RecursionError):
            return [], f"{name} · {phase}连接或解析失败", False
        if preferred and pan and not fallback and not alias:
            retry_sources.append(row)
        if isinstance(items, sources.Matches):
            withdrawn.update(items.withdrawn)
            if store.values.get("FNOS_WALL_ONLY") == "1" or not store.values.get("FNOS_LIBRARY"):
                drives = receiving_drives(store)
                known = {c.key for c in items}
                items = [*items, *(c for c in items.uncertain if c.key not in known and
                                   c.key.partition(":")[0] in drives and owned(c))]
        valid = [c.model_copy(update={"source": name}) for c in items
                 if c.verdict != "invalid" and c.key not in expired and
                 (c.expires_at is None or c.expires_at > time.time())]
        if alias:
            valid = [c.model_copy(update={"manual_only": True,
                      "reason": "通过已确认的别名找到，请核实影片。"}) for c in valid]
            phase += "别名补搜 · "
        status = f"{len(valid)} 条待核对" if valid else "无匹配"
        return valid, f"{name} · {phase}{status}", True

    def collect(response):
        items, trace, success = response
        result.trace.append(trace)
        result.candidates.extend(items)
        result.candidates = [c for c in result.candidates if c.key not in withdrawn]
        result.refreshed |= success
        result.failure |= not success

    if store.values.get("FNOS_SEARCH_MODE") == "pansou":
        collect(await one())
    else:
        enabled = [r for r in enabled if r["kind"] != "plugin"]
    def hit():
        return any(owned(c) and precise(c) for c in result.candidates)

    if not hit():
        # Each batch has its own deadline, so a hung site cannot starve the next one.
        for offset in range(0, len(enabled), 3):
            responses = await asyncio.gather(*(one(row) for row in enabled[offset:offset + 3]))
            for response in responses:
                collect(response)
            if hit():
                break
    # Plain sites return mixed drives. Reuse their results, even when a PanSou
    # instance ignored cloud_types. Never query a plain site twice in one pass.
    def merged():
        return _merge(card, [c for c in result.candidates if c.expires_at is None or c.expires_at > time.time()],
                      available)

    items = merged()
    if preferred and not any(map(meets, items)) and retry_sources and store.revision == revision and active():
        # A second request to an already timed-out endpoint would stall the queue.
        # Only an actual bundled retry needs the longer window. Plugins and
        # external providers retain their shorter deadlines.
        retry_seconds = primary_seconds if None in retry_sources and url == BUNDLED_URL else SITE_SECONDS
        async def alternatives(row):
            async with slots:
                return await one(row, fallback=True)

        slots = asyncio.Semaphore(3)
        tasks = [asyncio.create_task(alternatives(row)) for row in retry_sources]
        try:
            await asyncio.wait(tasks, timeout=retry_seconds)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for task in tasks:
            collect(([], "其他网盘 · 超时", False) if task.cancelled() else task.result())
        items = merged()
    # An alias is an explicit opt-in for this title, never an automatic write grant.
    # Do not leak file names, unapproved AI guesses or directory labels to PanSou.
    if (aliases and store.values.get("FNOS_SEARCH_MODE") == "pansou" and not hit()
            and not result.failure and store.revision == revision and active()):
        for alias in aliases:
            collect(await one(alias=alias))
            if any(owned(v) and v.key not in unmatched for v in result.candidates):
                break
        items = merged()
    if not result.trace:
        result.trace.append("暂无可用网站，请试搜并启用来源")
        result.refreshed = True
    if withdrawn:
        result.trace.append("已排除标记失效的分享")
    if unmatched:
        result.trace.append("有分享未通过单文件核对，已继续查找")
    if preferred:
        if any(owned(c) and meets(c) for c in items):
            items = [c for c in items if owned(c)]
            result.trace.append("已选网盘有符合要求的候选，仅展示这些网盘")
        elif any(not owned(c) for c in items):
            result.trace.append("已选网盘暂无合适候选，另列其他网盘供核对")
    items = acquire.prioritize(store, items)
    def priority(item):
        best = item.qualities[0] if item.qualities else None
        return (item.manual_only, not owned(item), not precise(item), quality.rank(best) if card.quality else 0,
                -steward.offer_score(card, item) if store.values.get("FNOS_WALL_ONLY") == "1" else 0)

    items.sort(key=priority)
    eligible = [c for c in items[:12] if precise(c) and owned(c)]
    if config and eligible and store.revision == revision and active():
        try:
            async with asyncio.timeout(ADVISOR_SECONDS):
                advice = await advisor.recommend(config, card, eligible)
        except (ValueError, TimeoutError, OSError):
            advice = None
        if advice and 0 <= advice[0] < len(eligible):
            chosen = eligible[advice[0]]
            items.remove(chosen)
            items.insert(0, chosen.model_copy(update={"recommendation": advice[1]}))
            result.trace.append("个人 AI 已推荐，仍需核对")
        else:
            result.trace.append("个人 AI 未给出有效建议，已按规则排序")
    result.candidates = items
    return result
