"""User-initiated, bounded checks of share contents. No transfer or link disclosure."""
import asyncio
import json
import time

from fastapi import HTTPException

from . import fnos_acquire, fnos_discovery, fnos_drive, fnos_quality, fnos_receive, fnos_review, providers
from . import fnos_skill_worker as native, fnos_steward as steward, fnos_series
from .database import connect
from .fnos_catalog import Card
from .fnos_skill_types import SkillError
from .transfer_types import Account, Share

_CHANGED = "订阅、资源或网盘设置已变化，请刷新后重新核对。"


def _grants(db, job):
    row = db.execute("SELECT grants FROM fn_receive WHERE job=?", (job,)).fetchone()
    return json.loads(row[0]) if row else {}


def _options(jobs, db, row):
    """An existing request must never start writing just because a drive was added."""
    if (not jobs.wall_only or steward.mode(jobs.store) == "cautious" or row["status"] != "review"
            or fnos_discovery.paused(jobs.store)
            or not jobs._quality_editable(db, row) or _grants(db, row["id"])):
        return []
    card = Card.model_validate_json(row["target"])
    if not card.year or (card.kind == "tv" and not (card.season and card.episode)):
        return []
    preferred = fnos_discovery.preferred_drives(jobs.store)
    return [d for d in native.DRIVES if (not preferred or d in preferred)
            and fnos_receive._grant(jobs.store, d) and native.installed(jobs.store, d)]


def enable(jobs, job, edit):
    with jobs.transaction() as db:
        row = jobs._get(db, job)
        if (jobs.store.revision != edit.revision or row["generation"] != edit.generation
                or edit.drive not in _options(jobs, db, row)):
            raise HTTPException(409, _CHANGED)
        grant = fnos_receive._grant(jobs.store, edit.drive)
        db.execute("INSERT INTO fn_receive(job, grants, due) VALUES(?,?,0)",
                   (job, json.dumps({edit.drive: grant})))
    return {"ok": True}


def _account(jobs, center, provider, grants, admin):
    if provider not in native.DRIVES:
        return None
    if not jobs.wall_only:
        profile = fnos_acquire.profile(jobs.store, provider)
        if admin and fnos_acquire.live(jobs.store) and profile:
            return Account(profile["credential"], profile["destination"])
        return None
    grant = fnos_receive._grant(jobs.store, provider)
    if (not grant or not admin and grants.get(provider) != grant
            or not native.installed(jobs.store, provider)):
        return None
    profile = native.profile(jobs.store, provider)
    auth = center.journal.read(profile["slot"])["auth"]
    if auth.get("cookie"):
        return Account(auth["cookie"], profile["destination"][-1][0])
    return None


async def inspect(jobs, center, job, *, admin, authorized, session=""):
    # Do not queue external requests behind another family's slow share.
    if jobs.resource_check.locked():
        raise HTTPException(429, "正在核对其他分享，请稍后重试。")
    async with jobs.resource_check:
        return await _inspect(jobs, center, job, admin, authorized, session)


async def _inspect(jobs, center, job, admin, authorized, session):
    revision = jobs.store.revision
    with connect(jobs.store.database) as db:
        row = jobs._get(db, job)
        if row["status"] != "review":
            raise HTTPException(409, _CHANGED)
        card = Card.model_validate_json(row["target"])
        grants = _grants(db, job)
        offers = jobs.active_offers(db, job)
        absolute = fnos_series.absolute(db, jobs.scope, card) if jobs.wall_only else None
    accounts = {}
    for _, candidate in offers:
        provider = candidate.key.partition(":")[0]
        if provider not in accounts:
            try:
                accounts[provider] = _account(jobs, center, provider, grants, admin)
            except SkillError:
                accounts[provider] = None
    original = await fnos_receive.original_title(jobs, card) if any(accounts.values()) else ""
    slots = asyncio.Semaphore(2)
    checked = {}
    choices_by_offer = {}
    expired = set()

    async def check(offer, candidate):
        provider, _, key = candidate.key.partition(":")
        async with slots:
            if revision != jobs.store.revision or not authorized():
                return
            try:
                account = accounts[provider]
                if not account:
                    return
                async with asyncio.timeout(8):
                    files = await fnos_drive.shared_files(provider, Share(key, candidate.code), account)
            except fnos_drive.DriveError as exc:
                if exc.reason == "expired":
                    expired.add(offer["id"])
                elif exc.reason == "empty":
                    checked[offer["id"]] = []
                return
            except (TimeoutError, SkillError, OSError):
                return
            # File names supplied by the search index are never evidence of availability.
            if admin and session and jobs.wall_only and (grant := fnos_receive._grant(jobs.store, provider)):
                choices_by_offer[offer["id"]] = fnos_review.candidates(card, offer, candidate, files, original,
                                                                         grant, absolute)
            checked[offer["id"]] = ([] if candidate.manual_only else
                                    list(fnos_receive.matching_files(card, files, original, absolute=absolute)))

    try:
        async with asyncio.timeout(20):
            await asyncio.gather(*(check(offer, candidate) for offer, candidate in offers))
    except TimeoutError:
        pass  # Keep completed checks. A slow or inaccessible share is not a revocation.

    with jobs.transaction() as db:
        latest = jobs._get(db, job)
        if (jobs.store.revision != revision or not authorized() or latest["status"] != "review"
                or latest["generation"] != row["generation"]):
            raise HTTPException(409, _CHANGED)
        visible = []
        review = []
        held = {r[0] for r in db.execute("SELECT fingerprint FROM fn_review_holds WHERE job=?", (job,))}
        unchecked = removed = unmatched = 0
        ttl = 60
        now = time.time()
        for offer, candidate in jobs.active_offers(db, job):
            ident = offer["id"]
            if ident not in expired:
                review.extend(choices_by_offer.get(ident, ()))
            if ident in expired:
                fnos_receive.expire(db, jobs.store, offer, candidate.key)
                removed += 1
            elif ident not in checked:
                unchecked += 1
            elif offer["expires_at"] - now >= 1:
                options = [(q, f.size) for q, f in checked[ident]
                           if not held or fnos_receive.fingerprint(candidate.key, f) not in held]
                choices = [(q, size) for q, size in options if fnos_quality.accepts(card.quality, q)]
                if choices:
                    grade, size = min(choices, key=lambda pair: (fnos_quality.rank(pair[0]), -pair[1]))
                    ttl = min(ttl, int(offer["expires_at"] - now))
                    drive = candidate.key.partition(":")[0]
                    visible.append(dict(provider=providers.DRIVES[drive][0], quality=grade, size=size))
                elif card.quality and any(q is None for q, _ in options):
                    unchecked += 1
                else:
                    unmatched += 1
        result = dict(items=visible, unchecked=unchecked, removed=removed, unmatched=unmatched, expires_in=ttl)
        if jobs.wall_only and removed:
            steward.log(db, jobs.store, job, "expired", f"已剔除 {removed} 条失效分享")
        if admin and session and jobs.wall_only:
            count = jobs.reviews.put(session, latest, revision, original, review)
            if count:
                result["review_count"] = count
        if admin and (drives := _options(jobs, db, latest)):
            result["receive"] = dict(revision=revision, generation=latest["generation"], drives=drives)
        return result
