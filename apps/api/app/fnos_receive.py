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
from . import cinema, fnos_extract, fnos_schedule, settings, fnos_steward as steward, fnos_series, fnos_inventory
from .database import connect
from .fnos_catalog import Card
from .fnos_skill_types import Entry, SkillError
from .transfer_types import Account, Share

SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_receive (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), grants TEXT NOT NULL,
    receipt BLOB, due INTEGER, checks INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS fn_review_holds (
    job TEXT NOT NULL REFERENCES fn_jobs(id) ON DELETE CASCADE, fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL, PRIMARY KEY(job, fingerprint)
);
"""
LOG = logging.getLogger(__name__)


def fingerprint(key, file):
    return plan.digest([key, file.id, file.path, file.name, file.size, file.digest])


def hold(db, job, key, file, minimum=None):
    row = db.execute("SELECT reason FROM fn_review_holds WHERE job=? AND fingerprint=?",
                     (job, fingerprint(key, file))).fetchone()
    if not row:
        return ""
    if row[0] in quality.LEVELS or row[0] == "sd":
        grade = None if row[0] == "sd" else row[0]
        return "manual" if quality.accepts(minimum, grade) else "resolution"
    return row[0]


def _grant(store, provider):
    p = native.profile(store, provider)
    if p.get("receive") and p.get("destination"):
        return plan.digest([p["slot"], p["receive"], p["destination"]])
    return None


def register(db, store, job, card):
    # Do not pick up the household's backlog when an administrator enables a drive.
    if steward.mode(store) == "cautious" or not card.year or card.kind == "tv" and not (card.season and card.episode):
        return
    grants = {d: value for d in native.DRIVES if (value := _grant(store, d))}
    if grants:
        db.execute("INSERT OR IGNORE INTO fn_receive(job, grants, due) VALUES(?,?,0)",
                   (job, json.dumps(grants)))


def expire(db, store, offer, key):
    # Suppress stale index hits only after the provider has confirmed revocation.
    deleted = db.execute("DELETE FROM fn_candidates WHERE id=? AND job=? AND evidence=?",
                         (offer["id"], offer["job"], offer["evidence"]))
    if deleted.rowcount:
        db.execute("INSERT INTO fn_search_exclusions(job,evidence,until,expired) VALUES(?,?,?,1)",
                   (offer["job"], store.box.encrypt(key.encode()), int(time.time()) + 86400))


def remember_original(jobs, card, original):
    key = (card.id, card.title, card.year)
    valid = isinstance(original, str) and original.isprintable() and 1 <= len(original) <= 160
    jobs.original_titles[key] = (time.monotonic() + 3600, original if valid else "")
    jobs.original_titles.move_to_end(key)
    if len(jobs.original_titles) > 2048:
        jobs.original_titles.popitem(last=False)


async def original_title(jobs, card):
    """Accept only the server's TMDB record. Never use a search label as an alias."""
    key = (card.id, card.title, card.year)
    until, title = jobs.original_titles.get(key, (0, ""))
    if until > time.monotonic():
        return title
    token = jobs.store.values.get("FNOS_TOKEN", "")
    if not card.year or card.id.startswith("sample-") or not re.fullmatch(r"[!-~]{1,4096}", token):
        return ""
    # Rehydrate older subscriptions after a restart with only kind and numeric ID.
    url = f"https://api.themoviedb.org/3/{card.kind}/{card.number}?language=zh-CN"
    with settings.using(jobs.store.values):
        try:
            async with asyncio.timeout(3), fnos_schedule._client() as client:
                if re.fullmatch(r"[0-9a-fA-F]{32}", token):
                    data = await providers._json(client, "GET", url + "&api_key=" + token, follow_redirects=False)
                else:
                    data = await providers._json(client, "GET", url, headers={"Authorization": "Bearer " + token},
                                                 follow_redirects=False)
        except providers._FAILURES:
            return ""
    films = cinema._films([data], card.kind)
    if not films or (films[0].id, films[0].title, films[0].year) != key:
        return ""
    remember_original(jobs, card, films[0].original)
    return jobs.original_titles[key][1]


def matching_files(card, files, original="", *, absolute=None):
    titles = [card]
    if original and original != card.title:
        titles.append(card.model_copy(update={"title": original}))
    seen = set()
    for title in titles:
        for grade, file in _matching_title(title, files):
            # Localized and original names may differ only in punctuation or case.
            if file not in seen:
                seen.add(file)
                yield grade, file
    if absolute:
        for file in files:
            path = file.path or file.name
            if (file not in seen and plan.eligible(Entry(file.id, file.name, False, file.size))
                    and PurePosixPath(path).name == file.name
                    and fnos_series.matches(card, path, absolute, original)):
                seen.add(file)
                yield quality.resolution(file.name.replace(card.title, "")), file


def _conflicting_metadata(card, path):
    """Folder names can contradict a match, never establish it on their own."""
    if card.episode and fnos_series.ambiguous(path, card.title):
        return True
    title = fnos_extract._tokens(card.title)
    for part in path.split("/"):
        text = fnos_extract._tokens(part)
        if any(number != str(card.number) for number in re.findall(r"tmdb(?: *id)? *(\d+)", text)):
            return True
        # The marker can itself be part of a legitimate title, e.g. a spin-off.
        tags = (" " + text + " ").replace(" " + title + " ", " ", 1)
        if (fnos_extract._BONUS.search(tags)
                or re.search(r"试看|試看|外传|外傳|速看|集锦|宣传片|(?<!导演)剪辑(?!版)", tags)
                or any(n != card.season for n in fnos_extract._numbers(fnos_extract._SEASON, tags))
                or any(n != card.episode for n in fnos_extract._numbers(fnos_extract._EPISODE, tags))):
            return True
    return False


def _matching_title(card, files):
    for file in files:
        if (not acquire.match(card, file) or not plan.eligible(Entry(file.id, file.name, False, file.size))
                or _conflicting_metadata(card, file.path or file.name)):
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
        yield grade, file


def _choose(card, files, original="", *, absolute=None, strategy="smart"):
    choices = [(quality.rank(grade), file) for grade, file in matching_files(card, files, original, absolute=absolute)
               if quality.accepts(card.quality, grade)]
    if choices:
        best = min(rank for rank, _ in choices)
        same = [f for rank, f in choices if rank == best]
        if len(same) == 1:
            return same[0]
        # A strong digest plus size proves these are byte-identical versions.
        # Auto mode can select one without acting on two copies.
        if (strategy == "auto" and same[0].digest and len({(f.digest, f.size) for f in same}) == 1):
            return max(same, key=lambda f: bool(f.subtitles))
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
                AND ((j.status='review' AND r.receipt IS NULL AND ?
                      AND NOT EXISTS (SELECT 1 FROM fn_upgrades u WHERE u.job=j.id))
                     OR (j.status='verifying' AND r.receipt IS NOT NULL))
                ORDER BY r.due, r.rowid LIMIT 1""", (now, now, steward.mode(self.store) != "cautious")).fetchone()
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
            card = Card.model_validate_json(row["target"])
            coverage = fnos_series.coverage(db, self.jobs, card)
            def order(offer):
                item = self.jobs._evidence(offer)
                grade = item.qualities[0] if item.qualities else None
                score = steward.offer_score(card, item, coverage.get(item.key, 0))
                return (offer["origin"] != "manual", not quality.accepts(card.quality, grade),
                        not item.recommendation, -score, -coverage.get(item.key, 0))
            for offer in sorted(offers, key=order):
                if offer["origin"] != "manual" and discovery.paused(self.store):
                    continue
                item = self.jobs._evidence(offer)
                provider, _, key = item.key.partition(":")
                if (not item.manual_only and item.key not in excluded and provider in grants and item.verdict != "invalid"
                        and (offer["origin"] == "manual" or not preferred or provider in preferred)
                        and _grant(self.store, provider) == grants[provider]):
                    yield provider, Share(key, item.code), offer

    def _note(self, p, message):
        data = self.center.journal.read(p["slot"])
        data["receipt"] = dict(message=message, at=int(time.time()))
        self.center.journal.put(p["slot"], data)

    async def _try(self, row, card, provider, share, offer, grant, *, selected=None, authorized=None, reauthorize=None, duplicate=False):
        p = native.profile(self.store, provider)
        revision = self.store.revision

        file = None
        with connect(self.store.database) as db:
            absolute = fnos_series.absolute(db, self.jobs.scope, card)
            upgrade = steward.upgrading(db, row["id"])

        def current(db):
            if selected is None and (steward.mode(self.store) == "cautious" or upgrade):
                return False
            existing = fnos_inventory.lookup(db, self.store, card, private=True)
            if existing and upgrade and quality.accepts(card.quality, existing["quality"]):
                return False
            if existing and not upgrade and not duplicate:
                return False
            if absolute != fnos_series.absolute(db, self.jobs.scope, card):
                return False
            if file:
                reason = hold(db, row["id"], provider + ":" + share.share_id, file, card.quality)
                if reason and (selected is None or reason != "manual"):
                    return False
            return (self.jobs.wall_only and self.store.revision == revision and _grant(self.store, provider) == grant
                    and (selected is None or authorized is not None and authorized())
                    and db.execute("""SELECT 1 FROM fn_jobs j JOIN fn_candidates c ON j.id=c.job
                        LEFT JOIN fn_receive r ON r.job=j.id WHERE j.id=? AND j.generation=? AND j.status='review'
                        AND c.id=? AND c.expires_at>? AND j.lease_until=? AND j.lease_until>?
                        AND r.receipt IS NULL AND (r.job IS NOT NULL OR ?)""",
                        (row["id"], row["generation"], offer["id"], time.time(), row["lease_until"],
                         time.time(), selected is not None)).fetchone())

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
        try:
            files = await drive.inspect(provider, share, Account(cookie, folder))
        except drive.DriveError as exc:
            if exc.reason == "expired":
                with self.jobs.transaction() as db:
                    if current(db):
                        expire(db, self.store, offer, provider + ":" + share.share_id)
            raise
        if selected is not None:
            # Approval applies only to this exact entry. Never substitute a better match.
            if selected not in files:
                raise SkillError("分享文件已改变，请重新核验。")
            file = selected
        else:
            file = _choose(card, files, await original_title(self.jobs, card), absolute=absolute,
                           strategy=steward.mode(self.store))
        if not file:
            self._note(p, "暂未找到唯一符合片名、年份、季集和画质要求的视频，继续寻找。")
            return False
        if selected is None:
            with connect(self.store.database) as db:
                if hold(db, row["id"], provider + ":" + share.share_id, file):
                    return False
        check()
        await native.verify_path(provider, auth, base)
        if selected is not None:
            await reauthorize()
        folders = _folders(card)
        grade = quality.resolution(file.name.replace(card.title, ""))
        if upgrade:
            if not grade or not quality.accepts(card.quality, grade):
                raise SkillError("升级版必须标明符合目标的画质。")
            folders = (*folders[:-1], f"{folders[-1]} - {grade.upper()}")
        path = await native.prepare_folder(provider, auth, base, folders, check)
        if not path:
            self._note(p, "影片目录已存在，未覆盖或重复转存。请在网盘核对。")
            return False
        receipt = self.store.box.encrypt(json.dumps(dict(provider=provider, grant=grant, path=path,
            name=file.name, size=file.size, digest=file.digest, grade=grade)).encode())
        submitted = False

        def before_write():
            nonlocal submitted
            with connect(self.store.database) as db:
                db.execute("BEGIN IMMEDIATE")
                if not current(db):
                    return False
                now = int(time.time())
                if selected is not None:
                    # A one-file approval authorizes verification of this receipt only.
                    db.execute("INSERT OR IGNORE INTO fn_receive(job,grants,due) VALUES(?, '{}',NULL)", (row["id"],))
                db.execute("UPDATE fn_receive SET receipt=?,due=? WHERE job=?", (receipt, now + 8, row["id"]))
                steward.log(db, self.store, row["id"], "submit",
                            "已手动确认单文件转存" if selected else "规则匹配，已提交单文件转存",
                            quality=grade, provider=provider, size=file.size)
                db.execute("""UPDATE fn_jobs SET status='verifying',message='正在核对网盘转存结果',
                    updated_at=?,generation=generation+1,lease_until=0,next_run=NULL WHERE id=?""", (now, row["id"]))
            submitted = True
            return True

        async def verify_destination():
            folder = await native.verify_path(provider, auth, path)
            if selected is not None:
                await reauthorize()
            return folder

        # Recheck the entire path after share enumeration. A failed preflight leaves
        # the newly created folder untouched and requires manual inspection.
        try:
            check()
            await drive.save(provider, share, Account(cookie, path[-1][0]), file,
                             before_write=before_write, empty_only=True,
                             verify_destination=verify_destination)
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
        return selected is None or submitted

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
                    from . import fnos_drive_library
                    fnos_drive_library.received(self.store, db, provider, path)
                    db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))
                    upgrade = db.execute("SELECT previous FROM fn_upgrades WHERE job=?", (row["id"],)).fetchone()
                    if upgrade and steward.unpack(self.store, upgrade[0])["managed"] and self.jobs.follows.covered(db, row):
                        db.execute("INSERT OR IGNORE INTO fn_managed(job) VALUES(?)", (row["id"],))
                    db.execute("DELETE FROM fn_upgrades WHERE job=?", (row["id"],))
                    steward.log(db, self.store, row["id"], "verified", "已在网盘回读并确认文件",
                                quality=saved.get("grade"), provider=provider, size=file.size)
                elif status == "cloud_check":
                    steward.log(db, self.store, row["id"], "receipt", "到达状态不明，停止自动重试")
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
        with connect(self.store.database) as db:
            if fnos_inventory.lookup(db, self.store, card, private=True):
                steward.log(db, self.store, row["id"], "duplicate", "已有库存，已阻止自动转存")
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
