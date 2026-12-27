"""Family discovery only. All shares, search providers, library and clock are local fixtures."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import fnos_catalog, fnos_discovery, fnos_jobs, fnos_quality, fnos_schedule, fnos_sites, fnos_sources, settings
from app.database import connect
from app.fnos_main import app
from test_fnos_jobs import ADMIN, BASE, CREDENTIALS, HEADERS, INDEX, MOVIE, ROOT, SEARCH, admin, home, run, subscribe

MOVIE_CARD = dict(id="movie-27205", title="盗梦空间", year="2010", kind="movie")
TARGET = dict(MOVIE_CARD, quality="4k")
SITE = dict(name="试搜站点", enabled=True, kind="json", url="https://example.test", parameter="q", plugin="")


def offer(card, grade, key="primary"):
    name = f"{card.title}.{card.year}.{grade}.mkv"
    return fnos_sources.manual(card, f"https://pan.quark.cn/s/{key}", name, [name], "xT9R")


@pytest.fixture
def wall(home, monkeypatch):
    async def pause(_):
        await asyncio.Event().wait()

    monkeypatch.setattr(fnos_jobs.Jobs, "run", pause)
    with TestClient(app, base_url=ROOT, headers=HEADERS) as client:
        client.post("/api/admin/claim", json={**CREDENTIALS, "code": "test-pairing-123456"}).raise_for_status()
        app.state.jobs.remember(SimpleNamespace(items=[SimpleNamespace(**MOVIE_CARD)]))
        yield client


def configure(client, monkeypatch, primary, site=None):
    monkeypatch.setattr(fnos_sources, "search", primary)
    if site:
        monkeypatch.setattr(fnos_sites, "search", site)
        app.state.setup.save({fnos_discovery.SITES: json.dumps([SITE])})
    revision = client.get(SEARCH).json()["revision"]
    result = client.post(SEARCH, json=dict(INDEX, revision=revision))
    result.raise_for_status()
    assert result.json()["wall_only"] is True


@pytest.mark.parametrize(("name", "grade"), [
    ("电影.3840x2160.mkv", "4k"), ("电影.2160P.WEB-DL", "4k"), ("4K原盘", "4k"),
    ("电影.1920×1080", "1080p"), ("【FHD】", "1080p"), ("电影.720p", "720p"),
    ("电影.4K.1080p.mkv", None), ("14K或x1080p", None), ("电影.高清", None),
])
def test_grade(name, grade):
    assert fnos_quality.resolution(name) == grade
    assert fnos_quality.accepts(None, grade)
    assert fnos_quality.accepts("4k", grade) == (grade == "4k")


def test_only_matching_video_files_influence_quality():
    card = fnos_catalog.Card(**TARGET)
    result = fnos_sources.manual(card, "https://pan.quark.cn/s/primary", "盗梦空间 2010 4K",
                                 ["盗梦空间.2010.1080p.mkv", "盗梦空间.2010.4K.预告片.mp4",
                                  "其他电影.2010.4k.mkv", "盗梦空间.4k.nfo"])
    assert result.qualities == ["1080p"]


def test_without_library_only_trusted_real_titles_can_be_requested(wall):
    initial = wall.get(SEARCH).json()
    assert initial["wall_only"] and initial["mode"] == "manual"
    result = wall.post("/api/cinema/fnos/availability", json={"targets": [MOVIE_CARD]}).json()
    assert result["mode"] == "wall" and result["configured"] and result["results"][0]["status"] == "missing"
    for invalid in [MOVIE, dict(TARGET, title="任意片名"), dict(TARGET, id="movie-12345"), dict(TARGET, quality="8k")]:
        assert wall.post(BASE, json=invalid).status_code == 422
    assert wall.post(SEARCH, json={"mode": "demo", "revision": initial["revision"]}).status_code == 409
    job = subscribe(wall, TARGET)
    assert run()["status"] == "waiting"
    assert wall.get(BASE).json()["wall_only"]
    assert wall.post(BASE, json=dict(TARGET, quality="720p")).status_code == 409
    wall.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    assert subscribe(wall, dict(TARGET, quality="1080p")) == job
    assert run()["target"]["quality"] == "1080p"


def test_first_suitable_result_stops_search_and_protects_share(wall, monkeypatch):
    calls = []

    async def primary(card, url, token):
        calls.append((card.title, settings.setting("FNOS_SOURCES")))
        return [offer(card, "4k")]

    async def other(card, row):
        pytest.fail("A suitable first-party file should stop discovery")

    configure(wall, monkeypatch, primary, other)
    job = subscribe(wall, TARGET)
    assert run()["qualities"] == ["4k"]
    assert calls == [(name, json.dumps([SITE])) for name in ("连接测试", MOVIE_CARD["title"])]
    for path in [BASE, f"{BASE}/{job}"]:
        assert "primary" not in wall.get(path).text and "xT9R" not in wall.get(path).text
    result, = wall.get(SEARCH).json()["items"]
    candidate, = result["candidates"]
    assert candidate["url"].endswith("/primary") and candidate["code"] == "xT9R"
    path = f"{ADMIN}/candidates/{candidate['id']}"
    assert wall.post(path + "/confirm", json={}).status_code == 409
    assert wall.post(path + "/inspect", json={"revision": app.state.setup.revision}).status_code == 409
    assert wall.post(f"{BASE}/{job}/quality", json={"quality": "1080p"}).status_code == 409


@pytest.mark.parametrize("fallback", ["720p", "2160p"])
def test_prefer_matching_fallback_and_only_accept_current_lower_choices(wall, monkeypatch, fallback):
    calls = []

    async def primary(card, url, token):
        calls.append("PanSou")
        return [offer(card, "1080p")]

    async def other(card, row):
        calls.append(row["name"])
        return [offer(card, fallback, "fallback")]

    configure(wall, monkeypatch, primary, other)
    job = subscribe(wall, TARGET)
    result = run()
    assert calls == ["PanSou", "PanSou", SITE["name"]]
    assert result["next_run"] <= time.time() + 72
    assert result["target"]["quality"] == "4k"
    assert result["status"] == "review"
    path = f"{BASE}/{job}/quality"
    body = {"quality": "1080p"}
    if fallback == "2160p":
        assert result["qualities"] == ["4k", "1080p"]
        assert wall.get(SEARCH).json()["items"][0]["candidates"][0]["url"].endswith("/fallback")
        assert wall.post(path, json=body).status_code == 409
        return
    assert result["qualities"] == ["1080p", "720p"]
    assert wall.post(path, json=body, headers={"origin": "https://other.test"}).status_code == 403
    assert wall.post(path, json={"quality": "4k"}).status_code == 409
    assert wall.post(path, json={"quality": None}).status_code == 422
    assert wall.post(path, json=body).json()["target"]["quality"] == "1080p"
    assert wall.post(path, json=body).status_code == 409
    restored = fnos_jobs.Jobs(app.state.setup)
    assert restored.get(job)["target"]["quality"] == "1080p"
    with connect(app.state.setup.database) as db:
        for table in ("fn_operations", "fn_saves", "fn_watches"):
            assert not db.execute(f"SELECT * FROM {table}").fetchall()
        db.execute("UPDATE fn_jobs SET status='submitted', next_run=NULL")
    restored.changed(source=True)
    assert not restored.claim() and restored.get(job)["status"] == "submitted"
    assert wall.post(f"{ADMIN}/requests/{job}/retry", json={}).status_code == 409


def test_hung_primary_still_uses_site_and_expired_result_cannot_be_accepted(wall, monkeypatch):
    async def primary(card, url, token):
        if card.title == "连接测试":
            return []
        await asyncio.Event().wait()

    async def other(card, row):
        return [offer(card, "1080p", "backup")]

    configure(wall, monkeypatch, primary, other)
    monkeypatch.setattr(fnos_discovery, "PRIMARY_SECONDS", 0.01)
    job = subscribe(wall, TARGET)
    start = time.monotonic()
    assert run()["qualities"] == ["1080p"]
    assert time.monotonic() - start < 1
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_candidates SET expires_at=1")
    assert wall.post(f"{BASE}/{job}/quality", json={"quality": "1080p"}).status_code == 409
    result = wall.get(f"{BASE}/{job}").json()
    assert result["target"]["quality"] == "4k" and result["status"] == "waiting"


def test_legacy_simulation_does_not_override_requested_grade(admin):
    card = dict(MOVIE, quality="4k")
    job = subscribe(admin, card)
    run()
    admin.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
    assert run()["status"] == "waiting"
    name = f"{card['title']}.2025.720p.mkv"
    admin.post(f"{ADMIN}/requests/{job}/manual", json={
        "url": "https://pan.quark.cn/s/quality", "label": name, "files": [name],
    }).raise_for_status()
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    confirm = f"{ADMIN}/candidates/{candidate['id']}/confirm"
    assert admin.post(confirm, json={}).status_code == 409
    admin.post(f"{BASE}/{job}/quality", json={"quality": "720p"}).raise_for_status()
    admin.post(confirm, json={}).raise_for_status()


def test_each_rule_keeps_its_own_minimum_when_new_episodes_air(wall, monkeypatch):
    series = dict(id="tv-1396", title="绝命毒师", year="2008", kind="tv")
    app.state.jobs.remember(SimpleNamespace(items=[SimpleNamespace(**series)]))
    count = 1

    async def schedule(card, token, step):
        return [fnos_schedule.Episode(s, e, "2009-01-01") for s in (1, 2) for e in range(1, count + 1)]

    monkeypatch.setattr(fnos_schedule, "schedule", schedule)
    for season, grade in [(1, "4k"), (2, "720p")]:
        wall.post(BASE + "/follows", json=dict(target=dict(series, quality=grade), mode="season",
                                               season=season)).raise_for_status()
    count = 2
    app.state.jobs.changed(source=True)
    asyncio.run(app.state.jobs.follows.tick())
    items = wall.get(BASE).json()["items"]
    assert len(items) == 4
    for item in items:
        assert item["target"]["quality"] == ("4k" if item["target"]["season"] == 1 else "720p")
