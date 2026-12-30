"""Family discovery only. All shares, search providers, library and clock are local fixtures."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import fnos_catalog, fnos_discovery, fnos_jobs, fnos_quality, fnos_schedule, fnos_sites, fnos_sources
from app import providers, settings
from app.database import connect
from app.fnos_main import app
from test_fnos_jobs import ADMIN, BASE, CREDENTIALS, HEADERS, INDEX, MOVIE, ROOT, SEARCH, admin, home, run, subscribe

MOVIE_CARD = dict(id="movie-27205", title="盗梦空间", year="2010", kind="movie")
TARGET = dict(MOVIE_CARD, quality="4k")
SITE = dict(name="试搜站点", enabled=True, kind="json", url="https://example.test", parameter="q", plugin="")


def offer(card, grade, key="primary", drive="quark"):
    name = f"{card.title}.{card.year}.{grade}.mkv"
    host = {"115": "115.com", "quark": "pan.quark.cn", "baidu": "pan.baidu.com"}[drive]
    return fnos_sources.manual(card, f"https://{host}/s/{key}", name, [name], "xT9R")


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


def select_drives(client, *drives):
    revision = client.get(SEARCH).json()["revision"]
    client.post(ADMIN + "/wall", json=dict(revision=revision, player_drives=list(drives))).raise_for_status()
    assert client.get(SEARCH).json()["player_drives"] == list(drives)


@pytest.mark.parametrize("site_needed", [False, True])
def test_exact_match_only_short_circuits_for_selected_drives(wall, monkeypatch, site_needed):
    calls = []

    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        calls.append(drives)
        # Simulate an index which ignores cloud_types and returns other accounts first.
        items = [offer(card, "4k", "outside")]
        if not site_needed:
            items.append(offer(card, "4k", "inside", "115"))
        return items

    async def site(card, row):
        calls.append(row["name"])
        return [offer(card, "4k", "inside", "baidu")]

    configure(wall, monkeypatch, primary, site)
    select_drives(wall, "115", "baidu")
    subscribe(wall, TARGET)
    summary = run()
    assert calls == [("115", "baidu")] + ([SITE["name"]] if site_needed else [])
    assert summary["quality_scope"] == "preferred" and "other_providers" not in summary
    candidate, = wall.get(SEARCH).json()["items"][0]["candidates"]
    assert candidate["drive"] == ("baidu" if site_needed else "115") and candidate["preference"] == "preferred"
    assert candidate["source"] == (SITE["name"] if site_needed else "PanSou")


def test_only_expand_cloud_types_after_site_miss_and_confirm_own_downgrade(wall, monkeypatch):
    calls = []

    def respond(request):
        body = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer " + INDEX["token"]
        if body["kw"] == "连接测试":
            return httpx2.Response(200, json={"total": 0})
        calls.append(body["cloud_types"])
        own = body["cloud_types"] == ["quark"]
        name = "盗梦空间.2010." + ("1080p" if own else "4k") + ".mkv"
        groups = {"quark" if own else "baidu": [{
            "url": "https://pan.quark.cn/s/ownLink" if own else "https://pan.baidu.com/s/otherLink",
            "password": "xT9R", "note": name, "files": [name],
        }]}
        return httpx2.Response(200, json={"merged_by_type": groups})

    async def site(card, row):
        calls.append(row["name"])
        return []

    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    configure(wall, monkeypatch, fnos_sources.search, site)
    select_drives(wall, "quark")
    job = subscribe(wall, TARGET)
    summary = run()
    assert calls == [["quark"], SITE["name"], ["baidu", "aliyun", "115"]]
    assert summary["target"]["quality"] == "4k" and summary["quality_scope"] == "preferred"
    assert summary["qualities"] == ["1080p"] and summary["other_providers"] == ["百度网盘"]
    for path in (BASE, f"{BASE}/{job}"):
        text = wall.get(path).text
        assert "百度网盘" in text
        for private in ("player_drives", "candidates", "trace", "ownLink", "otherLink", "xT9R",
                        "pan.quark.cn", "pan.baidu.com", ".mkv", INDEX["token"], SITE["name"]):
            assert private not in text
    own, other = wall.get(SEARCH).json()["items"][0]["candidates"]
    assert (own["preference"], own["drive"], own["qualities"]) == ("preferred", "quark", ["1080p"])
    assert (other["preference"], other["drive"], other["qualities"]) == ("alternative", "baidu", ["4k"])
    assert fnos_jobs.Jobs(app.state.setup).get(job)["other_providers"] == ["百度网盘"]
    quality_url = f"{BASE}/{job}/quality"
    assert wall.post(quality_url, json={"quality": "720p"}).status_code == 409
    accepted = wall.post(quality_url, json={"quality": "1080p"}).json()
    assert accepted["target"]["quality"] == "1080p" and "other_providers" not in accepted
    assert wall.get(SEARCH).json()["items"][0]["candidates"] == [own]
    assert wall.post(quality_url, json={"quality": "1080p"}).status_code == 409


def test_large_preferred_queue_reserves_space_for_site_fallback_without_requery(wall, monkeypatch):
    calls = []

    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        calls.append(drives)
        return [offer(card, "1080p", f"choice{i}", drive) for drive in drives for i in range(8)]

    async def site(card, row):
        calls.append(row["name"])
        return [offer(card, "4k", "fallback", "baidu")]

    configure(wall, monkeypatch, primary, site)
    select_drives(wall, "115", "quark")
    subscribe(wall, TARGET)
    result = run()
    assert calls == [("115", "quark"), SITE["name"]]
    assert result["other_providers"] == ["百度网盘"] and result["qualities"] == ["1080p"]
    offers = wall.get(SEARCH).json()["items"][0]["candidates"]
    assert len(offers) == fnos_jobs.MAX_CANDIDATES
    assert {row["drive"] for row in offers[:-1]} == {"115", "quark"}
    assert offers[-1]["preference"] == "alternative" and offers[-1]["drive"] == "baidu"


def test_matching_manual_share_hides_fallback_without_losing_it(wall, monkeypatch):
    async def primary(card, url, token, **options):
        return [] if options.get("drives") == ("115",) else [offer(card, "4k")]

    configure(wall, monkeypatch, primary)
    select_drives(wall, "115")
    job = subscribe(wall, TARGET)
    assert run()["other_providers"] == ["夸克网盘"]
    manual = offer(fnos_catalog.Card(**TARGET), "4k", "added", "115")
    wall.post(f"{ADMIN}/requests/{job}/manual", json=manual.model_dump(
        include={"url", "label", "files", "code"})).raise_for_status()
    item = wall.get(SEARCH).json()["items"][0]
    assert "other_providers" not in item and [c["drive"] for c in item["candidates"]] == ["115"]
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_candidates SET expires_at=1 WHERE origin='manual'")
    assert wall.get(f"{BASE}/{job}").json()["other_providers"] == ["夸克网盘"]


def test_unresponsive_fallback_does_not_block_own_quality_choice(wall, monkeypatch):
    async def primary(card, url, token, *, drives=None):
        if not drives or drives == ("quark",):
            return [offer(card, "1080p")]
        await asyncio.Event().wait()

    configure(wall, monkeypatch, primary)
    select_drives(wall, "quark")
    subscribe(wall, TARGET)
    monkeypatch.setattr(fnos_discovery, "SITE_SECONDS", 0.01)
    start = time.monotonic()
    item = run()
    assert time.monotonic() - start < 1
    assert item["qualities"] == ["1080p"] and "other_providers" not in item
    assert "其他网盘 · 超时" in wall.get(SEARCH).json()["items"][0]["trace"]


def test_revoked_or_expired_results_cannot_stop_fallback_or_remain_visible(wall, monkeypatch):
    calls = []

    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        calls.append(drives)
        if drives == ("quark",):
            results = fnos_sources.Matches()
            results.append(offer(card, "4k").model_copy(update={"expires_at": 1}))
            results.withdrawn.add("115:revoked")
            return results
        return [offer(card, "4k", "revoked", "115"), offer(card, "4k", "available", "baidu")]

    configure(wall, monkeypatch, primary)
    select_drives(wall, "quark")
    job = subscribe(wall, TARGET)
    summary = run()
    assert calls == [("quark",), ("baidu", "aliyun", "115")]
    assert summary["quality_scope"] == "alternative" and summary["other_providers"] == ["百度网盘"]
    only, = wall.get(SEARCH).json()["items"][0]["candidates"]
    assert only["url"].endswith("available")
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_candidates SET expires_at=1")
    summary = wall.get(f"{BASE}/{job}").json()
    assert summary["status"] == "waiting" and "other_providers" not in summary
    assert wall.get(SEARCH).json()["items"][0]["candidates"] == []


def test_drive_changes_requeue_search_and_discard_old_inflight_response(wall, monkeypatch):
    calls = []

    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        calls.append(drives)
        if drives == ("quark",):
            select_drives(wall, "115")
            return [offer(card, "4k", "outdated")]
        return [offer(card, "4k", "current", drives[0] if drives else "quark")]

    configure(wall, monkeypatch, primary)
    select_drives(wall, "quark")
    job = subscribe(wall, TARGET)
    assert run()["status"] == "queued"
    assert wall.get(SEARCH).json()["items"][0]["candidates"] == []
    assert run()["status"] == "review"
    item, = wall.get(SEARCH).json()["items"]
    assert item["id"] == job and item["attempts"] == 1 and item["candidates"][0]["drive"] == "115"
    assert app.state.jobs.claim() is None
    select_drives(wall, "115")
    assert app.state.jobs.claim() is None
    select_drives(wall, "baidu")
    assert run()["attempts"] == 2
    assert wall.get(SEARCH).json()["items"][0]["candidates"][0]["drive"] == "baidu"
    select_drives(wall)
    assert run()["attempts"] == 3
    only, = wall.get(SEARCH).json()["items"][0]["candidates"]
    assert "preference" not in only and calls == [("quark",), ("115",), ("baidu",), None]
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_jobs SET status='submitted', next_run=NULL")
    select_drives(wall, "115")
    assert app.state.jobs.claim() is None and app.state.jobs.get(job)["status"] == "submitted"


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


def test_edit_minimum_after_empty_search_retries_same_job_and_allows_unrestricted(wall, monkeypatch):
    calls = []

    async def primary(card, url, token):
        if card.title == "连接测试":
            return []
        calls.append(card.quality)
        return [] if card.quality == "4k" else [offer(card, "1080p")]

    configure(wall, monkeypatch, primary)
    created = wall.post(BASE, json=TARGET).json()
    job = created["id"]
    path = f"{BASE}/{job}/quality"
    assert created["quality_editable"] and run()["status"] == "waiting"
    assert wall.get(BASE).json()["items"][0]["quality_editable"]
    assert app.state.jobs.claim() is None
    assert wall.post(path, json={"quality": "1080p"}).status_code == 409
    body = {"expected": "4k", "quality": "1080p"}
    assert wall.post(path, json=body, headers={"origin": "https://other.test"}).status_code == 403
    for invalid in ({"expected": "4k"}, dict(body, expected="8k"), dict(body, quality="1k"), dict(body, id=job)):
        assert wall.post(path, json=invalid).status_code == 422
    changed = wall.post(path, json=body).json()
    assert changed["id"] == job and changed["target"] == dict(TARGET, quality="1080p")
    assert changed["status"] == "queued" and changed["next_run"] <= time.time() and changed["quality_editable"]
    assert wall.post(path, json=body).status_code == 409  # another device still sees 4K
    assert run()["qualities"] == ["1080p"] and calls == ["4k", "1080p"]
    assert wall.post(path, json={"expected": "1080p", "quality": None}).json()["target"] == MOVIE_CARD
    assert fnos_jobs.Jobs(app.state.setup).get(job)["target"] == MOVIE_CARD
    assert run()["status"] == "review" and calls[-1] is None
    raised = wall.post(path, json={"expected": None, "quality": "4k"}).json()
    assert raised["target"] == TARGET and len(wall.get(BASE).json()["items"]) == 1
    assert run()["status"] == "waiting" and calls[-1] == "4k"


def test_new_minimum_supersedes_inflight_search(wall, monkeypatch):
    async def primary(card, url, token):
        if card.title == "连接测试":
            return []
        if card.quality == "4k":
            assert wall.get(f"{BASE}/{job}").json()["quality_editable"]
            wall.post(f"{BASE}/{job}/quality", json={"expected": "4k", "quality": "720p"}).raise_for_status()
            return [offer(card, "4k", "outdated")]
        return [offer(card, "720p")]

    configure(wall, monkeypatch, primary)
    job = subscribe(wall, TARGET)
    assert run()["status"] == "queued"
    assert wall.get(SEARCH).json()["items"][0]["candidates"] == []
    assert run()["qualities"] == ["720p"]


def test_changing_minimum_does_not_resume_paused_search(wall):
    job = subscribe(wall, TARGET)
    store = app.state.setup
    store.save({"FNOS_SEARCH_MODE": "pansou", "FNOS_PANSOU_BUNDLED": "1", "FNOS_PANSOU_PAUSED": "1"})
    app.state.jobs.pause_companion()
    body = {"expected": "4k", "quality": "1080p"}
    changed = wall.post(f"{BASE}/{job}/quality", json=body).json()
    assert changed["status"] == "waiting" and fnos_discovery.paused(store)
    assert app.state.jobs.claim() is None
    store.save({"FNOS_PANSOU_PAUSED": ""})
    app.state.jobs.preferences_changed()
    assert app.state.jobs.claim()["id"] == job


@pytest.mark.parametrize("statement", [
    "UPDATE fn_jobs SET status='ready' WHERE id=?",
    "UPDATE fn_jobs SET status='cancelled' WHERE id=?",
    "UPDATE fn_jobs SET status='cloud_saved' WHERE id=?",
    "UPDATE fn_jobs SET status='review', lease_until=9999999999 WHERE id=?",
    "INSERT INTO fn_operations VALUES(?, 'receipt', 1, 2, NULL)",
    "INSERT INTO fn_saves VALUES(?, 'offer', 'ticket', 'queued', x'01', 0)",
    "INSERT INTO fn_receive(job, grants, receipt) VALUES(?, '{}', x'01')",
    "INSERT INTO fn_watches(job, offer) VALUES(?, 'offer')",
])
def test_edit_minimum_cannot_interrupt_transfer_or_reopen_ended_job(wall, statement):
    job = subscribe(wall, TARGET)
    with connect(app.state.setup.database) as db:
        db.execute(statement, (job,))
    assert not wall.get(f"{BASE}/{job}").json()["quality_editable"]
    assert wall.post(f"{BASE}/{job}/quality", json={"expected": "4k", "quality": None}).status_code == 409
    assert app.state.jobs.get(job)["target"] == TARGET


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
        assert item["managed"] and not item["quality_editable"]
        edit = {"expected": item["target"]["quality"], "quality": None}
        assert wall.post(f"{BASE}/{item['id']}/quality", json=edit).status_code == 409


@pytest.mark.parametrize("cache", ["current", "expired", "wrong_id", "wrong_year", "wrong_title", "missing"])
def test_discovery_uses_only_trusted_original_for_the_current_card(wall, monkeypatch, cache):
    queries = []

    def respond(request):
        assert request.url.host == "index.test"
        body = json.loads(request.content)
        if body["kw"] == "连接测试":
            return httpx2.Response(200, json={"total": 0})
        queries.append(body["kw"])
        return httpx2.Response(200, json={"merged_by_type": {"quark": [{
            "url": "https://pan.quark.cn/s/originalName", "note": "盗梦空间", "original_title": "Inception",
            "files": ["Inception.2010.4K.mkv"],
        }]}})

    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    configure(wall, monkeypatch, fnos_sources.search)
    jobs = app.state.jobs
    app.state.setup.save({"FNOS_TOKEN": "no-new-metadata-request"})
    assert wall.post(BASE, json=dict(TARGET, original="Inception")).status_code == 422
    subscribe(wall, TARGET)
    if cache != "missing":
        fields = {"wrong_id": {"id": "movie-999"}, "wrong_year": {"year": "2009"},
                  "wrong_title": {"title": "其他电影"}}.get(cache, {})
        film = SimpleNamespace(**(MOVIE_CARD | fields), original="Inception")
        jobs.remember(SimpleNamespace(items=[film]))
        if cache == "expired":
            jobs.original_titles[(film.id, film.title, film.year)] = (0, film.original)
    summary = run()
    assert queries == [MOVIE_CARD["title"]]
    assert summary["status"] == ("review" if cache == "current" else "waiting")
    assert summary.get("candidate_count", 0) == int(cache == "current")
    assert "Inception" not in wall.get(BASE).text
