"""Persistent, single-household subscriptions. All receipts and imports here are synthetic."""
import asyncio
import logging
import random
import time
from collections import OrderedDict
from contextlib import contextmanager
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from . import fnos_catalog as catalog, fnos_sources as sources
from .database import connect
from .setup_store import SetupStore

LEASE = 30
DEMO_RETRY = 6
INDEX_DELAY = 7
MAX_ACTIVE = 250
MAX_CANDIDATES = 12
LOG = logging.getLogger(__name__)

# One subscription represents exactly one target in this phase. Its job survives
# cancellation and reactivation, as does any previously issued simulated receipt.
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
CREATE TABLE IF NOT EXISTS fn_operations (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), receipt TEXT UNIQUE NOT NULL,
    submitted_at INTEGER NOT NULL, visible_at INTEGER NOT NULL, confirmed_offer TEXT UNIQUE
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


def _later(attempts: int, failure: bool = False) -> int:
    # Back off on errors and empty searches. Spread requests after a NAS restart.
    delay = min(21600, (90 if failure else 900) * 2 ** min(8, max(0, attempts - 1)))
    return int(time.time()) + random.randint(delay, delay + delay // 5)


class Jobs:
    def __init__(self, store: SetupStore):
        self.store = store
        self.wake = asyncio.Event()
        self.seen = OrderedDict()
        with connect(store.database) as db:
            db.executescript(SCHEMA)

    @contextmanager
    def transaction(self):
        # Atomic claim and generation checks, never hold the database during HTTP.
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            yield db
        self.wake.set()

    @property
    def scope(self):
        current = selection(self.store)
        if not current:
            raise HTTPException(409, "请先由管理员选择共享片库")
        return current.library_id

    @property
    def mode(self):
        return self.store.values.get("FNOS_SEARCH_MODE", "demo")

    def remember(self, feed):
        # A family request may not turn a fabricated title into a PanSou query.
        for film in feed.items:
            self.seen[film.id] = film.title, film.year
            self.seen.move_to_end(film.id)
            if len(self.seen) > 2048:
                self.seen.popitem(last=False)
        return feed

    def availability(self, db, batch):
        current = selection(self.store)
        if not current:
            return catalog.availability(None, batch)
        ids = {card.id for card in batch.targets}
        marks = ",".join("?" for _ in ids)
        imported = db.execute(f"""SELECT j.target FROM fn_jobs j JOIN fn_operations op ON op.job=j.id
                                 WHERE j.library=? AND op.visible_at<=? AND j.film IN ({marks})""",
                              (current.library_id, int(time.time()), *ids))
        return catalog.availability(current, batch, tuple(catalog.Card.model_validate_json(r[0]) for r in imported))

    def _state(self, db, card):
        return self.availability(db, catalog.Batch(targets=[card]))["results"][0]["status"]

    def _get(self, db, job):
        row = db.execute("SELECT * FROM fn_jobs WHERE id=? AND library=?", (job, self.scope)).fetchone()
        if not row:
            raise HTTPException(404, "当前片库没有此订阅")
        return row

    def get(self, job):
        with connect(self.store.database) as db:
            return public(self._get(db, job))

    def subscribe(self, card):
        now = int(time.time())
        key = (self.scope, card.id, card.season if card.season is not None else -1, card.episode or 0)
        with self.transaction() as db:
            row = db.execute("""SELECT * FROM fn_jobs WHERE library=? AND film=? AND season=? AND episode=?""",
                             key).fetchone()
            expected = catalog.SAMPLE_TITLES.get(card.id) or self.seen.get(card.id)
            if row:
                known = catalog.Card.model_validate_json(row["target"])
                if (known.title, known.year) != (card.title, card.year):
                    raise HTTPException(409, "影片资料有变化，请刷新后核对")
                if row["status"] != "cancelled":
                    return public(row), False
            elif expected != (card.title, card.year):
                raise HTTPException(422, "请先在影视墙搜索并核对这部影片")
            count = db.execute("SELECT COUNT(*) FROM fn_jobs WHERE library=? AND status!='cancelled'", (self.scope,))
            if count.fetchone()[0] >= MAX_ACTIVE:
                raise HTTPException(429, "家庭订阅已满，请先整理想看列表")
            job = row["id"] if row else uuid4().hex
            if row:
                db.execute("UPDATE fn_jobs SET attempts=0 WHERE id=?", (job,))
            else:
                db.execute("""INSERT INTO fn_jobs(id,library,film,season,episode,target,status,message,updated_at)
                              VALUES(?,?,?,?,?,?,'queued','',?)""", (job, *key, card.model_dump_json(), now))
            row = self._get(db, job)
            if self._state(db, card) == "present":
                _update(db, row, "ready", "已核对模拟片库，影片已入库", None)
            else:
                _update(db, row, "queued", "已保存想看，等待后台查库", now)
            return public(self._get(db, job)), True

    def cancel(self, job):
        with self.transaction() as db:
            row = self._get(db, job)
            _update(db, row, "cancelled", "已停止寻找，保留已收录影片", None)
            db.execute("DELETE FROM fn_candidates WHERE job=?", (job,))
            return public(self._get(db, job))

    def retry(self, job):
        with self.transaction() as db:
            row = self._get(db, job)
            if row["status"] in ("cancelled", "ready"):
                raise HTTPException(409, "订阅已结束")
            _update(db, row, "queued", "即将重新核对片库", int(time.time()))

    def changed(self, *, source=False):
        """Invalidate in-flight results and pause old scopes without losing subscriptions."""
        with self.transaction() as db:
            if source:
                db.execute("DELETE FROM fn_candidates WHERE origin='pansou'")
                db.execute("""UPDATE fn_jobs SET attempts=0 WHERE status NOT IN ('ready','cancelled')
                              AND NOT EXISTS (SELECT 1 FROM fn_operations WHERE job=fn_jobs.id)""")
            db.execute("""UPDATE fn_jobs SET generation=generation+1, lease_until=0, next_run=?,
                          status='queued', message='设置有变化，正在重新核对'
                          WHERE status!='cancelled'""", (int(time.time()),))
        if not source:
            self.seen.clear()

    def _evidence(self, row):
        return sources.Candidate.model_validate_json(self.store.box.decrypt(row["evidence"]))

    def listing(self, *, admin=False):
        now = int(time.time())
        with connect(self.store.database) as db:
            rows = db.execute("""SELECT * FROM fn_jobs WHERE library=? AND status!='cancelled'
                                 ORDER BY updated_at DESC, rowid DESC""", (self.scope,))
            items = {r["id"]: public(r) for r in rows}
            if admin:
                for item in items.values():
                    item["candidates"] = []
                for offer in db.execute("""SELECT c.* FROM fn_candidates c JOIN fn_jobs j ON j.id=c.job
                                           WHERE j.library=? AND c.expires_at>? AND j.status!='cancelled'
                                           ORDER BY c.expires_at DESC""", (self.scope, now)):
                    candidate = self._evidence(offer)
                    items[offer["job"]]["candidates"].append({
                        "id": offer["id"], "expires_at": offer["expires_at"],
                        **candidate.model_dump(include={"label", "provider", "url", "files", "code", "reason"}),
                    })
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
        db.execute("INSERT INTO fn_candidates VALUES(?,?,?,?,?)", (uuid4().hex, job, origin, evidence, expires))

    def manual(self, job, body):
        with self.transaction() as db:
            row = self._get(db, job)
            card = catalog.Card.model_validate_json(row["target"])
            if row["status"] in ("cancelled", "ready", "submitted") or self._state(db, card) == "present":
                raise HTTPException(409, "订阅已结束或已提交")
            try:
                candidate = sources.manual(card, body.url, body.label, body.files, body.code)
            except ValueError:
                raise HTTPException(422, "请核对分享链接、提取码和文件清单") from None
            if candidate.verdict == "invalid":
                raise HTTPException(422, "该分享无效或与目标影片不符")
            db.execute("DELETE FROM fn_candidates WHERE expires_at<=?", (int(time.time()),))
            self._add(db, job, candidate, "manual")
            _update(db, row, "review", "有候选待管理员核对，后台会继续寻找", _later(1))

    def _submit(self, db, row, confirmed_offer=None):
        now = int(time.time())
        db.execute("INSERT OR IGNORE INTO fn_operations VALUES(?,?,?,?,?)",
                   (row["id"], uuid4().hex, now, now + INDEX_DELAY, confirmed_offer))
        _update(db, row, "submitted", "已收到模拟回执，等待片库收录", now + INDEX_DELAY)
        db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))

    def confirm(self, candidate_id):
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
            if (row["status"] in ("cancelled", "ready", "submitted") or self._state(db, card) != "missing"
                    or not card.year or (card.kind == "tv" and card.episode is None)):
                raise HTTPException(409, "请先核实片库、年份和指定集数")
            candidate = self._evidence(offer)
            if candidate.verdict == "invalid":
                raise HTTPException(409, "候选已失效")
            self._submit(db, row, candidate_id)

    def claim(self):
        now = int(time.time())
        if not selection(self.store):
            return None
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM fn_candidates WHERE expires_at<=?", (now,))
            row = db.execute("""SELECT * FROM fn_jobs WHERE library=? AND next_run<=? AND lease_until<=?
                                ORDER BY next_run, rowid LIMIT 1""", (self.scope, now, now)).fetchone()
            if not row:
                return None
            db.execute("""UPDATE fn_jobs SET generation=generation+1,lease_until=?,
                          status='searching',message='正在核对片库和来源' WHERE id=?""", (now + LEASE, row["id"]))
            return self._get(db, row["id"])

    def _check(self, db, row, card):
        state = self._state(db, card)
        now = int(time.time())
        if state == "present":
            _update(db, row, "ready", "已核对模拟片库，影片已入库", None)
            db.execute("DELETE FROM fn_candidates WHERE job=?", (row["id"],))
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
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._owns(db, row) or self._check(db, row, card):
                return
        candidates = []
        failure = False
        try:
            if mode == "pansou":
                async with asyncio.timeout(12):
                    candidates = await sources.search(card, self.store.values["FNOS_PANSOU_URL"],
                                                      self.store.values.get("FNOS_PANSOU_TOKEN", ""))
            elif mode == "demo" and row["attempts"] > 0:
                candidates = [sources.simulated(card)]
        except (ValueError, TimeoutError, OSError):
            failure = True
        with connect(self.store.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if self.store.revision != revision or not self._owns(db, row) or self._check(db, row, card):
                return
            attempts = row["attempts"] + 1
            db.execute("UPDATE fn_jobs SET attempts=? WHERE id=?", (attempts, row["id"]))
            if mode == "pansou" and not failure:
                # A withdrawn or expired share must not stay confirmable after a successful refresh.
                keys = {c.key for c in candidates if c.verdict != "invalid"}
                for old in db.execute("SELECT * FROM fn_candidates WHERE job=? AND origin='pansou'",
                                      (row["id"],)).fetchall():
                    if self._evidence(old).key not in keys:
                        db.execute("DELETE FROM fn_candidates WHERE id=?", (old["id"],))
            for candidate in candidates:
                if mode == "demo":
                    if candidate.verdict == "exact" and card.year and (card.kind == "movie" or card.episode):
                        self._submit(db, row)
                        return
                else:
                    self._add(db, row["id"], candidate, "pansou")
            due = _later(attempts, failure)
            state = "waiting"
            if failure:
                message = "搜索暂时失败，稍后自动重试"
            elif mode == "manual":
                message = "等待管理员提供分享，后台会继续查库"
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
            _update(db, row, state, message, due)

    def _owns(self, db, row):
        return bool(selection(self.store) and row["library"] == self.scope and db.execute(
            "SELECT 1 FROM fn_jobs WHERE id=? AND generation=? AND lease_until>?",
            (row["id"], row["generation"], time.time())).fetchone())

    async def run(self):
        while True:
            self.wake.clear()
            row = None
            try:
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
