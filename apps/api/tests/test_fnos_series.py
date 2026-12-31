"""Series coverage and anime numbering using temporary household data and local fixtures."""
import asyncio
from types import SimpleNamespace

import pytest

from app import fnos_inventory, fnos_jobs, fnos_schedule, fnos_series, fnos_sources
from app.database import connect
from app.fnos_catalog import Card
from app.fnos_main import app
from test_fnos_jobs import ADMIN, BASE, SHOW, admin, home
from test_fnos_quality import wall

TARGET = dict(id="tv-3109", kind="tv", title="星海小队", year="2020")
CARD = Card(**TARGET, season=2, episode=1)
FIRST = "2000-01-01"


@pytest.fixture
def schedule(wall, monkeypatch):
    app.state.jobs.remember(SimpleNamespace(items=[SimpleNamespace(**TARGET)]))
    rows = [fnos_schedule.Episode(1, 1, FIRST), fnos_schedule.Episode(2, 1, FIRST),
            fnos_schedule.Episode(2, 2, FIRST), fnos_schedule.Episode(2, 3, None)]

    async def directory(card, token, step=0):
        return rows

    monkeypatch.setattr(fnos_schedule, "schedule", directory)
    return rows


def follow(wall, **fields):
    response = wall.post(BASE + "/follows", json={"mode": "all", "target": TARGET, **fields})
    response.raise_for_status()
    return response.json()["id"]


def numbering(wall, ident, season=2, action="preview", **fields):
    return wall.post(f"{ADMIN}/follows/{ident}/numbering", json={
        "season": season, "action": action, **fields})


def confirm(wall, ident, season=2, first=37):
    data = numbering(wall, ident, season, first=first).json()
    response = numbering(wall, ident, season, "apply", ticket=data["ticket"], confirmed=True)
    response.raise_for_status()
    return data


def read(card=CARD):
    with connect(app.state.setup.database) as db:
        return fnos_series.absolute_series(db, "wall", card)


def tick(wall, ident):
    wall.post(f"{BASE}/follows/{ident}/refresh", json={}).raise_for_status()
    asyncio.run(app.state.jobs.follows.tick())


@pytest.mark.parametrize("path", [
    "星海小队.2020.EP037.1080p.mkv", "星海小队 (2020)/037.mp4", "星海小队 (2020)/第37话.mkv",
    "星海小队.2020.第37集.mkv", "STAR TEAM (2020)/E37.mkv",
])
def test_bare_number_requires_explicit_binding(path):
    assert fnos_series.possible(CARD, path, "Star Team")
    assert fnos_series.matches(CARD, path, 37, "Star Team")
    assert not fnos_series.matches(CARD, path, 36, "Star Team")
    assert not fnos_series.matches(CARD, path, None, "Star Team")


@pytest.mark.parametrize("path", [
    "037.mp4", "星海小队/037.mp4", "星海小队2020/other/037.mp4", "其他节目 2020/037.mp4",
    "星海小队 2019/037.mp4", "星海小队 2020/特典/037.mp4", "星海小队 2020/OVA 37.mp4",
    "星海小队 2020/SP37.mkv", "星海小队 2020/S02E37.mkv", "星海小队 2020/Special 37.mkv",
    "星海小队 2020/037-039.mkv", "星海小队 2020/第37至38集.mp4", "星海小队 2020/37+38.mp4",
    "星海小队 2020/037/037.mkv", "星海小队 2020/037.txt", "星海小队 2020/037.2019.mp4",
    "星海小队 2020/../037.mp4", "星海小队 2020/037E38.mp4", "星海小队 2020/37.5.mkv",
])
def test_conflict_or_bonus_never_maps(path):
    assert not fnos_series.possible(CARD, path)
    assert not fnos_series.matches(CARD, path, 37)


@pytest.mark.parametrize("tag", ["OVA", "SP01", "特别篇", "花絮", "合并", "–02", "-E02", "、第2集"])
def test_explicit_markers_cannot_hide_specials_or_compilations(tag):
    assert fnos_series.ambiguous(f"星海小队.2020.S02E01{tag}.mkv", CARD.title)
    assert not fnos_series.ambiguous("特别行动.2020.S02E01 - 1080p.mkv", "特别行动")


def test_long_series_explicit_episode_does_not_replace_premiere_year():
    assert fnos_series.matches(CARD, "星海小队 (2020)/EP2001.mkv", 2001)
    assert fnos_series.matches(CARD, "星海小队 (2020)/第2020话.mkv", 2020)
    assert not fnos_series.matches(CARD, "星海小队/第2020话.mkv", 2020)
    assert not fnos_series.matches(CARD, "星海小队 (2020)/2001.mkv", 2001)


def test_preview_apply_reuse_revoke_and_expiry(wall, schedule):
    ident = follow(wall)
    data = numbering(wall, ident, first=37).json()
    assert data["episodes"] == [1, 2, 3] and data["offset"] == 36 and not read()
    ticket = data["ticket"]
    for invalid in [{"confirmed": False}, {"first": 9, "confirmed": True}, {"confirmed": 1}]:
        assert numbering(wall, ident, action="apply", ticket=ticket, **invalid).status_code == 422
    assert numbering(wall, ident, 1, "apply", ticket=ticket, confirmed=True).status_code == 409
    assert not read()
    numbering(wall, ident, action="apply", ticket=ticket, confirmed=True).raise_for_status()
    assert numbering(wall, ident, action="apply", ticket=ticket, confirmed=True).status_code == 409
    assert read() == {37: (2, 1), 38: (2, 2)}
    assert not read(CARD.model_copy(update={"year": "2021"}))
    with connect(app.state.setup.database) as db:
        assert fnos_series.absolute(db, "other", CARD) is None
        assert fnos_series.absolute(db, "wall", CARD) == 37
    schedule.append(fnos_schedule.Episode(2, 4, FIRST))
    tick(wall, ident)
    assert read() == {37: (2, 1), 38: (2, 2), 40: (2, 4)}
    assert numbering(wall, ident, 1, first=40).status_code == 409
    # Preview a removal; an intervening refresh invalidates the confirmation.
    clear = numbering(wall, ident).json()
    tick(wall, ident)
    assert numbering(wall, ident, action="clear", ticket=clear["ticket"], confirmed=True).status_code == 409
    clear = numbering(wall, ident).json()
    numbering(wall, ident, action="clear", ticket=clear["ticket"], confirmed=True).raise_for_status()
    assert not read()
    confirm(wall, ident)
    wall.post(f"{BASE}/follows/{ident}/cancel", json={}).raise_for_status()
    assert not read()


def test_mapping_cannot_be_forged_or_modified_during_transfer(wall, schedule):
    ident = follow(wall)
    assert numbering(wall, ident, 0, first=37).status_code == 422
    assert numbering(wall, ident, 3, first=37).status_code == 409
    assert numbering(wall, ident, first=99999).status_code == 422
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_jobs SET status='review',lease_until=9999999999 WHERE season=2")
    data = numbering(wall, ident, first=37).json()
    assert numbering(wall, ident, action="apply", ticket=data["ticket"], confirmed=True).status_code == 409
    assert not read()
    wall.post("/api/admin/logout", json={}).raise_for_status()
    assert numbering(wall, ident, first=37).status_code == 401


def test_inventory_reconciled_before_queue_no_private_fields(wall, schedule, monkeypatch):
    public = {(2, 1): {"provider": "quark", "quality": "1080p", "size": 100, "id": "never-display"}}
    calls = []

    def series(db, store, card, *, private=False):
        assert not private
        calls.append(card.id)
        return public

    monkeypatch.setattr(fnos_inventory, "series", series)
    ident = follow(wall)
    response = wall.get(BASE)
    assert "never-display" not in response.text and calls == [TARGET["id"]]
    assert len(response.json()["items"]) == 2
    ep = response.json()["follows"][0]["episodes"][1]
    assert ep["status"] == "present" and ep["quality"] == "1080p" and "job" not in ep
    public[2, 2] = public[2, 1]
    tick(wall, ident)
    assert wall.get(BASE).json()["follows"][0]["episodes"][2]["status"] == "present"
    public.clear()
    tick(wall, ident)
    assert len(wall.get(BASE).json()["items"]) == 3


def test_long_series_batch_preserves_new_releases_and_backfills(wall, schedule):
    schedule[:] = [fnos_schedule.Episode(1, number, FIRST) for number in range(1, 2601)]
    ident = follow(wall)
    state = wall.get(BASE).json()
    assert len(state["items"]) == 24
    assert {2600, 2599, 1, 2} <= {job["target"]["episode"] for job in state["items"]}
    assert "2576 集等待分批查找" in state["follows"][0]["message"]
    tick(wall, ident)
    assert len(wall.get(BASE).json()["items"]) == 48


def test_long_series_waiting_rotation_respects_receipts_pause_and_scope(wall, schedule, monkeypatch):
    monkeypatch.setattr(fnos_jobs, "MAX_ACTIVE", 4)
    schedule[:] = [fnos_schedule.Episode(1, n, FIRST) for n in range(1, 7)]
    store = app.state.setup
    jobs = app.state.jobs
    store.save({"FNOS_SEARCH_MODE": "pansou", "FNOS_PANSOU_BUNDLED": "1"})
    ident = follow(wall)

    def parked():
        with connect(store.database) as db:
            return {r[0] for r in db.execute("""SELECT episode FROM fn_jobs
                JOIN fn_follow_parked p ON p.job=id""")}

    with jobs.transaction() as db:
        db.execute("UPDATE fn_jobs SET status='waiting',attempts=1,next_run=0")
        db.execute("""INSERT INTO fn_receive(job,grants,receipt) SELECT id,'{}',?
                      FROM fn_jobs WHERE episode=2""", (b"receipt",))
        db.execute("UPDATE fn_jobs SET status='verifying',next_run=NULL WHERE episode=2")
        db.execute("INSERT INTO fn_receive(job,grants) SELECT id,'{}' FROM fn_jobs WHERE episode=3")
    store.save({"FNOS_PANSOU_PAUSED": "1"})
    jobs.pause_companion()
    tick(wall, ident)
    assert not parked() and not jobs.claim()
    store.save({"FNOS_PANSOU_PAUSED": "0"})
    with jobs.transaction() as db:
        db.execute("UPDATE fn_jobs SET lease_until=9999999999 WHERE episode=1")
    tick(wall, ident)
    assert parked() == {3, 4}
    assert {jobs.claim()["episode"] for _ in range(2)} == {5, 6}
    assert jobs.claim() is None
    # Restarting cannot clear the rotation or reactivate all pending rows.
    jobs = app.state.jobs = fnos_jobs.Jobs(store)
    assert not jobs.claim()
    with jobs.transaction() as db:
        assert not jobs.room(db)
        db.execute("UPDATE fn_jobs SET lease_until=0,status='waiting',attempts=1,next_run=0 WHERE episode>=5")
    tick(wall, ident)
    assert parked() == {5, 6}
    assert {jobs.claim()["episode"] for _ in range(2)} == {3, 4}
    with jobs.transaction() as db:
        assert db.execute("""SELECT grants FROM fn_receive JOIN fn_jobs ON job=id
                            WHERE episode=3""").fetchone()[0] == "{}"
    for _ in range(2):
        with jobs.transaction() as db:
            db.execute("UPDATE fn_jobs SET lease_until=0,status='waiting',next_run=0 WHERE episode>=3")
        tick(wall, ident)
        with jobs.transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM fn_jobs").fetchone()[0] == 6
            assert db.execute("SELECT COUNT(*) FROM fn_follow_parked").fetchone()[0] == 2
    wall.post(f"{BASE}/follows/{ident}/cancel", json={}).raise_for_status()
    assert not parked() and not jobs.claim()


def test_queue_limit_for_external_library_does_not_use_wall_rotation(admin, monkeypatch):
    monkeypatch.setattr(fnos_jobs, "MAX_ACTIVE", 1)
    jobs = app.state.jobs
    assert not jobs.wall_only
    result = admin.post(BASE + "/follows", json={"target": SHOW, "mode": "all"})
    result.raise_for_status()
    ident = result.json()["id"]
    with jobs.transaction() as db:
        db.execute("UPDATE fn_jobs SET status='waiting',attempts=1,next_run=0")
    jobs.follows.refresh(ident, release=True)
    app.state.setup.save({"FNOS_SEARCH_MODE": "sites"})
    tick(admin, ident)
    with jobs.transaction() as db:
        assert not db.execute("SELECT 1 FROM fn_follow_parked").fetchone()
        assert list(r[0] for r in db.execute("SELECT episode FROM fn_jobs")) == [13]


def test_rotation_never_parks_manual_candidates_or_independent_subscriptions(wall, schedule, monkeypatch):
    monkeypatch.setattr(fnos_jobs, "MAX_ACTIVE", 3)
    schedule[:] = [fnos_schedule.Episode(1, n, FIRST) for n in range(1, 6)]
    jobs = app.state.jobs
    app.state.setup.save({"FNOS_SEARCH_MODE": "sites"})
    ident = follow(wall)
    jobs.subscribe(CARD.model_copy(update={"season": 1, "episode": 1}))
    with jobs.transaction() as db:
        db.execute("UPDATE fn_jobs SET status='waiting',attempts=1,next_run=0")
        row = db.execute("SELECT * FROM fn_jobs WHERE episode=2").fetchone()
        card = Card.model_validate_json(row["target"])
        name = "星海小队.2020.S01E02.1080p.mkv"
        jobs._add(db, row["id"], fnos_sources.manual(card, "https://pan.quark.cn/s/test", name, [name], ""), "manual")
    tick(wall, ident)
    with jobs.transaction() as db:
        assert [r[0] for r in db.execute(
            "SELECT episode FROM fn_jobs JOIN fn_follow_parked ON id=job")] == [3]
        assert db.execute("SELECT COUNT(*) FROM fn_jobs").fetchone()[0] == 4
    wall.post(f"{BASE}/follows/{ident}/cancel", json={}).raise_for_status()
    assert [r["target"]["episode"] for r in wall.get(BASE).json()["items"]] == [1]


def test_share_advice_splits_gaps_and_never_exposes_links_or_counts_expired(wall, schedule):
    schedule[:] = [fnos_schedule.Episode(2, n, FIRST) for n in range(1, 6)]
    follow(wall)
    jobs = app.state.jobs
    with jobs.transaction() as db:
        rows = list(db.execute("SELECT * FROM fn_jobs"))
        for row in rows:
            target = Card.model_validate_json(row["target"])
            for key, covers in [("first", {1, 2, 3}), ("second", {2, 3, 4}), ("other", {5})]:
                if row["episode"] not in covers:
                    continue
                manifest = [f"星海小队.2020.S02E{n:02d}.1080p.mkv" for n in sorted(covers)]
                offer = fnos_sources.manual(target, f"https://pan.quark.cn/s/{key}", "星海小队 2020", manifest, "a89B")
                jobs._add(db, row["id"], offer, "pansou")
        db.execute("UPDATE fn_jobs SET status='review'")
        db.execute("UPDATE fn_candidates SET expires_at=0 WHERE job=?", (rows[-1]["id"],))
        assert fnos_series.coverage(db, jobs, CARD) == {"quark:first": 3, "quark:second": 3}
    response = wall.get(BASE)
    assert "https://" not in response.text and "a89B" not in response.text
    hints = response.json()["follows"][0]["coverage"]
    assert [x["episodes"] for x in hints] == [[[2, 1], [2, 2], [2, 3]], [[2, 4]]]


def test_larger_schedules_keep_complete_pages_after_timeout(monkeypatch):
    pages = {}
    calls = []
    series = {"id": CARD.number, "first_air_date": "2020-05-05", "number_of_seasons": 55,
              "number_of_episodes": 55,
              "seasons": [dict(id=500+s, season_number=s, episode_count=1) for s in range(1, 56)]}
    pages[""] = series
    for s in range(1, 56):
        pages[f"/season/{s}"] = dict(id=500+s, season_number=s, episodes=[dict(
            episode_number=1, season_number=s, air_date=FIRST)])

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def mock(client, method, url, **kwargs):
        page = url.split(str(CARD.number))[1].split("?")[0]
        calls.append(page)
        if page == "/season/10" and calls.count(page) == 1:
            raise ValueError
        return pages[page]

    monkeypatch.setattr(fnos_schedule, "_pages", fnos_schedule.OrderedDict())
    monkeypatch.setattr(fnos_schedule, "monotonic", lambda: 100)
    monkeypatch.setattr(fnos_schedule, "_client", Client)
    monkeypatch.setattr(fnos_schedule.providers, "_json", mock)
    with pytest.raises(ValueError):
        asyncio.run(fnos_schedule._fetch(CARD, "fixture-token"))
    monkeypatch.setattr(fnos_schedule, "monotonic", lambda: 250)
    assert len(asyncio.run(fnos_schedule._fetch(CARD, "fixture-token"))) == 55
    assert not fnos_schedule._pages
    assert calls.count("/season/1") == 1 and calls.count("/season/10") == 2
