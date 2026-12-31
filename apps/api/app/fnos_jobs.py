"""Persistent subscriptions, single-file drive saves and independent library checks."""
import asyncio
import json
import logging
import random
import time
from collections import OrderedDict
from contextlib import contextmanager
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from . import fnos_acquire as acquire, fnos_catalog as catalog, fnos_drive, fnos_live, fnos_sources as sources
from .database import connect
from . import fnos_bundles, fnos_discovery as discovery, fnos_quality as quality, providers, settings
from .fnos_follows import Follows, SCHEMA as FOLLOW_SCHEMA
from . import fnos_receive, fnos_review, fnos_steward as steward, fnos_inventory, fnos_series
from .setup_store import SetupStore

LEASE = 110  # live library lookup plus a bounded drive preflight
DEMO_RETRY = 6
INDEX_DELAY = 7
MAX_ACTIVE = 250
MAX_CANDIDATES = 12
LOG = logging.getLogger(__name__)

# Each job represents one target, shared by overlapping subscriptions. It survives
# cancellation and reactivation, as does any previously issued receipt.
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_jobs (
    id TEXT PRIMARY KEY, library TEXT NOT NULL, film TEXT NOT NULL, season INTEGER NOT NULL,
    episode INTEGER NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_run INTEGER, updated_at INTEGER NOT NULL,
    generation INTEGER NOT NULL DEFAULT 0, lease_until INTEGER NOT NULL DEFAULT 0,
    UNIQUE(library, film, season, episode)
);
CREATE INDEX IF NOT EXISTS fn_due ON fn_jobs(library, next_run);
CREATE TABLE IF NOT EXISTS fn_candidates (
    id TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES fn_jobs(id),
    origin TEXT NOT NULL, evidence BLOB NOT NULL, expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS fn_offers ON fn_candidates(job);
CREATE TABLE IF NOT EXISTS fn_resolutions (
    offer TEXT NOT NULL, grade TEXT NOT NULL,
    PRIMARY KEY (offer, grade)
);
CREATE TRIGGER IF NOT EXISTS fn_drop_resolutions AFTER DELETE ON fn_candidates
BEGIN
    DELETE FROM fn_resolutions WHERE offer=OLD.id;
END;
CREATE TABLE IF NOT EXISTS fn_operations (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), receipt TEXT UNIQUE NOT NULL,
    submitted_at INTEGER NOT NULL, visible_at INTEGER NOT NULL, confirmed_offer TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS fn_watches (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), offer TEXT UNIQUE NOT NULL,
    checks INTEGER NOT NULL DEFAULT 0
);
"""


def selection(store: SetupStore) -> catalog.Selection | None:
    try:
        return catalog.Selection.model_validate_json(store.values.get("FNOS_LIBRARY", ""))
    except ValidationError:
        return None


def public(row):
    return {"id": row["id"], "target": catalog.Card.model_validate_json(row["target"]).model_dump(exclude_none=True),
            **{key: row[key] for key in ("status", "message", "attempts", "next_run", "updated_at")}}


def _update(db, row, status, message, due):
    db.execute("""UPDATE fn_jobs SET status=?, message=?, next_run=?, updated_at=?, lease_until=0,
                  generation=generation+1 WHERE id=?""", (status, message, due, int(time.time()), row["id"]))


def _later(attempts: int, failure: bool = False, *, wall_search: bool = False) -> int:
    # Back off on errors and empty searches. Spread requests after a NAS restart.
    # A wall-only search needs neither a slow library scan nor an indexing grace period.
    initial = 90 if failure else (60 if wall_search else 900)
    delay = min(600 if wall_search else 21600, initial * 2 ** min(8, max(0, attempts - 1)))
    return int(time.time()) + random.randint(delay, delay + delay // 5)


# Scope precisely the work affected by a change of automatic search source.
_PENDING_SEARCH = """library=? AND status IN ('queued','searching','waiting','review')
    AND NOT EXISTS (SELECT 1 FROM fn_saves WHERE job=fn_jobs.id)
    AND NOT EXISTS (SELECT 1 FROM fn_watches WHERE job=fn_jobs.id)
    AND NOT EXISTS (SELECT 1 FROM fn_operations WHERE job=fn_jobs.id)"""


class Jobs:
    def __init__(self, store: SetupStore):
        self.store = store
        self.wake = asyncio.Event()
        self.resource_check = asyncio.Lock()
        self.reviews = fnos_review.Book()
        self.seen = OrderedDict()
        self.original_titles = OrderedDict()
        self.batch = sources.SeriesBatch()
        self.tickets = acquire.Tickets()
        with connect(store.database) as db:
            db.executescript(SCHEMA + acquire.SCHEMA + FOLLOW_SCHEMA + fnos_bundles.SCHEMA + discovery.SCHEMA
                             + fnos_receive.SCHEMA + steward.SCHEMA)
        self.follows = Follows(self)
        self.bundles = fnos_bundles.Bundles(self)

    @contextmanager
    def transaction(self):
        # Atomic claim and generation checks, never hold the database during HTTP.
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            yield db
        self.wake.set()

    @property
    def wall_only(self):
        return self.store.values.get("FNOS_WALL_ONLY") == "1" or not self.store.values.get("FNOS_LIBRARY")

    @property
    def scope(self):
        if self.wall_only:
            return "wall"
        config = acquire.live(self.store)
        if config:
            return acquire.scope(config)
        current = selection(self.store)
        if not current:
            raise HTTPException(409, "请先由管理员选择共享片库")
        return current.library_id

    @property
    def mode(self):
        if discovery.paused(self.store):
            return "manual"
        mode = self.store.values.get("FNOS_SEARCH_MODE", "demo")
        return "manual" if self.wall_only and mode == "demo" else mode

    def remember(self, feed):
        # A family request may not turn a fabricated title into a PanSou query.
        for film in feed.items:
            if getattr(film, "original", ""):
                fnos_receive.remember_original(self, film, film.original)
            self.seen[film.id] = film.title, film.year
            self.seen.move_to_end(film.id)
            if len(self.seen) > 2048:
                self.seen.popitem(last=False)
        return feed

    def availability(self, db, batch):
        # Never satisfy live checks with a simulated item or elapsed time.
        if self.wall_only:
            return {"mode": "wall", "configured": True, "results": [
                {"status": "missing", "entry": "none", "reason": "仅找片，不检查飞牛片库", "episodes": []}
                for _ in batch.targets]}
        if acquire.live(self.store):
            return catalog.availability(None, batch)
        current = selection(self.store)
        if not current:
            return catalog.availability(None, batch)
        ids = {card.id for card in batch.targets}
        marks = ",".join("?" for _ in ids)
        imported = db.execute(f"""SELECT j.target FROM fn_jobs j JOIN fn_operations op ON op.job=j.id
                                 WHERE j.library=? AND op.visible_at<=? AND j.film IN ({marks})""",
                              (current.library_id, int(time.time()), *ids))
        return catalog.availability(current, batch, tuple(catalog.Card.model_validate_json(r[0]) for r in imported))

    async def lookup(self, batch):
        config = acquire.live(self.store)
        if self.wall_only or not config:
            with connect(self.store.database) as db:
                return self.availability(db, batch)
        revision = self.store.revision
        result = await fnos_live.availability(config, batch)
        if revision != self.store.revision:
            raise HTTPException(409, "设置已变化，请刷新后重试")
        return result

    async def library_status(self, card):
        result = await self.lookup(catalog.Batch(targets=[card]))
        return result["results"][0]["status"]

    def _state(self, db, card):
        if self.wall_only:
            existing = fnos_inventory.lookup(db, self.store, card)
            if existing:
                return "present"
        return self.availability(db, catalog.Batch(targets=[card]))["results"][0]["status"]

    def _get(self, db, job):
        row = db.execute("SELECT * FROM fn_jobs WHERE id=? AND library=?", (job, self.scope)).fetchone()
        if not row:
            raise HTTPException(404, "当前片库没有此订阅")
        return row

    def get(self, job):
        with connect(self.store.database) as db:
            return self._summary(db, self._get(db, job))

    def active_offers(self, db, job):
        """Bound by the per-job candidate limit. Never trust an expired search result."""
        now = time.time()
        revoked = {self.store.box.decrypt(r[0]).decode() for r in db.execute(
            "SELECT evidence FROM fn_search_exclusions WHERE job=? AND expired=1 AND until>?", (job, now))}
        rows = db.execute("""SELECT * FROM fn_candidates WHERE job=? AND expires_at>?
                             ORDER BY origin='manual' DESC, rowid""", (job, now))
        return [(row, item) for row in rows if (item := self._evidence(row)).verdict != "invalid"
                and item.key not in revoked]

    def _summary(self, db, row):
        item = public(row)
        if self.wall_only and steward.upgrading(db, row["id"]):
            item["upgrading"] = True
        item["quality_editable"] = self._quality_editable(db, row)
        if row["status"] == "review":
            offers = self.active_offers(db, row["id"])
            item["candidate_count"] = len(offers)
            if not offers:
                # Local handoff can also be in review, without any cloud search history.
                history = db.execute("""SELECT 1 FROM fn_candidates WHERE job=?
                    UNION ALL SELECT 1 FROM fn_search_exclusions WHERE job=? AND expired=1 LIMIT 1""",
                    (row["id"], row["id"])).fetchone()
                if history:
                    item.update(status="waiting", qualities=[], message="上次找到的资源已过期，继续寻找")
                else:
                    del item["candidate_count"]
                    item["qualities"] = []
                return item
            preferred = discovery.preferred_drives(self.store)
            if preferred and self.mode in ("sites", "pansou"):
                summary = self._drive_summary(db, row, item, preferred, offers)
                if summary:
                    return summary
            # Aggregate only. Family clients never receive file names, links or drive credentials.
            grades = {q for _, candidate in offers for q in candidate.qualities}
            item["qualities"] = [q for q in quality.LEVELS if q in grades]
            if minimum := item["target"].get("quality"):
                if not any(quality.accepts(minimum, q) for q in grades):
                    item["message"] = "暂未找到所选画质，仍在继续寻找"
        return item

    def _drive_summary(self, db, row, item, preferred, offers):
        """Derive a public hint from *current* offers, even after expiry or a quality change."""
        groups = {"preferred": [], "alternative": []}
        now = time.time()
        minimum = item["target"].get("quality")
        excluded = {self.store.box.decrypt(r[0]).decode() for r in db.execute(
            "SELECT evidence FROM fn_search_exclusions WHERE job=? AND until>?", (row["id"], now))}
        matched = False
        for offer, candidate in offers:
            drive = candidate.key.partition(":")[0]
            if drive in preferred:
                groups["preferred"].append((drive, candidate.qualities))
                if not candidate.manual_only and candidate.key not in excluded and (not minimum or any(
                        quality.accepts(minimum, q) for q in candidate.qualities)):
                    matched = True
            elif offer["origin"] == "pansou" and drive in providers.DRIVES:
                groups["alternative"].append((drive, candidate.qualities))
        own, other = groups["preferred"], groups["alternative"]
        if not own and not other:
            return None
        # A lower quality on our own drive remains selectable even if a different
        # account has 4K. Only advertise a downgrade for the group shown.
        scope = "preferred" if matched or not other or any(grades for _, grades in own) else "alternative"
        grades = {q for _, choices in groups[scope] for q in choices}
        item.update(quality_scope=scope, qualities=[q for q in quality.LEVELS if q in grades])
        if other and not matched:
            item["other_providers"] = list(dict.fromkeys(providers.DRIVES[drive][0] for drive, _ in other))
            item["message"] = "已选网盘暂未找到符合要求的资源，后台会继续寻找"
        elif minimum and not any(quality.accepts(minimum, q) for q in grades):
            item["message"] = "已选网盘暂无所需画质，后台会继续寻找"
        return item

    def _quality_editable(self, db, row):
        # A search lease can be superseded. A review lease belongs to the
        # receiver and may already be preparing folders on the user's drive.
        if steward.upgrading(db, row["id"]):
            return False
        editable = db.execute("""SELECT 1 FROM fn_jobs WHERE id=? AND """ + _PENDING_SEARCH + """
            AND (status!='review' OR lease_until<=?)
            AND NOT EXISTS (SELECT 1 FROM fn_receive WHERE job=fn_jobs.id AND receipt IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM fn_managed WHERE job=fn_jobs.id)""",
            (row["id"], row["library"], time.time())).fetchone()
        return bool(editable) and not (row["season"] > 0 and self.follows.covered(db, row))

    def change_quality(self, job, expected, grade):
        """Change an independent subscription in place even after an empty search."""
        with self.transaction() as db:
            row = self._get(db, job)
            card = catalog.Card.model_validate_json(row["target"])
            if card.quality != expected or not self._quality_editable(db, row):
                raise HTTPException(409, "订阅进度或画质已变化，请刷新后重新选择")
            if grade != expected:
                updated = card.model_copy(update={"quality": grade})
                db.execute("UPDATE fn_jobs SET target=?, attempts=0 WHERE id=?", (updated.model_dump_json(), job))
                # Keep existing grants, manual offers and expired-share exclusions.
                # _update invalidates any older search still awaiting a response.
                db.execute("DELETE FROM fn_search_log WHERE job=?", (job,))
                db.execute("UPDATE fn_receive SET due=0 WHERE job=? AND receipt IS NULL", (job,))
                if discovery.paused(self.store):
                    _update(db, row, "waiting", "画质已更新，恢复自动找片后将重新寻找", None)
                else:
                    _update(db, row, "queued", "画质已更新，正在重新寻找", int(time.time()))
            return {**self._summary(db, self._get(db, job)), "managed": False}

    def accept_quality(self, job, grade):
        with self.transaction() as db:
            row = self._get(db, job)
            card = catalog.Card.model_validate_json(row["target"])
            summary = self._summary(db, row)
            available = summary.get("qualities", [])
            if (steward.upgrading(db, job) or not card.quality or grade not in available or any(quality.accepts(card.quality, q) for q in available)
                    or self._save(db, job) or self._watch(db, job)):
                raise HTTPException(409, "候选或画质要求已变化，请刷新后重新选择")
            updated = card.model_copy(update={"quality": grade})
            db.execute("UPDATE fn_jobs SET target=? WHERE id=?", (updated.model_dump_json(), job))
            _update(db, row, "review", "已接受较低画质，等待管理员核对", row["next_run"])
            db.execute("UPDATE fn_receive SET due=0 WHERE job=? AND receipt IS NULL", (job,))
            managed = db.execute("SELECT 1 FROM fn_managed WHERE job=?", (job,)).fetchone()
            return {**self._summary(db, self._get(db, job)), "managed": bool(managed)}

    def room(self, db):
        # Completed auto-episodes belong to their rule and do not consume the
        # household's pending queue budget indefinitely.
        count = db.execute("""SELECT COUNT(*) FROM fn_jobs j LEFT JOIN fn_managed m ON j.id=m.job
                              WHERE library=? AND status!='cancelled'
                              AND NOT EXISTS (SELECT 1 FROM fn_follow_parked p WHERE p.job=j.id)
                              AND (m.job IS NULL OR status NOT IN ('ready','cloud_saved'))""", (self.scope,)).fetchone()[0]
        return count < MAX_ACTIVE

    def _start(self, db, card, *, managed):
        now = int(time.time())
        key = (self.scope, card.id, card.season if card.season is not None else -1, card.episode or 0)
        row = db.execute("""SELECT * FROM fn_jobs WHERE library=? AND film=? AND season=? AND episode=?""",
                         key).fetchone()
        if row:
            known = catalog.Card.model_validate_json(row["target"])
            if (known.title, known.year) != (card.title, card.year):
                raise HTTPException(409, "影片资料有变化，请刷新后核对")
            if not managed:
                if db.execute("SELECT 1 FROM fn_follow_parked WHERE job=?", (row["id"],)).fetchone():
                    if not self.room(db):
                        raise HTTPException(429, "家庭订阅已满，请先整理想看列表")
                    db.execute("DELETE FROM fn_follow_parked WHERE job=?", (row["id"],))
                db.execute("DELETE FROM fn_managed WHERE job=?", (row["id"],))
            if row["status"] != "cancelled":
                if known.quality != card.quality:
                    raise HTTPException(409, "家人已为这部影片选过画质，请先查看现有订阅")
                return self._summary(db, row), False
        elif not managed and (catalog.SAMPLE_TITLES.get(card.id) or self.seen.get(card.id)) != (card.title, card.year):
            raise HTTPException(422, "请先在影视墙搜索并核对这部影片")
        if not managed and not self.room(db):
            raise HTTPException(429, "家庭订阅已满，请先整理想看列表")
        job = row["id"] if row else uuid4().hex
        if row:
            db.execute("UPDATE fn_jobs SET attempts=0, target=? WHERE id=?", (card.model_dump_json(), job))
        else:
            db.execute("""INSERT INTO fn_jobs(id,library,film,season,episode,target,status,message,updated_at)
                          VALUES(?,?,?,?,?,?,'queued','',?)""", (job, *key, card.model_dump_json(), now))
        row = self._get(db, job)
        if self.wall_only:
            fnos_receive.register(db, self.store, job, card)
            steward.log(db, self.store, job, "subscription", "追剧新增待补集数" if managed else "已加入家庭订阅")
        if managed:
            db.execute("INSERT OR IGNORE INTO fn_managed(job) VALUES(?)", (job,))
        if self.wall_only and db.execute("""UPDATE fn_receive SET due=0,checks=0
                                           WHERE job=? AND receipt IS NOT NULL""", (job,)).rowcount:
            _update(db, row, "verifying", "正在核对之前的转存，不会重复提交", None)
        elif not managed and self._state(db, card) == "present":
            self.mark_ready(db, row)
        else:
            _update(db, row, "queued", "已保存想看，正在找片" if self.wall_only else "已保存想看，等待后台查库", now)
        return self._summary(db, self._get(db, job)), True

    def add_episode(self, db, card):
        self._start(db, card, managed=True)

    def subscribe(self, card):
        if (self.wall_only or acquire.live(self.store)) and card.id in catalog.EXAMPLES:
            raise HTTPException(422, "真实片库请使用 TMDB 条目")
        with self.transaction() as db:
            return self._start(db, card, managed=False)

    def mark_ready(self, db, row):
        message = "飞牛影视已收录" if acquire.live(self.store) else "已核对模拟片库，影片已入库"
        if self.wall_only:
            message = "共享片库已有本集" if row["episode"] else "共享片库已有这部影片"
            steward.log(db, self.store, row["id"], "library", message)
        _update(db, row, "ready", message, None)
        db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))
        db.execute("DELETE FROM fn_saves WHERE job=? AND phase='queued'", (row["id"],))

    @staticmethod
    def recheck(db, row):
        _update(db, row, "queued", "即将重新核对片库", int(time.time()))

    @staticmethod
    def stop(db, row):
        db.execute("DELETE FROM fn_follow_parked WHERE job=?", (row["id"],))
        fnos_bundles.Bundles.stop(db, row["id"])
        _update(db, row, "cancelled", "已停止寻找，保留已收录影片", None)
        for table in ("fn_candidates", "fn_managed", "fn_search_log", "fn_search_exclusions", "fn_review_holds", "fn_watches"):
            db.execute(f"DELETE FROM {table} WHERE job=?", (row["id"],))
        db.execute("DELETE FROM fn_saves WHERE job=? AND phase='queued'", (row["id"],))
        db.execute("DELETE FROM fn_receive WHERE job=? AND receipt IS NULL", (row["id"],))

    def cancel(self, job):
        with self.transaction() as db:
            row = self._get(db, job)
            if db.execute("SELECT 1 FROM fn_managed WHERE job=?", (job,)).fetchone():
                raise HTTPException(409, "这集由追剧订阅管理，请在追剧进度中停止追剧")
            if steward.upgrading(db, job):
                raise HTTPException(409, "请先在审核中心停止画质升级，保留原版。")
            if row["status"] != "cancelled" and row["season"] > 0 and self.follows.covered(db, row):
                # Drop only the independent subscription. Keep the same work and
                # receipt alive while at least one series rule still needs it.
                db.execute("INSERT INTO fn_managed(job) VALUES(?)", (job,))
                return {**public(row), "status": "cancelled", "message": "已取消单集订阅，追剧仍在继续"}
            self.stop(db, row)
            if self.wall_only:
                steward.log(db, self.store, job, "cancel", "已停止订阅，已有文件保持不变")
            return public(self._get(db, job))

    def retry(self, job):
        with self.transaction() as db:
            row = self._get(db, job)
            if row["status"] in ("cancelled", "ready", "cloud_saved", "cloud_check") or (
                    self.wall_only and row["status"] in ("submitted", "verifying")):
                raise HTTPException(409, "订阅已结束")
            self.recheck(db, row)

    def changed(self, *, source=False):
        """Invalidate in-flight results and pause old scopes without losing subscriptions."""
        self.tickets = acquire.Tickets()
        self.batch = sources.SeriesBatch()
        with self.transaction() as db:
            for bundle in db.execute("SELECT job FROM fn_bundles WHERE phase='queued'").fetchall():
                self.bundles.stop(db, bundle["job"])
            db.execute("DELETE FROM fn_saves WHERE phase='queued'")
            db.execute("UPDATE fn_follows SET generation=generation+1, next_run=?, error=?",
                       (int(time.time()), "设置有变化，正在核对追剧进度"))
            if source:
                db.execute("DELETE FROM fn_search_log")
                db.execute("DELETE FROM fn_candidates WHERE origin='pansou'")
                db.execute("""UPDATE fn_jobs SET attempts=0 WHERE status NOT IN ('ready','cancelled','cloud_saved')
                              AND NOT EXISTS (SELECT 1 FROM fn_operations WHERE job=fn_jobs.id)""")
            db.execute("""UPDATE fn_jobs SET generation=generation+1, lease_until=0, next_run=?,
                          status='queued', message='设置有变化，正在重新核对'
                          WHERE status!='cancelled' AND NOT
                          (library='wall' AND status IN ('submitted','cloud_saved','cloud_check','verifying')
                           AND next_run IS NULL)""", (int(time.time()),))
        if not source:
            self.seen.clear()

    def search_counts(self):
        with connect(self.store.database) as db:
            pending = db.execute("SELECT COUNT(*) FROM fn_jobs WHERE " + _PENDING_SEARCH, (self.scope,)).fetchone()[0]
            follows = db.execute("SELECT COUNT(*) FROM fn_follows WHERE library=?", (self.scope,)).fetchone()[0]
        return pending, follows

    def pause_companion(self):
        self.batch = sources.SeriesBatch()
        with self.transaction() as db:
            db.execute("""UPDATE fn_jobs SET generation=generation+1, lease_until=0,
                          status='waiting', message='自动找片已暂停'
                          WHERE """ + _PENDING_SEARCH, (self.scope,))

    def preferences_changed(self, message="已更新网盘偏好，正在重新寻找"):
        """Expedite only unfinished discovery, never interrupt saves, watches or imports."""
        self.batch = sources.SeriesBatch()
        if self.mode not in ("sites", "pansou"):
            return
        with self.transaction() as db:
            db.execute("""UPDATE fn_jobs SET generation=generation+1, lease_until=0, next_run=?,
                          status='queued', message=? WHERE """ + _PENDING_SEARCH,
                       (int(time.time()), message, self.scope))

    def _evidence(self, row):
        return sources.Candidate.model_validate_json(self.store.box.decrypt(row["evidence"]))

    def listing(self, *, admin=False):
        now = int(time.time())
        with connect(self.store.database) as db:
            rows = db.execute("""SELECT j.*, m.job IS NOT NULL AS managed, w.job IS NOT NULL AS watching
                                 FROM fn_jobs j LEFT JOIN fn_managed m ON m.job=j.id
                                 LEFT JOIN fn_watches w ON w.job=j.id WHERE library=? AND status!='cancelled'
                                 ORDER BY updated_at DESC, j.rowid DESC""", (self.scope,))
            items = {}
            for row in rows:
                item = {**self._summary(db, row), "managed": bool(row["managed"])}
                if admin:
                    item.update(candidates=[], watching=bool(row["watching"]) and row["status"] != "ready")
                items[row["id"]] = item
            if admin:
                preferred = discovery.preferred_drives(self.store)
                positions = {}
                rank = {}
                for log in db.execute("""SELECT l.* FROM fn_search_log l JOIN fn_jobs j ON j.id=l.job
                                        WHERE j.library=? AND j.status!='cancelled'""", (self.scope,)):
                    record = json.loads(self.store.box.decrypt(log["trace"]))
                    items[log["job"]]["trace"] = record["trace"]
                    positions[log["job"]] = {key: i for i, key in enumerate(record["order"])}
                for offer in db.execute("""SELECT c.* FROM fn_candidates c JOIN fn_jobs j ON j.id=c.job
                                           WHERE j.library=? AND c.expires_at>? AND j.status!='cancelled'
                                           ORDER BY c.origin='manual' DESC, c.rowid""", (self.scope, now)):
                    candidate = self._evidence(offer)
                    drive = candidate.key.partition(":")[0]
                    preference = {}
                    if preferred and offer["origin"] == "pansou":
                        if drive not in preferred and "other_providers" not in items[offer["job"]]:
                            continue
                        preference["preference"] = "preferred" if drive in preferred else "alternative"
                    rank[offer["id"]] = positions.get(offer["job"], {}).get(candidate.key, MAX_CANDIDATES)
                    items[offer["job"]]["candidates"].append({
                        "id": offer["id"], "expires_at": offer["expires_at"],
                        "drive": drive, **preference,
                        "source": candidate.source or ("手动提供" if offer["origin"] == "manual" else "PanSou"),
                        "recommendation": candidate.recommendation, "qualities": candidate.qualities,
                        **candidate.model_dump(include={"label", "provider", "url", "files", "code", "reason"}),
                    })
                for item in items.values():
                    item["candidates"].sort(key=lambda c: (c.get("preference") == "alternative", rank[c["id"]]))
        return list(items.values())

    def _add(self, db, job, candidate, origin):
        if candidate.verdict == "invalid":
            return
        expires = int(time.time()) + (86400 if origin == "manual" else 1800)
        if candidate.expires_at is not None:
            expires = min(expires, candidate.expires_at)
        if expires <= time.time():
            return
        rows = db.execute("SELECT * FROM fn_candidates WHERE job=?", (job,)).fetchall()
        for row in rows:
            old = self._evidence(row)
            if old.key != candidate.key:
                continue
            if origin == "pansou" and (row["origin"] == "manual" or old == candidate):
                return
            # New evidence requires a fresh confirmation, even for the same URL.
            db.execute("DELETE FROM fn_candidates WHERE id=?", (row["id"],))
            break
        else:
            if len(rows) >= MAX_CANDIDATES:
                if origin == "manual":
                    raise HTTPException(409, "候选已满，请稍后再添加")
                return
        evidence = self.store.box.encrypt(candidate.model_dump_json().encode())
        offer = uuid4().hex
        db.execute("INSERT INTO fn_candidates VALUES(?,?,?,?,?)", (offer, job, origin, evidence, expires))
        db.executemany("INSERT INTO fn_resolutions VALUES(?,?)", [(offer, q) for q in candidate.qualities])

    def manual(self, job, body):
        with self.transaction() as db:
            row = self._get(db, job)
            card = catalog.Card.model_validate_json(row["target"])
            if (row["status"] in ("cancelled", "ready", "submitted", "cloud_saved", "cloud_check")
                    or self.wall_only and row["status"] == "verifying"
                    or self._state(db, card) == "present" and not steward.upgrading(db, job)
                    or self._save(db, job) or self._watch(db, job)):
                raise HTTPException(409, "订阅已结束或已提交")
            try:
                candidate = sources.manual(card, body.url, body.label, body.files, body.code)
            except ValueError:
                raise HTTPException(422, "请核对分享链接、提取码和文件清单") from None
            if candidate.verdict == "invalid":
                raise HTTPException(422, "该分享无效或与目标影片不符")
            db.execute("DELETE FROM fn_candidates WHERE expires_at<=?", (int(time.time()),))
            self._add(db, job, candidate, "manual")
            db.execute("UPDATE fn_receive SET due=0 WHERE job=? AND receipt IS NULL", (job,))
            _update(db, row, "review", "有候选待管理员核对，后台会继续寻找",
                    _later(1, wall_search=self.wall_only and self.mode in ("sites", "pansou")))

    def _submit(self, db, row, confirmed_offer=None):
        if self.wall_only or acquire.live(self.store):
            raise HTTPException(409, "真实片库不接受模拟回执")
        now = int(time.time())
        db.execute("INSERT OR IGNORE INTO fn_operations VALUES(?,?,?,?,?)",
                   (row["id"], uuid4().hex, now, now + INDEX_DELAY, confirmed_offer))
        _update(db, row, "submitted", "已收到模拟回执，等待片库收录", now + INDEX_DELAY)
        db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))

    def confirm(self, candidate_id):
        if self.wall_only or acquire.live(self.store):
            raise HTTPException(409, "请先读取分享并确认单个文件")
        with self.transaction() as db:
            previous = db.execute("SELECT job FROM fn_operations WHERE confirmed_offer=?", (candidate_id,)).fetchone()
            if previous:
                self._get(db, previous["job"])
                return
            offer = db.execute("SELECT * FROM fn_candidates WHERE id=?", (candidate_id,)).fetchone()
            if not offer or offer["expires_at"] <= time.time():
                raise HTTPException(409, "候选已变化或过期，请刷新")
            row = self._get(db, offer["job"])
            card = catalog.Card.model_validate_json(row["target"])
            if (self._save(db, row["id"]) or row["status"] in ("cancelled", "ready", "submitted")
                    or self._state(db, card) != "missing"
                    or not card.year or (card.kind == "tv" and card.episode is None)):
                raise HTTPException(409, "请先核实片库、年份和指定集数")
            candidate = self._evidence(offer)
            if candidate.verdict == "invalid":
                raise HTTPException(409, "候选已失效")
            if card.quality and not any(quality.accepts(card.quality, q) for q in candidate.qualities):
                raise HTTPException(409, "画质不符或无法确认，请先让家人核对画质")
            self._submit(db, row, candidate_id)

    @staticmethod
    def _save(db, job):
        return db.execute("SELECT * FROM fn_saves WHERE job=?", (job,)).fetchone()

    @staticmethod
    def _watch(db, job):
        return db.execute("SELECT * FROM fn_watches WHERE job=?", (job,)).fetchone()

    def watch(self, candidate_id):
        """Record a manual save. Only the selected library can confirm its arrival."""
        if not acquire.live(self.store):
            raise HTTPException(409, "请先接入实际飞牛片库")
        with self.transaction() as db:
            previous = db.execute("SELECT job FROM fn_watches WHERE offer=?", (candidate_id,)).fetchone()
            if previous:
                self._get(db, previous["job"])
                return
            offer, _ = self._offer(db, candidate_id)
            candidate = self._evidence(offer)
            if candidate.verdict == "invalid" or candidate.key.partition(":")[0] not in acquire.mounted(self.store):
                raise HTTPException(409, "请核对分享及当前飞牛片库已挂载的网盘")
            job = offer["job"]
            db.execute("INSERT INTO fn_watches(job,offer) VALUES(?,?)", (job, candidate_id))
            # Removing the offers invalidates all outstanding file/bundle tickets.
            db.execute("DELETE FROM fn_candidates WHERE job=?", (job,))
            self.recheck(db, self._get(db, job))

    def unwatch(self, job):
        if not acquire.live(self.store):
            raise HTTPException(409, "请先接入实际飞牛片库")
        with self.transaction() as db:
            row = self._get(db, job)
            if row["status"] in ("cancelled", "ready"):
                raise HTTPException(409, "订阅已结束")
            if db.execute("DELETE FROM fn_watches WHERE job=?", (job,)).rowcount:
                self.recheck(db, row)

    def _offer(self, db, candidate_id):
        if self.wall_only:
            raise HTTPException(409, "选片模式请在飞牛中保存资源")
        offer = db.execute("SELECT * FROM fn_candidates WHERE id=?", (candidate_id,)).fetchone()
        if not offer or offer["expires_at"] <= time.time():
            raise HTTPException(409, "分享已变化或过期，请重新核对")
        row = self._get(db, offer["job"])
        card = catalog.Card.model_validate_json(row["target"])
        if (row["status"] in ("ready", "cancelled") or not card.year
                or (card.kind == "tv" and card.episode is None) or self._save(db, row["id"])
                or self._watch(db, row["id"])
                or db.execute("SELECT 1 FROM fn_operations WHERE job=?", (row["id"],)).fetchone()):
            raise HTTPException(409, "请核对订阅状态、年份和指定季集")
        return offer, card

    async def inspect(self, candidate_id, revision, session, *, bundle=False):
        with connect(self.store.database) as db:
            offer, card = self._offer(db, candidate_id)
            candidate = self._evidence(offer)
        if await self.library_status(card) != "missing":
            raise HTTPException(409, "影片已收录或片库待核实，请先复查")
        if revision != self.store.revision or not self.store.valid(session):
            raise HTTPException(409, "设置或会话已变化，请重新读取")
        with connect(self.store.database) as db:
            self._offer(db, candidate_id)
        try:
            if bundle:
                plans = await fnos_bundles.inspect(self.store, card, candidate, offer["expires_at"])
            else:
                destination, plans = await acquire.inspect(self.store, card, candidate, offer["expires_at"])
        except (acquire.ExpiredShare, acquire.NoMatchingFile) as exc:
            # A provider-confirmed revocation overrides even a perfect filename in a stale index.
            with self.transaction() as db:
                if (revision == self.store.revision and self.store.valid(session)
                        and (isinstance(exc, acquire.ExpiredShare) or offer["origin"] != "manual")):
                    self._offer(db, candidate_id)
                    expired = isinstance(exc, acquire.ExpiredShare)
                    if expired:
                        db.execute("DELETE FROM fn_candidates WHERE id=?", (candidate_id,))
                    # A direct-save mismatch may still allow bundle extraction.
                    existing = db.execute("SELECT evidence FROM fn_search_exclusions WHERE job=? AND expired=?",
                                          (offer["job"], expired))
                    if not any(self.store.box.decrypt(r[0]).decode() == candidate.key for r in existing):
                        db.execute("INSERT INTO fn_search_exclusions VALUES(?,?,?,?)", (offer["job"],
                                   self.store.box.encrypt(candidate.key.encode()), int(time.time()) + 86400, expired))
                        self.recheck(db, self._get(db, offer["job"]))
            raise
        if revision != self.store.revision:
            raise HTTPException(409, "设置已变化，请重新读取")
        with connect(self.store.database) as db:
            self._offer(db, candidate_id)
        plans = [p for p in plans if quality.accepts(card.quality, quality.resolution(
            (p.target.path.rsplit("/", 1)[-1] if bundle else p.file.name).replace(card.title, "")))]
        if not plans:
            raise HTTPException(409, "没有符合画质要求的文件，请继续等待或由家人选择较低画质")
        if bundle:
            first = plans[0]
            return {"demo": first.demo, "provider": candidate.provider, "destination": first.destination,
                    "bundle": {"staging": first.staging, "count": first.count, "bytes": first.size},
                    "files": [{"name": p.name, "size": p.target.size, "path": p.target.path,
                               "ticket": self.tickets.issue((session, revision, candidate_id, "bundle"), p)}
                              for p in plans]}
        return {"demo": plans[0].demo, "provider": candidate.provider, "destination": destination,
                "files": [{"name": plan.file.name, "size": plan.file.size, "path": plan.file.path,
                           "ticket": self.tickets.issue((session, revision, candidate_id), plan)} for plan in plans]}

    def enqueue(self, candidate_id, edit, session):
        with self.transaction() as db:
            previous = db.execute("SELECT job FROM fn_saves WHERE ticket=? AND offer=?",
                                  (edit.ticket, candidate_id)).fetchone()
            if previous:
                self._get(db, previous["job"])
                return
            offer, card = self._offer(db, candidate_id)
            binding = (session, edit.revision, candidate_id)
            plan = self.tickets.take(edit.ticket, binding + ("bundle",) if edit.bundle else binding)
            name = plan.target.path.rsplit("/", 1)[-1] if edit.bundle else plan.file.name
            if not quality.accepts(card.quality, quality.resolution(name.replace(card.title, ""))):
                raise HTTPException(409, "文件画质与订阅要求不一致")
            row = self._get(db, offer["job"])
            if plan.demo and self._state(db, card) != "missing":
                raise HTTPException(409, "模拟片库已变化，请复查")
            if edit.bundle:
                self.bundles.enqueue(db, row["id"], candidate_id, edit.ticket, plan)
            else:
                db.execute("INSERT INTO fn_saves(job,offer,ticket,phase,plan) VALUES(?,?,?,'queued',?)",
                           (row["id"], candidate_id, edit.ticket, plan.encrypt(self.store)))
            db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))
            _update(db, row, "transferring", "等待从合集中提取目标影片" if edit.bundle else "已选定一个文件，等待转存前复查",
                    int(time.time()))

    def bundle_arrived(self, db, job, demo):
        pending = self._save(db, job["id"])
        if not pending or pending["phase"] != "bundle":
            raise fnos_bundles.Stale
        db.execute("UPDATE fn_saves SET phase='saved', checks=0 WHERE job=?", (job["id"],))
        if demo:
            self._submit(db, job, pending["offer"])
        elif job["status"] != "ready":
            _update(db, job, "submitted", "目标文件已提取，等待飞牛收录", int(time.time()) + 15)

    def _writing(self, row, plan):
        # Commit the write barrier immediately before the non-idempotent provider
        # call. After any crash only destination reads and library checks are safe.
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if (not self._owns(db, row) or plan.revision != self.store.revision
                    or plan.expires <= time.time()):
                return False
            return bool(db.execute("UPDATE fn_saves SET phase='writing', plan=? WHERE job=? AND phase='queued'",
                                   (plan.receipt(self.store), row["id"])).rowcount)

    async def _advance(self, row, pending):
        job = row["id"]
        plan = acquire.Plan.read(self.store, pending)
        account = plan.account(self.store)
        phase = pending["phase"]
        demo = "模拟" if plan.demo else ""
        failure = None
        arrived = False
        if phase == "queued":
            if (plan.revision != self.store.revision or plan.expires <= time.time()
                    or not plan.demo and not account):
                failure = "分享或授权有变化，请重新选择文件"
            elif plan.demo:
                if not self._writing(row, plan):
                    return
            else:
                result = await fnos_drive.save(plan.provider, plan.share, account, plan.file,
                                               before_write=lambda: self._writing(row, plan))
                if result.status == "failed":
                    failure = acquire.message(result.reason)
            message = f"正在核对{demo}网盘是否收到文件，不会重复转存"
        elif phase == "writing":
            message = f"尚未在{demo}网盘确认目标文件，将继续核对，不会重复转存"
            if plan.demo:
                arrived = True
            elif account:
                try:
                    arrived = await fnos_drive.arrived(plan.provider, account, plan.file)
                except fnos_drive.DriveError as error:
                    message = acquire.message(error.reason) + "，不会重复转存"
            else:
                message = "网盘授权有变化，请管理员核对原目录，后台只复查飞牛片库"

        with self.transaction() as db:
            if not self._owns(db, row):
                return
            now = int(time.time())
            if failure:
                # Only preflight failures may return to discovery. A write with
                # an ambiguous result keeps its barrier, even on a manual retry.
                db.execute("DELETE FROM fn_saves WHERE job=? AND phase='queued'", (job,))
                _update(db, row, "waiting", failure + "，稍后继续查找", _later(1, True))
                return
            if arrived:
                db.execute("UPDATE fn_saves SET phase='saved',checks=0 WHERE job=?", (job,))
                if plan.demo:
                    self._submit(db, row, pending["offer"])
                    return
            checks = 0 if arrived else pending["checks"]
            db.execute("UPDATE fn_saves SET checks=checks+1 WHERE job=?", (job,))
            if phase == "saved" or arrived:
                _update(db, row, "submitted", "已核对网盘文件，等待飞牛扫描收录" if checks < 5
                        else "网盘已保存，请检查飞牛挂载和自动扫描，后台会继续查库",
                        now + min(1800, 15 * 2 ** min(checks, 7)))
            else:
                _update(db, row, "verifying", message, now + (2 if plan.demo else min(900, 5 * 2 ** min(checks, 8))))

    def claim(self):
        now = int(time.time())
        if self.batch.series and time.monotonic() >= self.batch.until:
            self.batch = sources.SeriesBatch()
        if not self.wall_only and not selection(self.store):
            return None
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM fn_candidates WHERE expires_at<=?", (now,))
            db.execute("DELETE FROM fn_search_exclusions WHERE until<=?", (now,))
            paused = discovery.paused(self.store)
            row = db.execute("""SELECT * FROM fn_jobs WHERE library=? AND next_run<=? AND lease_until<=?
                                AND NOT EXISTS (SELECT 1 FROM fn_follow_parked p WHERE p.job=fn_jobs.id)
                                AND (?=0 OR NOT (""" + _PENDING_SEARCH + """))
                                ORDER BY (attempts=0 AND status='queued' AND NOT EXISTS (
                                  SELECT 1 FROM fn_managed WHERE job=fn_jobs.id)) DESC, next_run, rowid LIMIT 1""",
                             (self.scope, now, now, paused, self.scope)).fetchone()
            if not row:
                return None
            status, message = ("checking", "正在核对飞牛片库") if self._watch(db, row["id"]) else (
                "searching", "正在寻找资源" if self.wall_only else "正在核对片库和来源")
            db.execute("""UPDATE fn_jobs SET generation=generation+1,lease_until=?,
                          status=?,message=? WHERE id=?""", (now + LEASE, status, message, row["id"]))
            return self._get(db, row["id"])

    def _check(self, db, row, card, live_state=None):
        if self.wall_only and steward.upgrading(db, row["id"]):
            return False
        state = live_state or self._state(db, card)
        now = int(time.time())
        if state == "present":
            self.mark_ready(db, row)
        elif watch := self._watch(db, row["id"]):
            # Keep the receipt even after arrival. A settings change can requeue
            # ready jobs and must not silently restart external discovery.
            checks = watch["checks"]
            db.execute("UPDATE fn_watches SET checks=checks+1 WHERE job=?", (row["id"],))
            if state == "missing":
                message = ("等待飞牛自动收录，后台只复查片库" if checks < 5 else
                           "尚未收录，请核对网盘保存目录和飞牛自动扫描，后台会继续查库")
                _update(db, row, "submitted", message, now + min(1800, 15 * 2 ** min(checks, 7)))
            else:
                _update(db, row, "checking", "片库待核实，后台只复查飞牛", now + min(1800, 60 * 2 ** min(checks, 5)))
        elif state == "unverified":
            _update(db, row, "checking", "片库待核实，暂不提交", now + 60)
        elif db.execute("SELECT 1 FROM fn_operations WHERE job=?", (row["id"],)).fetchone():
            _update(db, row, "submitted", "正在核对已有模拟回执，不会重复提交", now + INDEX_DELAY)
        else:
            return False
        return True

    async def process(self, row):
        card = catalog.Card.model_validate_json(row["target"])
        mode = self.mode
        revision = self.store.revision
        live_state = await self.library_status(card) if not self.wall_only and acquire.live(self.store) else None
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._owns(db, row) or self._check(db, row, card, live_state):
                return
            pending = self._save(db, row["id"])
            if pending and pending["phase"] == "bundle":
                bundle = db.execute("SELECT next_run FROM fn_bundles WHERE job=? AND phase!='stopped'",
                                    (row["id"],)).fetchone()
                message = ("正在从合集中提取目标影片" if bundle and bundle["next_run"] is not None
                           else "合集提取已暂停，请管理员核对")
                _update(db, row, "verifying", message, int(time.time()) + 30)
                return
            bundled = (mode == "pansou" and not row["attempts"] and card.episode
                       and db.execute("SELECT 1 FROM fn_managed WHERE job=?", (row["id"],)).fetchone())
            options = {}
            if self.wall_only:
                names = [a["name"] for a in steward.aliases(db, self.store, card)]
                if names:
                    options["aliases"] = steward.search_order(names, row["attempts"], steward.mode(self.store))
                if absolute := fnos_series.absolute(db, self.scope, card):
                    options["absolute"] = absolute
            expired, unmatched = set(), set()
            for entry in db.execute("SELECT * FROM fn_search_exclusions WHERE job=? AND until>?",
                                    (row["id"], time.time())):
                group = expired if entry["expired"] else unmatched
                group.add(self.store.box.decrypt(entry["evidence"]).decode())
        if pending:
            await self._advance(row, pending)
            return
        result = discovery.Result()
        if mode in ("pansou", "sites"):
            def active():
                # A watch or cancellation may have taken over during the last request.
                with connect(self.store.database) as db:
                    return self._owns(db, row)

            # Discovery can reuse a title already verified by the wall, but
            # never starts another metadata request. Only approved aliases become queries.
            until, original = self.original_titles.get((card.id, card.title, card.year), (0, ""))
            if time.monotonic() >= until or not card.year or card.id.startswith("sample-") or original == card.title:
                original = ""
            with settings.using(self.store.values):
                result = await discovery.find(self.store, card, self.batch if bundled else None,
                                              expired, unmatched, active=active, original=original, **options)
        elif mode == "demo" and row["attempts"] > 0:
            result.candidates = [sources.simulated(card)]
        candidates, failure = result.candidates, result.failure and not result.candidates
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if self.store.revision != revision or not self._owns(db, row) or self._check(db, row, card, live_state):
                return
            attempts = row["attempts"] + 1
            db.execute("UPDATE fn_jobs SET attempts=? WHERE id=?", (attempts, row["id"]))
            if result.refreshed:
                # A withdrawn or expired share must not stay confirmable after a successful refresh.
                manual = {self._evidence(r).key for r in db.execute(
                    "SELECT evidence FROM fn_candidates WHERE job=? AND origin='manual'", (row["id"],))}
                candidates = [c for c in candidates if c.key not in manual]
                limit = MAX_CANDIDATES - len(manual)
                preferred = discovery.preferred_drives(self.store)
                if preferred and len(candidates) > limit > 1:
                    # Reserve space for fallback when many below-minimum results fill the queue.
                    other = [c for c in candidates if c.key.partition(":")[0] not in preferred]
                    if other and len(candidates) - len(other) >= limit:
                        candidates = candidates[:limit - min(3, limit // 2, len(other))] + other
                candidates = candidates[:limit]
                keys = {c.key for c in candidates}
                for old in db.execute("SELECT * FROM fn_candidates WHERE job=? AND origin='pansou'",
                                      (row["id"],)).fetchall():
                    if self._evidence(old).key not in keys:
                        db.execute("DELETE FROM fn_candidates WHERE id=?", (old["id"],))
            if result.trace:
                record = {"trace": result.trace, "order": [c.key for c in candidates]}
                trace = self.store.box.encrypt(json.dumps(record).encode())
                db.execute("INSERT OR REPLACE INTO fn_search_log VALUES(?,?)", (row["id"], trace))
            for candidate in candidates:
                if mode == "demo":
                    if (candidate.verdict == "exact" and card.year and (card.kind == "movie" or card.episode)
                            and not card.quality):
                        self._submit(db, row)
                        return
                else:
                    self._add(db, row["id"], candidate, "pansou")
            due = _later(attempts, failure, wall_search=self.wall_only and mode in ("sites", "pansou"))
            state = "waiting"
            if failure:
                message = "搜索暂时失败，稍后自动重试"
            elif mode == "manual":
                message = ("等待管理员配置自动找片或提供分享" if self.wall_only else "等待管理员提供分享，后台会继续查库")
            elif card.kind == "tv" and card.episode is None:
                message = "已登记整剧，等待核对具体季集"
            elif mode == "demo":
                due = int(time.time()) + DEMO_RETRY
                message = "首次模拟搜索暂无结果，稍后自动重试"
            else:
                message = "暂无合适资源，将继续寻找"
            if db.execute("SELECT 1 FROM fn_candidates WHERE job=? AND expires_at>?",
                          (row["id"], time.time())).fetchone():
                state, message = "review", "有候选待管理员核对，后台会继续寻找"
                if result.refreshed and db.execute(
                        "UPDATE fn_receive SET due=0 WHERE job=? AND receipt IS NULL", (row["id"],)).rowcount:
                    message = "已找到候选，正在核对可自动转存的文件"
            if self.wall_only:
                if state == "review" and (steward.mode(self.store) == "cautious"
                                          or steward.upgrading(db, row["id"])):
                    message = "已找到候选，请由管理员核对后转存"
                if mode in ("pansou", "sites"):
                    steward.log(db, self.store, row["id"], "search",
                                "搜索暂时失败" if failure else f"本轮找到 {len(candidates)} 条候选",
                                providers=list(dict.fromkeys(c.key.partition(":")[0] for c in candidates)))
            _update(db, row, state, message, due)

    def _owns(self, db, row):
        return bool((self.wall_only or selection(self.store)) and row["library"] == self.scope and db.execute(
            "SELECT 1 FROM fn_jobs WHERE id=? AND generation=? AND lease_until>?",
            (row["id"], row["generation"], time.time())).fetchone())

    async def run(self):
        while True:
            self.wake.clear()
            row = None
            try:
                if (self.wall_only or selection(self.store)) and not discovery.paused(self.store):
                    await self.follows.tick()
                if not self.wall_only and selection(self.store):
                    await self.bundles.tick()
                row = self.claim()
                if row:
                    await self.process(row)
                    await asyncio.sleep(0.05)
                    continue
            except asyncio.CancelledError:
                if row:
                    with connect(self.store.database) as db:
                        db.execute("UPDATE fn_jobs SET lease_until=0 WHERE id=? AND generation=?",
                                   (row["id"], row["generation"]))
                raise
            except Exception as error:
                # Keep unrelated jobs alive if a provider fails unexpectedly. Never log raw
                # exception text: it may contain credentials or private share addresses.
                LOG.warning("飞牛任务等待租约到期后重试 (%s)", type(error).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=2)
            except TimeoutError:
                pass
