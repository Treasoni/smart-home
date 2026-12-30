"""Opt-in wall requests saved directly into a dedicated movie or episode folder.

Search and drive I/O run independently. Only the encrypted per-job receipt crosses
the submit boundary. An interrupted submission is only ever checked by reading.
"""
import asyncio
import json
import logging
import re
import time
from pathlib import PurePosixPath

from . import fnos_acquire as acquire, fnos_discovery as discovery, fnos_drive as drive, fnos_quality as quality
from . import fnos_skill_plan as plan, fnos_skill_worker as native, providers
from .database import connect
from .fnos_catalog import Card
from .fnos_skill_types import Entry, SkillError
from .transfer_types import Account, Share

SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_receive (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), grants TEXT NOT NULL,
    receipt BLOB, due INTEGER, checks INTEGER NOT NULL DEFAULT 0
);
"""
LOG = logging.getLogger(__name__)


def _grant(store, provider):
    p = native.profile(store, provider)
    if p.get("receive") and p.get("destination"):
        return plan.digest([p["slot"], p["receive"], p["destination"]])
    return None


def register(db, store, job, card):
    # Do not pick up the household's backlog when an administrator enables a drive.
    if not card.year or card.kind == "tv" and not (card.season and card.episode):
        return
    grants = {d: value for d in native.DRIVES if (value := _grant(store, d))}
    if grants:
        db.execute("INSERT OR IGNORE INTO fn_receive(job, grants, due) VALUES(?,?,0)",
                   (job, json.dumps(grants)))


def _choose(card, files):
    choices = []
    for file in files:
        if (not acquire.match(card, file) or not plan.eligible(Entry(file.id, file.name, False, file.size))
                or any(i != str(card.number) for i in re.findall(r"(?i)tmdb(?:id)?\W*(\d+)", file.path or file.name))):
            continue
        # Reject sequels or other titles merely containing the requested title.
        stem = PurePosixPath(file.name).stem
        stem = re.sub(r"^(?:\[[^\]]{1,30}\]|【[^】]{1,30}】)\s*", "", stem)
        title = plan._plain(card.title)
        first = plan._plain(stem)
        if not title or not first.startswith(title):
            continue
        suffix = first[len(title):].lstrip("([【")
        if not re.match(rf"(?:{card.year}|s\d+e\d+|第\d+季|4k|2160p|1080p|720p|uhd|bluray|webdl|remux)", suffix):
            continue
        grade = quality.resolution(file.name.replace(card.title, ""))
        if quality.accepts(card.quality, grade):
            choices.append((quality.rank(grade), file))
    if choices:
        best = min(rank for rank, _ in choices)
        same = [f for rank, f in choices if rank == best]
        if len(same) == 1:
            return same[0]
    return None


def _folders(card):
    clean = " ".join(re.sub(r"[^\w .-]", " ", card.title).split())[:45].strip(" .-")
    title = f"{clean} ({card.year}) {{tmdb-{card.number}}}"
    parts = (("Movies", title) if card.kind == "movie" else
             ("Shows", title, f"Season {card.season:02d}", f"S{card.season:02d}E{card.episode:02d}"))
    if not clean or not all(map(plan.safe, parts)):
        raise SkillError("片名不适合用作目录，请手动核对。")
    return parts


class Receiver:
    def __init__(self, jobs, center):
        self.jobs, self.center, self.store = jobs, center, jobs.store

    def _claim(self):
        if not self.jobs.wall_only:
            return None
        now = int(time.time())
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT j.*, r.grants,r.receipt,r.checks FROM fn_receive r
                JOIN fn_jobs j ON j.id=r.job WHERE j.library='wall' AND r.due<=? AND j.lease_until<=?
                AND ((j.status='review' AND r.receipt IS NULL) OR (j.status='verifying' AND r.receipt IS NOT NULL))
                ORDER BY r.due, r.rowid LIMIT 1""", (now, now)).fetchone()
            if not row:
                return
            row = dict(row)
            if not row["receipt"]:
                row["lease_until"] = now + 100
                db.execute("UPDATE fn_jobs SET lease_until=? WHERE id=?", (row["lease_until"], row["id"]))
            db.execute("UPDATE fn_receive SET due=? WHERE job=?", (now + 120, row["id"]))
            return row

    def _candidates(self, row, grants):
        preferred = discovery.preferred_drives(self.store)
        with connect(self.store.database) as db:
            offers = db.execute("""SELECT * FROM fn_candidates WHERE job=? AND expires_at>?
                                   ORDER BY origin='manual' DESC, rowid""", (row["id"], time.time()))
            excluded = {self.store.box.decrypt(x[0]).decode() for x in db.execute(
                "SELECT evidence FROM fn_search_exclusions WHERE job=? AND until>?", (row["id"], time.time()))}
            for offer in offers:
                if offer["origin"] != "manual" and discovery.paused(self.store):
                    continue
                item = self.jobs._evidence(offer)
                provider, _, key = item.key.partition(":")
                if (item.key not in excluded and provider in grants and item.verdict != "invalid"
                        and (offer["origin"] == "manual" or not preferred or provider in preferred)
                        and _grant(self.store, provider) == grants[provider]):
                    yield provider, Share(key, item.code), offer

    def _note(self, p, message):
        data = self.center.journal.read(p["slot"])
        data["receipt"] = dict(message=message, at=int(time.time()))
        self.center.journal.put(p["slot"], data)

    async def _try(self, row, card, provider, share, offer, grant):
        p = native.profile(self.store, provider)
        revision = self.store.revision

        def current(db):
            return (self.jobs.wall_only and self.store.revision == revision and _grant(self.store, provider) == grant
                    and db.execute("""SELECT 1 FROM fn_jobs j JOIN fn_candidates c ON j.id=c.job
                        JOIN fn_receive r ON r.job=j.id WHERE j.id=? AND j.generation=? AND j.status='review'
                        AND c.id=? AND c.expires_at>? AND j.lease_until=? AND j.lease_until>?
                        AND r.receipt IS NULL""", (row["id"], row["generation"], offer["id"],
                                                    time.time(), row["lease_until"], time.time())).fetchone())

        def check():
            with connect(self.store.database) as db:
                if not current(db):
                    raise SkillError("想看或目录有变化，本轮已停止。")

        check()
        if not native.installed(self.store, provider):
            raise SkillError("网盘组件不完整，请重新连接。")
        auth = self.center.journal.read(p["slot"])["auth"]
        base, cookie = p["destination"], auth["cookie"]
        folder = await native.verify_path(provider, auth, base)
        files = await drive.inspect(provider, share, Account(cookie, folder))
        file = _choose(card, files)
        if not file:
            self._note(p, "暂未找到唯一符合片名、年份、季集和画质要求的视频，继续寻找。")
            return False
        check()
        await native.verify_path(provider, auth, base)
        path = await native.prepare_folder(provider, auth, base, _folders(card), check)
        if not path:
            self._note(p, "影片目录已存在，未覆盖或重复转存。请在网盘核对。")
            return False
        receipt = self.store.box.encrypt(json.dumps(dict(provider=provider, grant=grant, path=path,
            name=file.name, size=file.size, digest=file.digest)).encode())
        submitted = False

        def before_write():
            nonlocal submitted
            with connect(self.store.database) as db:
                db.execute("BEGIN IMMEDIATE")
                if not current(db):
                    return False
                now = int(time.time())
                db.execute("UPDATE fn_receive SET receipt=?,due=? WHERE job=?", (receipt, now + 8, row["id"]))
                db.execute("""UPDATE fn_jobs SET status='verifying',message='正在核对网盘转存结果',
                    updated_at=?,generation=generation+1,lease_until=0,next_run=NULL WHERE id=?""", (now, row["id"]))
            submitted = True
            return True

        # Recheck the entire path after share enumeration. A failed preflight leaves
        # the newly created folder untouched and requires manual inspection.
        try:
            check()
            await drive.save(provider, share, Account(cookie, path[-1][0]), file,
                             before_write=before_write, empty_only=True,
                             verify_destination=lambda: native.verify_path(provider, auth, path))
        finally:
            if submitted:
                self._note(p, "已发起转存，正在核对网盘文件。")
            else:
                message = "已建立影片目录，未能完成转存前检查。请手动核对，已有文件会保留。"
                with connect(self.store.database) as db:
                    db.execute("""UPDATE fn_jobs SET status='cloud_check',message=?,updated_at=?,
                        generation=generation+1,lease_until=0,next_run=NULL
                        WHERE id=? AND generation=? AND lease_until=? AND status='review'""",
                        (message, int(time.time()), row["id"], row["generation"], row["lease_until"]))
                self._note(p, message)
        return True

    async def _verify(self, row):
        saved = json.loads(self.store.box.decrypt(row["receipt"]))
        provider, path = saved["provider"], saved["path"]
        if self.center.busy[provider].locked():
            return
        async with self.center.busy[provider]:
            if _grant(self.store, provider) != saved["grant"]:
                with connect(self.store.database) as db:
                    changed = db.execute("""UPDATE fn_jobs SET status='cloud_check',generation=generation+1,
                        message='授权或目录已变化，请手动核对之前的转存，不会重复提交。'
                        WHERE id=? AND generation=? AND status='verifying'""", (row["id"], row["generation"]))
                    if changed.rowcount:
                        db.execute("UPDATE fn_receive SET due=NULL WHERE job=?", (row["id"],))
                return
            p = native.profile(self.store, provider)
            auth = self.center.journal.read(p["slot"])["auth"]
            ok = False
            try:
                dest = await native.verify_path(provider, auth, path)
                file = drive.File("", saved["name"], saved["size"], digest=saved["digest"])
                ok = await drive.arrived(provider, Account(auth["cookie"], dest), file)
            except (drive.DriveError, SkillError):
                pass
            checks = row["checks"] + 1
            now = int(time.time())
            status = "cloud_saved" if ok else "cloud_check" if checks >= 12 else "verifying"
            message = ("已转存并整理到" + providers.DRIVES[provider][0] + "，可在网盘或已连接的播放器中查看。"
                       if ok else "暂未确认文件到达，请核对网盘。系统不会重复转存。")
            with connect(self.store.database) as db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("""UPDATE fn_jobs SET status=?,message=?,updated_at=?,generation=generation+1
                    WHERE id=? AND generation=? AND status='verifying'""",
                    (status, message, now, row["id"], row["generation"])).rowcount:
                    return
                due = None if ok or checks >= 12 else now + min(900, 5 * 2 ** checks)
                db.execute("UPDATE fn_receive SET checks=?,due=? WHERE job=?", (checks, due, row["id"]))
                if ok:
                    db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))
            self._note(p, message)

    async def tick(self):
        row = self._claim()
        if not row:
            return False
        if row["receipt"]:
            await self._verify(row)
            return True
        try:
            await self._attempt(row)
        finally:
            with connect(self.store.database) as db:
                db.execute("""UPDATE fn_jobs SET lease_until=0 WHERE id=? AND generation=? AND lease_until=?""",
                           (row["id"], row["generation"], row["lease_until"]))
        return True

    async def _attempt(self, row):
        card = Card.model_validate_json(row["target"])
        grants = {d: value for d, value in json.loads(row["grants"]).items() if _grant(self.store, d) == value}
        if not grants:
            with connect(self.store.database) as db:
                db.execute("DELETE FROM fn_receive WHERE job=? AND receipt IS NULL AND grants=?",
                           (row["id"], row["grants"]))
            return
        candidates = list(self._candidates(row, grants))
        for provider, share, offer in candidates:
            if self.center.busy[provider].locked() or self.center.running.get(provider):
                continue
            async with self.center.busy[provider]:
                p = native.profile(self.store, provider)
                if _grant(self.store, provider) != grants[provider]:
                    continue
                try:
                    if await self._try(row, card, provider, share, offer, grants[provider]):
                        break
                except (SkillError, drive.DriveError) as exc:
                    self._note(p, str(exc) if isinstance(exc, SkillError) else acquire.message(exc.reason))

    async def run(self):
        while True:
            try:
                async with asyncio.timeout(90):
                    if await self.tick():
                        await asyncio.sleep(0.1)
                        continue
            except Exception as exc:
                LOG.warning("自动转存待核对 (%s)", type(exc).__name__)
            await asyncio.sleep(2)
