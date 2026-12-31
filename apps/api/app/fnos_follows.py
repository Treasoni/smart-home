"""Household series rules. An airing is a scheduling hint, never a library receipt."""
import json
import logging
import time
from typing import Annotated, Literal, Self
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from . import fnos, fnos_acquire, fnos_catalog as catalog, fnos_schedule, fnos_quality, fnos_series, settings
from .database import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_follows (
    id TEXT PRIMARY KEY, library TEXT NOT NULL, film TEXT NOT NULL, target TEXT NOT NULL,
    mode TEXT NOT NULL, season INTEGER NOT NULL, picks TEXT NOT NULL,
    episodes TEXT NOT NULL, next_run INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '', UNIQUE(library,film,mode,season,picks)
);
CREATE INDEX IF NOT EXISTS fn_follow_due ON fn_follows(library,next_run);
CREATE TABLE IF NOT EXISTS fn_managed (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id)
);
CREATE TABLE IF NOT EXISTS fn_follow_parked (
    job TEXT PRIMARY KEY REFERENCES fn_managed(job) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS fn_follow_resume AFTER UPDATE OF status ON fn_jobs
WHEN NEW.library='wall' AND NEW.status NOT IN ('waiting','queued')
BEGIN
    DELETE FROM fn_follow_parked WHERE job=NEW.id;
END;
CREATE TABLE IF NOT EXISTS fn_releases (
    library TEXT NOT NULL, film TEXT NOT NULL, step INTEGER NOT NULL, PRIMARY KEY(library,film)
);
""" + fnos_series.SCHEMA
MAX_RULES = 50
NEW_PER_SWEEP = 24
RECHECK = 6 * 3600
RETRY = 120

RegularSeason = Annotated[int, Field(gt=0, le=9999)]


class Preview(fnos.Record):
    target: catalog.Card

    @model_validator(mode="after")
    def series(self) -> Self:
        if self.target.kind != "tv" or self.target.season is not None or not self.target.year:
            raise ValueError("选择有年份的剧集")
        return self


class Pick(fnos.Record):
    season: RegularSeason
    episode: fnos.EpisodeNumber


class Rule(Preview):
    mode: Literal["season", "all", "episodes"]
    season: RegularSeason | None = None
    episodes: list[Pick] = Field(default_factory=list, max_length=250)

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if ((self.mode == "season") != ("season" in self.model_fields_set)
                or self.mode == "season" and self.season is None
                or (self.mode == "episodes") != ("episodes" in self.model_fields_set)
                or self.mode == "episodes" and not self.episodes):
            raise ValueError("请核对追剧范围")
        return self

    @property
    def picks(self):
        return json.dumps(sorted({(r.season, r.episode) for r in self.episodes}))


class Numbering(fnos.Record):
    action: Literal["preview", "apply", "clear"]
    season: RegularSeason
    first: fnos.EpisodeNumber | None = None
    ticket: str = Field(default="", pattern=r"^[a-f0-9]{32}$")
    confirmed: bool = False

    @model_validator(mode="after")
    def valid_action(self) -> Self:
        if self.action == "preview":
            if self.ticket or self.confirmed:
                raise ValueError("请先预览编号")
        elif not self.ticket or not self.confirmed or self.first is not None:
            raise ValueError("请先确认编号")
        return self


class _Directory(catalog.Batch):
    # Server-built only. A single scoped snapshot covers every published episode.
    targets: list[catalog.Card] = Field(min_length=1, max_length=fnos_schedule.MAX_EPISODES)


def number(row):
    return row["season"], row["episode"]


def _subset(rows, season, picks):
    selected = {tuple(pair) for pair in json.loads(picks)}
    return [r for r in rows if (not season or r["season"] == season) and (not selected or number(r) in selected)]


def _describe(row, jobs):
    episodes = json.loads(row["episodes"])
    for ep in episodes:
        job = jobs.get(number(ep))
        if job and ep["aired"]:
            ep["job"] = job["id"]
            if job["parked"] is not None:
                ep["deferred"] = True
            if job["status"] in ("ready", "cloud_saved") and ep["status"] == "missing":
                ep["status"] = "present"
                if job["status"] == "cloud_saved":
                    ep["cloud_saved"] = True
    counts = [ep["status"] for ep in episodes]
    if row["error"] or "unverified" in counts:
        status, message = "checking", row["error"] or "部分集数待核实，稍后自动复查"
    elif "missing" in counts:
        status, message = "tracking", f"正在补齐 {counts.count('missing')} 集，入库后会提醒你"
    elif row["mode"] == "episodes" and "upcoming" not in counts:
        status, message = "complete", ("选中的剧集已全部保存到网盘" if any(ep.get("cloud_saved") for ep in episodes)
                                        else "选中的剧集已全部入库")
    elif "upcoming" in counts:
        status, message = "caught_up", "等待播出，更新后会自动查库"
    else:
        status, message = "caught_up", "已追平，继续关注新季" if row["mode"] == "all" else "已追平，继续关注本季更新"
    return {"id": row["id"], "target": json.loads(row["target"]), "mode": row["mode"],
            **({"season": row["season"]} if row["season"] else {}),
            "episodes": episodes, "status": status, "message": message, "next_run": row["next_run"]}


class Follows:
    def __init__(self, jobs):
        self.jobs = jobs
        self.store = jobs.store

    def _rules(self, db, film):
        return db.execute("SELECT * FROM fn_follows WHERE library=? AND film=? ORDER BY rowid",
                          (self.jobs.scope, film)).fetchall()

    def _row(self, db, follow):
        row = db.execute("SELECT * FROM fn_follows WHERE id=? AND library=?", (follow, self.jobs.scope)).fetchone()
        if not row:
            raise HTTPException(404, "当前片库没有此追剧订阅")
        return row

    def _children(self, db, film):
        rows = db.execute("""SELECT id,season,episode,status,target,next_run,
                                    m.job IS NOT NULL AS managed,p.rowid AS parked FROM fn_jobs
                             LEFT JOIN fn_managed m ON m.job=id LEFT JOIN fn_follow_parked p ON p.job=id
                             WHERE library=? AND film=? AND season>0 AND status!='cancelled'""",
                          (self.jobs.scope, film))
        return {number(r): r for r in rows}

    def _step(self, db, film):
        row = db.execute("SELECT step FROM fn_releases WHERE library=? AND film=?",
                         (self.jobs.scope, film)).fetchone()
        return row[0] if row else 0

    def listing(self, *, admin=False):
        with connect(self.store.database) as db:
            db.execute("BEGIN")
            groups = {}
            pools = {}
            result = []
            for row in db.execute("SELECT * FROM fn_follows WHERE library=? ORDER BY rowid DESC", (self.jobs.scope,)):
                film = row["film"]
                if film not in groups:
                    groups[film] = self._children(db, film)
                item = _describe(row, groups[film])
                if self.jobs.wall_only:
                    card = catalog.Card.model_validate_json(row["target"])
                    if film not in pools:
                        pools[film] = fnos_series.shares(db, self.jobs, card)
                    item["coverage"] = fnos_series.plan(item["episodes"], pools[film])
                    item["numbering"] = [{"season": n, "offset": offset} for n, offset in db.execute(
                        "SELECT season,offset FROM fn_absolute WHERE follow=? ORDER BY season", (row["id"],))]
                    if item["status"] == "tracking":
                        gaps = [r for r in item["episodes"] if r["status"] == "missing"]
                        deferred = sum(1 for r in gaps if not r.get("job") or r.get("deferred"))
                        item["message"] = f"还缺 {len(gaps)} 集，按集查找不同分享"
                        if deferred:
                            item["message"] += f"，其中 {deferred} 集等待分批查找"
                if admin and self.jobs.mode == "demo" and film in catalog.EXAMPLES and not fnos_acquire.live(self.store):
                    item["release"] = self._step(db, film)
                result.append(item)
            return result

    def _validate(self, db, card):
        expected = catalog.SAMPLE_TITLES.get(card.id) or self.jobs.seen.get(card.id)
        prior = self._rules(db, card.id)
        if prior:
            saved = json.loads(prior[0]["target"])
            expected = saved["title"], saved["year"]
        if (expected != (card.title, card.year)
                or card.id in catalog.EXAMPLES and (self.jobs.wall_only or fnos_acquire.live(self.store))):
            raise HTTPException(422, "请在当前影视墙打开这部剧后再试")

    async def _observe(self, card, step):
        revision = self.store.revision
        token = self.store.values.get("FNOS_TOKEN", "")
        try:
            with settings.using(self.store.values):
                entries = await fnos_schedule.schedule(card, token, step)
        except (ValueError, OSError):
            raise HTTPException(503, "暂时无法读取完整剧集目录，请稍后重试") from None
        if revision != self.store.revision:
            raise HTTPException(409, "片库有变化，请重新核对")
        if not entries:
            raise HTTPException(422, "这部剧还没有可追踪的正片")
        rows = [{"season": ep.season, "episode": ep.episode, "air_date": ep.air_date,
                 "aired": ep.aired, "status": "upcoming"} for ep in entries]
        aired = [r for r in rows if r["aired"]]
        if aired and self.jobs.wall_only:
            # One inventory pass for the entire show. Private folders must not
            # leak through family progress. The receiver has its own safety check.
            from . import fnos_inventory
            with connect(self.store.database) as db:
                inventory = fnos_inventory.series(db, self.store, card)
            for row in aired:
                found = inventory.get(number(row))
                row["status"] = "present" if found else "missing"
                if found:
                    row["indexed"] = True
                    grade = found.get("quality")
                    if grade in fnos_quality.LEVELS:
                        row["quality"] = grade
        elif aired:
            targets = [card.model_copy(update={"season": r["season"], "episode": r["episode"]}) for r in aired]
            states = await self.jobs.lookup(_Directory(targets=targets))
            for row, match in zip(aired, states["results"], strict=True):
                row["status"] = match["status"]
        return rows

    async def preview(self, card):
        revision = self.store.revision
        with connect(self.store.database) as db:
            self._validate(db, card)
            step = self._step(db, card.id)
        entries = await self._observe(card, step)
        with connect(self.store.database) as db:
            if revision != self.store.revision or step != self._step(db, card.id):
                raise HTTPException(409, "片库或剧集有变化，请重新核对")
        return {"target": card.model_dump(exclude_none=True), "episodes": entries}

    async def create(self, rule):
        card = rule.target
        key = self.jobs.scope, card.id, rule.mode, rule.season or 0, rule.picks

        def existing(db):
            row = db.execute("""SELECT * FROM fn_follows WHERE library=? AND film=? AND mode=?
                                AND season=? AND picks=?""", key).fetchone()
            if row and catalog.Card.model_validate_json(row["target"]).quality != card.quality:
                raise HTTPException(409, "家人已为这个追剧范围选过画质，请先查看现有订阅")
            return _describe(row, self._children(db, card.id)) if row else None

        with connect(self.store.database) as db:
            self._validate(db, card)
            if found := existing(db):
                return found, False
        entries = (await self.preview(card))["episodes"]
        selected = _subset(entries, rule.season, rule.picks)
        if not selected or rule.episodes and len(selected) != len(json.loads(rule.picks)):
            raise HTTPException(422, "季集不在当前目录中，请刷新后选择")
        with self.jobs.transaction() as db:
            if found := existing(db):
                return found, False
            children = self._children(db, card.id)
            for ep in selected:
                child = children.get(number(ep))
                if child and child["status"] not in ("ready", "cloud_saved") and not fnos_quality.accepts(
                        card.quality, catalog.Card.model_validate_json(child["target"]).quality):
                    raise HTTPException(409, "部分集数已订阅较低画质，请先核对已有订阅")
            total = db.execute("SELECT COUNT(*) FROM fn_follows WHERE library=?", (key[0],)).fetchone()[0]
            if total >= MAX_RULES:
                raise HTTPException(429, "追剧订阅已满，请先整理想看列表")
            db.execute("""INSERT INTO fn_follows(id,library,film,mode,season,picks,target,episodes,next_run)
                          VALUES(?,?,?,?,?,?,?,'[]',0)""",
                       (uuid4().hex, *key, card.model_dump_json(exclude_none=True)))
            self._apply(db, card, self._rules(db, card.id), entries)
            return existing(db), True

    def _apply(self, db, card, rules, entries):
        now = int(time.time())
        targets = {}
        grades = {}
        for rule in rules:
            selected = _subset(entries, rule["season"], rule["picks"])
            minimum = catalog.Card.model_validate_json(rule["target"]).quality
            for row in selected:
                targets[number(row)] = row["status"]
                grades[number(row)] = min(grades.get(number(row)), minimum, key=fnos_quality.rank)
            # An upstream revision may withdraw a season or an individual pick.
            # Keep the selection, never infer a missing file from an absent listing.
            error = ""
            if not selected or rule["mode"] == "episodes" and len(selected) != len(json.loads(rule["picks"])):
                known = {number(ep) for ep in selected}
                selected.extend({**ep, "status": "unverified", "aired": False, "air_date": None}
                                for ep in json.loads(rule["episodes"]) if number(ep) not in known)
                selected.sort(key=number)
                error = "部分季集已从目录移除，已保留选择并将自动复查"
            delay = RETRY if any(ep["status"] == "unverified" for ep in selected) else RECHECK
            if any(ep["status"] == "upcoming" and ep["air_date"] for ep in selected):
                delay = min(delay, 86400 - (now + 8 * 3600) % 86400)
            db.execute("""UPDATE fn_follows SET episodes=?, next_run=?, error=?, generation=generation+1
                          WHERE id=?""", (json.dumps(selected), now + delay, error, rule["id"]))

        children = self._children(db, card.id)
        for key, child in children.items():
            if child["managed"] and key not in targets:
                self.jobs.stop(db, child)
        fresh, parked = [], []
        for s, e in sorted(targets):
            state = targets[s, e]
            child = children.get((s, e))
            if state == "upcoming":
                # Broadcast dates may be moved after a job was originally created.
                if child and child["managed"] and child["status"] not in ("ready", "cloud_saved"):
                    self.jobs.stop(db, child)
                continue
            if state == "unverified":
                continue
            if child:
                # Never repurpose an independent subscription (including an
                # explicit quality upgrade) or supersede a pending receipt.
                if self.jobs.wall_only and (not child["managed"] or child["status"] in (
                        "cloud_saved", "cloud_check", "submitted", "verifying", "transferring")):
                    continue
                if state == "present" and child["status"] != "ready":
                    self.jobs.mark_ready(db, child)
                elif state == "missing" and child["status"] == "ready":
                    self.jobs.recheck(db, child)
                elif state == "missing" and child["parked"] is not None:
                    parked.append(child)
            elif state == "missing":
                fresh.append((s, e))

        # Leave room for the latest releases while backfilling a long show.
        if self.jobs.wall_only and len(targets) > NEW_PER_SWEEP:
            fresh = list(reversed(fresh[-2:])) + fresh[:-2]
        # New episodes get one attempt before retrying parked searches in FIFO
        # order. Wait for the search backoff and keep the original job/grants.
        rotating = self.jobs.wall_only and self.jobs.mode in ("sites", "pansou")
        due = [number(child) for child in sorted(parked, key=lambda r: r["parked"])
               if rotating and child["next_run"] is not None and child["next_run"] <= now]
        pending = (fresh + due)[:NEW_PER_SWEEP]
        # Take a snapshot before resuming any old jobs so a just-resumed job
        # cannot yield its own slot again in the same sweep.
        victims = self._rotatable(db, now) if pending and rotating else iter(())
        deferred = len(pending) < len(fresh) + len(parked)
        for s, e in pending:
            if not self.jobs.room(db):
                deferred = True
                victim = next(victims, None)
                if not victim:
                    break
                db.execute("INSERT INTO fn_follow_parked(job) VALUES(?)", (victim["id"],))
                if victim["film"] != card.id:
                    db.execute("""UPDATE fn_follows SET next_run=MIN(next_run,?)
                        WHERE library=? AND film=?""", (now + RETRY, self.jobs.scope, victim["film"]))
                if not self.jobs.room(db):
                    break
            if (s, e) in children:
                db.execute("DELETE FROM fn_follow_parked WHERE job=?", (children[s, e]["id"],))
            else:
                self.jobs.add_episode(db, card.model_copy(update={"season": s, "episode": e, "quality": grades[s, e]}))
        if deferred:
            db.execute("""UPDATE fn_follows SET next_run=MIN(next_run,?)
                          WHERE library=? AND film=?""", (now + RETRY, self.jobs.scope, card.id))

    def _rotatable(self, db, now):
        # Only already-tried, empty, unleased auto searches can yield a slot.
        # Single subscriptions, saved files, approvals and receipts must never
        # be paused to accommodate another series.
        return iter(db.execute("""SELECT j.id,j.film FROM fn_jobs j JOIN fn_managed m ON m.job=j.id
            WHERE j.library=? AND j.status='waiting' AND j.attempts>0 AND j.lease_until<=?
            AND j.next_run IS NOT NULL AND NOT EXISTS (SELECT 1 FROM fn_follow_parked WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_candidates WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_receive WHERE job=j.id AND receipt IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM fn_saves WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_operations WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_watches WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_review_holds WHERE job=j.id)
            AND NOT EXISTS (SELECT 1 FROM fn_upgrades WHERE job=j.id)
            ORDER BY j.updated_at, j.rowid LIMIT ?""", (self.jobs.scope, now, NEW_PER_SWEEP)).fetchall())

    def numbering(self, follow, edit, session):
        """Store a season offset only after a session-bound preview of the actual schedule."""
        if not self.jobs.wall_only or not session:
            raise HTTPException(403, "请在影视墙管理入口调整编号")
        with self.jobs.transaction() as db:
            row = self._row(db, follow)
            card = catalog.Card.model_validate_json(row["target"])
            numbers = sorted(ep["episode"] for ep in json.loads(row["episodes"])
                             if ep["season"] == edit.season)
            if not numbers or row["error"]:
                raise HTTPException(409, "请先复查本季目录，确认季集后再调整编号")
            generation = tuple((r["id"], r["generation"]) for r in self._rules(db, card.id))
            binding = (session, self.store.revision, "numbering", follow, generation, edit.season)
            existing = db.execute("SELECT offset FROM fn_absolute WHERE follow=? AND season=?",
                                  (follow, edit.season)).fetchone()
            if edit.action == "preview":
                if edit.first is None and not existing:
                    raise HTTPException(422, "请输入第一集在分享中的编号")
                offset = edit.first - numbers[0] if edit.first is not None else existing[0]
                if numbers[0] + offset < 1 or numbers[-1] + offset > 99999:
                    raise HTTPException(422, "连续集号已超出可用范围")
                table = fnos_series.mappings(db, row["library"], card,
                                             override=(follow, edit.season, offset), aired_only=False)
                unique = set().union(*table.values())
                conflict = any(len(values) != 1 for values in table.values()) or len(unique) != len(table)
                if conflict and edit.first is not None:
                    raise HTTPException(409, "与其他季或已订阅的编号重叠，请先核对已有规则")
                ticket = self.jobs.tickets.issue(binding, offset if edit.first is not None else None)
                return {"ticket": ticket, "offset": offset, "season": edit.season,
                        "episodes": numbers, "configured": bool(existing)}

            offset = self.jobs.tickets.take(edit.ticket, binding)
            if (edit.action == "clear") != (offset is None):
                raise HTTPException(409, "操作与预览不符，请重新核对")
            if db.execute("""SELECT 1 FROM fn_jobs WHERE library=? AND film=? AND season=?
                    AND status='review' AND lease_until>?""", (row["library"], card.id, edit.season, time.time())).fetchone():
                raise HTTPException(409, "本季有正在处理的文件，请稍后重新核对")
            if offset is None:
                db.execute("DELETE FROM fn_absolute WHERE follow=? AND season=?", (follow, edit.season))
            else:
                db.execute("""INSERT INTO fn_absolute VALUES(?,?,?) ON CONFLICT(follow,season)
                              DO UPDATE SET offset=excluded.offset""", (follow, edit.season, offset))
            # Changing the offset invalidates old search leases and file tickets.
            # Never grant permission, repeat a transfer or alter other seasons.
            now = int(time.time())
            db.execute("""UPDATE fn_follows SET generation=generation+1, next_run=?
                          WHERE id=?""", (now, follow))
            selected = set(numbers)
            for (s, e), child in self._children(db, card.id).items():
                if s == edit.season and e in selected and child["status"] in ("waiting", "searching", "review", "queued"):
                    self.jobs.recheck(db, child)
                    db.execute("DELETE FROM fn_candidates WHERE job=? AND origin='pansou'", (child["id"],))
                    db.execute("UPDATE fn_jobs SET attempts=0 WHERE id=?", (child["id"],))
            return {"ok": True}

    def refresh(self, follow, *, release=False):
        with self.jobs.transaction() as db:
            row = self._row(db, follow)
            if release:
                if self.jobs.mode != "demo" or fnos_acquire.live(self.store) or row["film"] not in catalog.EXAMPLES:
                    raise HTTPException(409, "仅限离线演示剧集模拟更新")
                if self._step(db, row["film"]) >= 2:
                    raise HTTPException(409, "示例新季已发布")
                db.execute("""INSERT INTO fn_releases VALUES(?,?,1)
                              ON CONFLICT(library,film) DO UPDATE SET step=step+1""", (row["library"], row["film"]))
            db.execute("""UPDATE fn_follows SET generation=generation+1,next_run=?
                          WHERE library=? AND film=?""", (int(time.time()), row["library"], row["film"]))

    def covered(self, db, row):
        return any(ep["aired"] and number(ep) == number(row) for rule in self._rules(db, row["film"])
                   for ep in json.loads(rule["episodes"]))

    def cancel(self, follow):
        with self.jobs.transaction() as db:
            row = self._row(db, follow)
            db.execute("DELETE FROM fn_follows WHERE id=?", (follow,))
            retained = {number(ep) for rule in self._rules(db, row["film"]) for ep in json.loads(rule["episodes"])
                        if ep["aired"]}
            for key, job in self._children(db, row["film"]).items():
                if job["managed"] and key not in retained:
                    self.jobs.stop(db, job)

    async def tick(self):
        """One lookup per series. Never publish a late result after scope or rule changes."""
        revision = self.store.revision
        with connect(self.store.database) as db:
            due = db.execute("""SELECT * FROM fn_follows WHERE library=? AND next_run<=?
                                ORDER BY next_run,rowid LIMIT 1""", (self.jobs.scope, int(time.time()))).fetchone()
            if not due:
                return
            card = catalog.Card.model_validate_json(due["target"])
            rules = self._rules(db, card.id)
            step = self._step(db, card.id)
        def version(rows):
            return [(r["id"], r["generation"]) for r in rows]

        try:
            entries = await self._observe(card, step)
            with self.jobs.transaction() as db:
                if revision == self.store.revision and version(rules) == version(self._rules(db, card.id)):
                    self._apply(db, card, rules, entries)
        except Exception as error:
            # An unexpected provider error must not starve the movie / single-episode queue.
            if not isinstance(error, HTTPException):
                logging.getLogger(__name__).warning("追剧核对等待重试 (%s)", type(error).__name__)
            if revision != self.store.revision:
                return
            with self.jobs.transaction() as db:
                for rule in rules:
                    db.execute("""UPDATE fn_follows SET error=?,next_run=? WHERE id=? AND generation=?""",
                               ("目录或片库暂时无法核实，已保留订阅", int(time.time()) + RETRY,
                                rule["id"], rule["generation"]))
