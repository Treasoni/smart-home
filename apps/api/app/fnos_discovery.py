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

from . import fnos_acquire as acquire, fnos_advisor as advisor, fnos_sites as sites, fnos_sources as sources
from .fnos_catalog import Card
from .fnos_drive import File
from . import fnos_quality as quality

MAX_SOURCES = 6
PRIMARY_SECONDS = 5
SITE_SECONDS = 3
ADVISOR_SECONDS = 2
BUNDLED_URL = "http://pansou:8888"
SITES = "FNOS_SOURCES"
AI = "FNOS_ADVISOR"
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


def settings(store):
    config = personal(store) or {}
    return {"sources": entries(store), "catalog": "",
            "ai": {"url": config.get("url", ""), "model": config.get("model", ""), "has_key": bool(config)}}


def credentials(store, edit):
    if not edit.enabled:
        return ""
    url = sites.public_url(edit.url.strip())
    saved = personal(store) or {}
    key = edit.key.strip() or (saved.get("key", "") if url == saved.get("url") else "")
    model = edit.model.strip()
    if (not key or not re.fullmatch(r"[!-~]+", key) or key in url or key in model or
            not re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,80}", model)):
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
        return (urlsplit(url).hostname or "").rstrip(".").lower() == "pansou"
    except ValueError:
        return True


def _pan(store):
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
            item = max((old, item), key=lambda c: (_strong(card, c, available), bool(c.files), bool(c.code)))
            if deadlines:
                item = item.model_copy(update={"expires_at": min(deadlines)})
        best[item.key] = item
    return list(best.values())


async def find(store, card, batch, expired, unmatched, *, active):
    revision = store.revision
    config = personal(store)
    url, token = _pan(store)
    enabled = [r for r in entries(store) if r["enabled"]]
    available = (acquire.configured(store) if acquire.live(store) and store.values.get("FNOS_WALL_ONLY") != "1"
                 else set(acquire.DRIVES))
    result = Result()
    withdrawn = set(expired)

    def precise(item):
        return item.key not in unmatched and _strong(card, item, available)

    async def one(row=None):
        name = label(row) if row else "PanSou"
        if store.revision != revision or (row and not active()):
            return [], "", False
        try:
            async with asyncio.timeout(SITE_SECONDS if row else PRIMARY_SECONDS):
                if not row:
                    options = {"batch": batch} if batch else {}
                    items = await sources.search(card, url, token, **options)
                elif row["kind"] == "plugin":
                    items = await sources.search(card, url, token, plugin=row["plugin"])
                else:
                    items = await sites.search(card, row)
        except TimeoutError:
            return [], f"{name} · 超时", False
        except (ValueError, OSError, RecursionError):
            return [], f"{name} · 连接或解析失败", False
        if isinstance(items, sources.Matches):
            withdrawn.update(items.withdrawn)
        valid = [c.model_copy(update={"source": name}) for c in items
                 if c.verdict != "invalid" and c.key not in expired and
                 (c.expires_at is None or c.expires_at > time.time())]
        status = f"{len(valid)} 条待核对" if valid else "无匹配"
        return valid, f"{name} · {status}", True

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
    if not any(map(precise, result.candidates)):
        # Each batch has its own deadline, so a hung site cannot starve the next one.
        for offset in range(0, len(enabled), 3):
            responses = await asyncio.gather(*(one(row) for row in enabled[offset:offset + 3]))
            for response in responses:
                collect(response)
            if any(map(precise, result.candidates)):
                break
    if not result.trace:
        result.trace.append("暂无可用网站，请试搜并启用来源")
        result.refreshed = True
    if withdrawn:
        result.trace.append("已排除标记失效的分享")
    if unmatched:
        result.trace.append("有分享未通过单文件核对，已继续查找")
    items = acquire.prioritize(store, _merge(card, result.candidates, available))
    def priority(item):
        best = item.qualities[0] if item.qualities else None
        return (not precise(item), quality.rank(best) if card.quality else 0)

    items.sort(key=priority)
    eligible = [c for c in items[:12] if precise(c)]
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
