"""Short-lived owner review. Advice, video reads and a single-file save are separate actions."""
import asyncio
import base64
import binascii
import hashlib
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from fastapi import HTTPException

from . import fnos_discovery as discovery, fnos_drive as drive, fnos_identify, fnos_quality as quality
from . import fnos_receive as receive, fnos_skill_plan as plan, fnos_skill_worker as native, fnos_sources
from . import providers, setup, fnos_inventory, fnos_series, fnos_steward as steward
from .database import connect
from .fnos_catalog import Card
from .fnos_skill_types import Entry, SkillError
from .transfer_types import Account, Share

STALE = "这次核对已失效，订阅、分享或设置可能有变化。请重新核验资源。"
BUSY = "正在处理其他文件，请稍后再试。"
HEADER = 6 * 1024 * 1024
TAIL = 2 * 1024 * 1024
WARNINGS = {"invalid": "视频格式或内容异常，请换一个文件核对。",
            "resolution": "检测到的分辨率低于订阅要求，请先修改最低画质或换一个文件。"}


def binding(session):
    return hashlib.sha256(session.encode()).digest()


@dataclass(repr=False)
class Choice:
    offer: str
    file: drive.File
    grade: str | None
    matched: bool
    reason: str
    grant: str
    video: dict = field(default_factory=dict)
    warning: str = ""


@dataclass(repr=False)
class Review:
    revision: int
    generation: int
    original: str
    until: float
    choices: dict[str, Choice]
    busy: bool = False


def candidates(card, offer, candidate, files, original, grant, absolute=None):
    """Keep reviewable uncertainties separate from conflicting or unusable files."""
    matches = {f: q for q, f in receive.matching_files(card, files, original, absolute=absolute)}
    selected = []
    for file in sorted(files, key=lambda f: (f not in matches, -f.size)):
        entry = Entry(file.id, file.name, False, file.size)
        if not plan.eligible(entry) or not file.id or file.size > 2**53 - 1:
            continue
        path = file.path or file.name
        dates = set(fnos_sources._YEAR.findall(path.replace(card.title, "").replace(original, "")))
        if file not in matches:
            bare = card.episode and fnos_series.possible(card, path, original)
            if (bare and absolute or not bare and receive._conflicting_metadata(card, path)
                    or card.year and dates - {card.year}):
                continue
        grade = matches.get(file, quality.resolution(file.name.replace(card.title, "")))
        if grade and not quality.accepts(card.quality, grade):
            continue
        matched = not candidate.manual_only and file in matches and quality.accepts(card.quality, grade)
        if matched:
            reason = "文件名与订阅相符，仍需核对内容。"
        elif file not in matches or candidate.manual_only:
            reason = "仅凭名称、年份或季集无法确认，请核对实际内容。"
        else:
            reason = "文件名未标明画质，请核对视频。"
        selected.append(Choice(offer["id"], file, grade, matched, reason, grant))
        if len(selected) == 6:
            break
    return selected


class Book:
    """Bounded memory only. No credentials, external URLs or image samples are stored."""
    def __init__(self):
        self.entries = OrderedDict()

    def put(self, session, row, revision, original, choices):
        now = time.monotonic()
        for key in list(self.entries):
            if self.entries[key].until <= now:
                del self.entries[key]
        key = (binding(session), row["id"])
        self.entries.pop(key, None)
        if not choices or not session:
            return 0
        choices.sort(key=lambda c: (c.matched, -c.file.size))
        items = {secrets.token_hex(16): c for c in choices[:48]}
        self.entries[key] = Review(revision, row["generation"], original, now + 300, items)
        while len(self.entries) > 24:
            self.entries.popitem(last=False)
        return len(items)

    def get(self, key):
        batch = self.entries.get(key)
        if not batch or batch.until <= time.monotonic():
            self.entries.pop(key, None)
            raise HTTPException(409, STALE)
        return batch


def _current(jobs, db, key, batch):
    row = jobs._get(db, key[1])
    if (not jobs.wall_only or jobs.store.revision != batch.revision or jobs.reviews.get(key) is not batch
            or row["status"] != "review" or row["generation"] != batch.generation):
        raise HTTPException(409, STALE)
    active = {o["id"]: (o, c) for o, c in jobs.active_offers(db, key[1])}
    return row, active


def _can_save(jobs, db, row, card):
    return (not discovery.paused(jobs.store) and bool(card.year)
            and (card.kind == "movie" or bool(card.season and card.episode))
            and row["status"] == "review" and row["lease_until"] <= time.time()
            and not db.execute("SELECT 1 FROM fn_receive WHERE job=? AND receipt IS NOT NULL",
                               (row["id"],)).fetchone()
            and not jobs._watch(db, row["id"]) and not jobs._save(db, row["id"]))


def _source(store, choice, active):
    if choice.offer not in active:
        raise HTTPException(409, STALE)
    offer, candidate = active[choice.offer]
    provider, _, share_id = candidate.key.partition(":")
    if (not choice.grant or choice.grant != receive._grant(store, provider)
            or not native.installed(store, provider)):
        raise HTTPException(409, STALE)
    return offer, candidate, provider, Share(share_id, candidate.code)


def _listing(jobs, db, row, active, card, batch):
    items = []
    allow = _can_save(jobs, db, row, card)
    upgrade = steward.upgrading(db, row["id"])
    existing = fnos_inventory.lookup(db, jobs.store, card, private=True)
    coverage = fnos_series.coverage(db, jobs, card)
    duplicates = set()
    for ticket, entry in batch.choices.items():
        if entry.offer not in active:
            continue
        _, candidate, provider, _ = _source(jobs.store, entry, active)
        reason = receive.hold(db, row["id"], candidate.key, entry.file, card.quality)
        entry.warning = WARNINGS.get(reason, "")
        directory = native.profile(jobs.store, provider)["destination"]
        if entry.file.digest:
            same = (provider, entry.file.digest, entry.file.size, entry.file.name)
            if same in duplicates:
                continue
            duplicates.add(same)
        score, reasons = steward.score(card, entry.file.name, entry.grade,
            matched=entry.matched and not reason, size=entry.file.size, subs=entry.file.subtitles,
            video=entry.video, cover=coverage.get(candidate.key, 0))
        if upgrade and not entry.grade:
            entry.warning = "升级版需要明确的画质标记。"
        if upgrade and existing and quality.accepts(card.quality, existing["quality"]):
            entry.warning = "已有满足要求的版本，请停止升级并核对库存。"
        items.append(dict(ticket=ticket, provider=providers.DRIVES[provider][0],
                          name=fnos_identify.label(entry.file.name, candidate.code) or "文件名已隐藏",
                          label=fnos_identify.label(candidate.label, candidate.code) or "未提供描述",
                          matched=entry.matched and not reason, size=entry.file.size,
                          score=score, clues=reasons, subtitle=steward.subtitles(entry.file.subtitles),
                          upgrade=upgrade, duplicate=bool(existing) and not upgrade,
                          reason=entry.warning or ("已改为人工确认，请核对后再转存。" if reason else entry.reason),
                          quality=entry.grade, can_save=allow and not entry.warning,
                          destination="/" + "/".join(part[1] for part in directory)))
    if not items:
        raise HTTPException(409, STALE)
    items.sort(key=lambda item: (item["matched"], not item["can_save"], -item["score"]))
    return dict(items=items, ai_enabled=bool(discovery.personal(jobs.store)), original=batch.original,
                expires_in=max(0, int(batch.until - time.monotonic())))


def _sample(edit, file):
    if edit.size != file.size:
        raise HTTPException(422, "样本大小与分享文件不一致，请重新选择。")
    first = min(HEADER, file.size)
    last = min(TAIL, file.size - first)
    try:
        header = base64.b64decode(edit.header, validate=True)
        tail = base64.b64decode(edit.tail, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, "视频样本格式有误。") from None
    if (len(header), len(tail)) != (first, last):
        raise HTTPException(422, "视频样本长度不正确，请重新选择。")
    return header, tail


def _measured(result):
    # Accept cropped widescreen video at its native width.
    long, short = sorted((result["width"], result["height"]), reverse=True)
    for grade, w, h in (("4k", 3840, 2160), ("1080p", 1920, 1080), ("720p", 1280, 720)):
        if long >= w or short >= h:
            return grade
    return None


def _warning(card, result):
    if result["status"] == "invalid":
        return WARNINGS["invalid"]
    if result["status"] == "ok" and not quality.accepts(card.quality, _measured(result)):
        return WARNINGS["resolution"]
    return ""


async def _probe(center, card, provider, share, entry, edit):
    from . import fnos_video_check
    if edit.action == "sample":
        header, tail = _sample(edit, entry.file)
        result = await fnos_video_check.analyze(header, tail, edit.size)
    else:
        profile = native.profile(center.store, provider)
        auth = center.journal.read(profile["slot"])["auth"]
        account = Account(auth["cookie"], profile["destination"][-1][0])
        result = await fnos_video_check.probe(provider, share, account, entry.file)
    warning = _warning(card, result)
    if warning:
        result["warning"] = warning
    # A browser-supplied file is only a comparison sample. Never use it to
    # assert identity, override remote findings, or feed remote facts to AI.
    if edit.action == "probe" and result["status"] != "unavailable":
        entry.warning = warning
        entry.video = {k: result[k] for k in ("status", "duration", "width", "height") if k in result}
    return result


async def _save(request, key, batch, entry, card, edit):
    state = request.app.state
    jobs, center = state.jobs, state.skills
    with jobs.transaction() as db:
        row, active = _current(jobs, db, key, batch)
        offer, candidate, provider, share = _source(jobs.store, entry, active)
        entry.warning = WARNINGS.get(receive.hold(db, row["id"], candidate.key, entry.file, card.quality), entry.warning)
        if not _can_save(jobs, db, row, card) or entry.warning:
            raise HTTPException(409, entry.warning or STALE)
        if (not steward.upgrading(db, row["id"]) and fnos_inventory.lookup(db, jobs.store, card, private=True)
                and not edit.duplicate):
            raise HTTPException(409, "已发现库存，请再次核对并确认额外保存一份。")
        if edit.alias:
            try:
                steward.add_alias(db, jobs.store, card, edit.alias)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            steward.log(db, jobs.store, row["id"], "alias", "已确认搜索别名")
        if center.busy[provider].locked() or center.running.get(provider):
            raise HTTPException(429, BUSY)
        row = dict(row)
        row["lease_until"] = int(time.time()) + 95
        db.execute("UPDATE fn_jobs SET lease_until=? WHERE id=?", (row["lease_until"], row["id"]))

    def authorized():
        return (setup._signed_in(request) and jobs.reviews.entries.get(key) is batch
                and batch.until > time.monotonic())

    try:
        async with center.busy[provider], asyncio.timeout(65):
            ok = await state.receiver._try(row, card, provider, share, offer, entry.grant,
                                           selected=entry.file, authorized=authorized, duplicate=edit.duplicate,
                                           reauthorize=lambda: setup._guard(request))
        if not ok:
            raise HTTPException(409, "未提交转存，请核对目录和文件，已有文件不会被覆盖。")
    finally:
        jobs.reviews.entries.pop(key, None)
        with jobs.transaction() as db:
            db.execute("UPDATE fn_jobs SET lease_until=0 WHERE id=? AND generation=? AND lease_until=?",
                       (row["id"], row["generation"], row["lease_until"]))
    return {"ok": True}


async def process(request, job, edit, session):
    jobs, center = request.app.state.jobs, request.app.state.skills
    key = (binding(session), job)
    batch = jobs.reviews.get(key)
    if batch.busy:
        raise HTTPException(429, BUSY)
    with connect(jobs.store.database) as db:
        row, active = _current(jobs, db, key, batch)
        card = Card.model_validate_json(row["target"])
        if edit.action == "list":
            return _listing(jobs, db, row, active, card, batch)
        entry = batch.choices.get(edit.ticket)
        if not entry:
            raise HTTPException(409, STALE)
        offer, candidate, provider, share = _source(jobs.store, entry, active)
    if edit.action in ("save", "identify", "dismiss") and not edit.confirmed:
        raise HTTPException(422, "请先确认本次操作。")
    batch.busy = True
    try:
        if edit.action == "save":
            return await _save(request, key, batch, entry, card, edit)
        if edit.action == "dismiss":
            with jobs.transaction() as db:
                row, active = _current(jobs, db, key, batch)
                if row["lease_until"] > time.time():
                    raise HTTPException(409, BUSY)
                receive.expire(db, jobs.store, offer, candidate.key)
                steward.log(db, jobs.store, job, "dismiss", "管理员已忽略此分享 24 小时", provider=provider)
                if not jobs.active_offers(db, job):
                    db.execute("""UPDATE fn_jobs SET status='waiting',message='已忽略分享，继续寻找',
                        generation=generation+1,updated_at=? WHERE id=?""", (int(time.time()), job))
            jobs.reviews.entries.pop(key, None)
            return {"ok": True}
        if edit.action in ("identify", "probe"):
            # Pin this file for human approval BEFORE the first external request.
            # The automatic receiver checks the same hold in its submission transaction.
            with jobs.transaction() as db:
                row, _ = _current(jobs, db, key, batch)
                if row["lease_until"] > time.time():
                    raise HTTPException(429, BUSY)
                fingerprint = receive.fingerprint(candidate.key, entry.file)
                db.execute("INSERT OR IGNORE INTO fn_review_holds VALUES(?,?,'manual')", (job, fingerprint))
        if edit.action == "identify":
            result = await fnos_identify.identify(discovery.personal(jobs.store), card, batch.original,
                                                  candidate, entry.file, entry.video)
        else:
            result = await _probe(center, card, provider, share, entry, edit)
        await setup._guard(request)
        with jobs.transaction() as db:
            _, active = _current(jobs, db, key, batch)
            _source(jobs.store, entry, active)
            if edit.action == "identify":
                steward.log(db, jobs.store, job, "identify", "已请求单文件识别，等待人工决定",
                            result=result["status"], provider=provider)
            elif edit.action == "probe":
                steward.log(db, jobs.store, job, "probe", "已核对网盘视频" if result["status"] == "ok"
                            else "视频暂不可核实，等待人工决定", provider=provider, result=result["status"])
            # A refreshed listing or a background search must not silently erase
            # conflicting evidence. Local samples are never evidence about a share.
            if edit.action == "probe" and result["status"] in ("ok", "invalid"):
                reason = "invalid" if result["status"] == "invalid" else _measured(result) or "sd"
                db.execute("UPDATE fn_review_holds SET reason=? WHERE job=? AND fingerprint=? AND reason!='invalid'",
                           (reason, job, fingerprint))
        return result
    except (drive.DriveError, SkillError, TimeoutError, OSError):
        if edit.action == "probe":
            return {"status": "unavailable"}
        if edit.action == "save" and jobs.get(job)["status"] == "verifying":
            raise HTTPException(503, "正在核对转存结果，请刷新订阅，勿重复转存。") from None
        raise HTTPException(409, "未能核实网盘操作结果，请刷新订阅检查状态，勿重复转存。") from None
    finally:
        batch.busy = False
