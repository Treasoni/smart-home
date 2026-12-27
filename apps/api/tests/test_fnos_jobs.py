"""No external services: fixture PanSou responses and a real temporary SQLite database."""
import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import cinema, fnos_jobs, fnos_sources
from app.database import connect
from app.fnos_main import app

ROOT = "https://fn.test:18621"
HEADERS = {"origin": ROOT, "x-smart-home": "1", "x-cinema-action": "request"}
BASE = "/api/cinema/requests"
ADMIN = "/api/admin/fnos"
SEARCH = ADMIN + "/search"
CONFIG = ADMIN + "/config"
AUTH = ("cinema", "test-watching-pass")
CREDENTIALS = {"password": "test-fnos-temporary"}
EDIT = dict(revision=0, library_id="family", scenario="normal", imported=False,
            tmdb_enabled=False, family_enabled=True, family_password=AUTH[1])
MOVIE = dict(id="sample-autumn", kind="movie", title="第七个秋天", year="2025")
SHOW = dict(id="sample-orbit", kind="tv", title="回声航线", year="2026")
NEXT = dict(SHOW, season=2, episode=13)
SHARE = dict(url="https://pan.quark.cn/s/fixture42", label="第七个秋天 2025",
             files=["第七个秋天 2025.mkv"], code="hH92")
INDEX = {"mode": "pansou", "url": "https://index.test", "token": "private-test-token", "revision": 1}


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "fn.db"))
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "admin"))
    monkeypatch.setenv("CINEMA_PAIRING_CODE", "test-pairing-123456")


def claim(c):
    c.post("/api/admin/claim", json={**CREDENTIALS, "code": "test-pairing-123456"}).raise_for_status()
    c.post(CONFIG, json=EDIT).raise_for_status()


@pytest.fixture
def admin(home, monkeypatch):
    # Most tests step the same worker manually, without sleeps or scheduler races.
    async def pause(_):
        await asyncio.Event().wait()

    monkeypatch.setattr(fnos_jobs.Jobs, "run", pause)
    with TestClient(app, base_url=ROOT, headers=HEADERS) as c:
        claim(c)
        yield c


def subscribe(c, card=MOVIE, **kwargs):
    response = c.post(BASE, json=card, **kwargs)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def run():
    jobs = app.state.jobs
    row = jobs.claim()
    assert row is not None
    asyncio.run(jobs.process(row))
    return jobs.get(row["id"])


def count():
    with connect(app.state.setup.database) as db:
        return db.execute("SELECT count(*) FROM fn_operations").fetchone()[0]


def available(c, card=MOVIE):
    return c.post("/api/cinema/fnos/availability", json={"targets": [card]}).json()["results"][0]


def test_bundled_search_is_opt_in_checks_health_only_and_drops_external_token(admin, monkeypatch):
    from app import fnos_discovery as discovery, providers

    calls = []

    async def respond(_, method, url, **kwargs):
        calls.append((method, str(url), kwargs))
        return {"status": "ok", "auth_enabled": False, "total": 0}

    monkeypatch.setattr(providers, "_json", respond)
    env = "FNOS_BUNDLED_PANSOU_URL"
    monkeypatch.delenv(env, raising=False)
    edit = {"mode": "pansou", "bundled": True, "revision": 1}
    initial = admin.get(SEARCH).json()
    assert not initial["search_configured"] and not initial["bundled_pansou"]
    old = SimpleNamespace(values={"FNOS_PANSOU_URL": "http://Pansou.:8888", "FNOS_PANSOU_TOKEN": "old"})
    assert discovery._pan(old) == ("http://Pansou.:8888", "old")
    assert admin.post(SEARCH, json=edit).status_code == 409
    monkeypatch.setenv(env, "http://other.test")
    assert admin.post(SEARCH, json=edit).status_code == 409
    monkeypatch.setenv(env, discovery.BUNDLED_URL)
    assert discovery._pan(old) == ("", "")
    for invalid in (dict(edit, token=INDEX["token"]), dict(edit, url=INDEX["url"]), dict(edit, mode="manual"),
                    dict(INDEX, url=discovery.BUNDLED_URL), dict(edit, bundled="true")):
        assert admin.post(SEARCH, json=invalid).status_code == 422
    assert not calls
    assert admin.post(SEARCH, json=INDEX).json()["has_token"]
    result = admin.post(SEARCH, json=dict(edit, revision=2)).json()
    assert result["search_configured"] and result["using_bundled"] and result["bundled_pansou"]
    assert not result["url"] and not result["has_token"] and INDEX["token"] not in str(result)
    assert len(calls) == 2 and calls[-1] == ("GET", discovery.BUNDLED_URL + "/api/health", {})
    assert discovery._pan(app.state.setup) == (discovery.BUNDLED_URL, "")
    monkeypatch.delenv(env)
    assert discovery._pan(app.state.setup) == ("", "")
    assert not admin.get(SEARCH).json()["bundled_pansou"]
    assert not admin.post(SEARCH, json={"mode": "manual", "revision": 3}).json()["using_bundled"]


@pytest.mark.parametrize("reply", [{"status": "ok"}, {"status": "ok", "auth_enabled": True},
                                   {"status": "error", "auth_enabled": False}, TimeoutError()])
def test_unhealthy_bundled_search_keeps_settings(admin, monkeypatch, reply):
    from app import fnos_discovery as discovery, providers

    async def respond(*args):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(providers, "_json", respond)
    monkeypatch.setenv("FNOS_BUNDLED_PANSOU_URL", discovery.BUNDLED_URL)
    assert admin.post(SEARCH, json={"mode": "pansou", "revision": 1, "bundled": True}).status_code == 422
    assert admin.get(SEARCH).json()["revision"] == 1


def test_one_request_across_devices_and_scope_isolation(admin):
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.post(BASE, json=MOVIE).status_code == 401
    for headers in [{"origin": "https://elsewhere.test"}, {"sec-fetch-site": "cross-site"}, {"x-cinema-action": ""}]:
        assert admin.post(BASE, auth=AUTH, json=MOVIE, headers=headers).status_code == 403
    for extra in [dict(url="private"), dict(library_id="animation"), dict(title="spoofed"), dict(year="2024")]:
        assert admin.post(BASE, auth=AUTH, json=MOVIE | extra).status_code == 422
    assert admin.get(SEARCH, auth=AUTH).status_code == 401
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: admin.post(BASE, json=MOVIE, auth=AUTH), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 202]
    job, duplicate = (r.json()["id"] for r in responses)
    assert job == duplicate and len(admin.get(BASE, auth=AUTH).json()["items"]) == 1
    admin.post("/api/admin/login", json=CREDENTIALS).raise_for_status()
    admin.post(CONFIG, json=dict(EDIT, revision=1, library_id="animation")).raise_for_status()
    assert admin.get(BASE + "/" + job).status_code == 404
    assert admin.post(BASE + "/" + job + "/cancel", json={}).status_code == 404
    assert not admin.get(BASE).json()["items"] and not app.state.jobs.claim()
    assert subscribe(admin) != job


def test_mock_receipt_and_index_are_distinct_and_survive_cancel(admin, monkeypatch):
    clock = [1700000000]
    monkeypatch.setattr(fnos_jobs, "time", SimpleNamespace(time=lambda: clock[0]))
    job = subscribe(admin, NEXT)
    assert run()["status"] == "waiting"
    assert not app.state.jobs.claim() and count() == 0
    clock[0] += fnos_jobs.DEMO_RETRY
    receipt = run()
    assert receipt["status"] == "submitted" and count() == 1
    assert available(admin, NEXT)["status"] == "missing"
    assert admin.post(BASE, json=NEXT).json()["id"] == job
    clock[0] += fnos_jobs.INDEX_DELAY
    assert run()["status"] == "ready"
    assert available(admin, NEXT)["status"] == "present"
    assert available(admin, SHOW)["episodes"][-1] == {"season": 2, "episode": 13}
    admin.post(BASE + "/" + job + "/cancel", json={}).raise_for_status()
    assert not admin.get(BASE).json()["items"]
    assert available(admin, NEXT)["status"] == "present"
    assert subscribe(admin, NEXT) == job
    assert count() == 1 and not app.state.jobs.claim()


def test_no_external_query_for_present_unknown_or_ambiguous(admin, monkeypatch):
    calls = []

    async def search(card, url, token):
        calls.append(card.title)
        return []

    monkeypatch.setattr(fnos_sources, "search", search)
    admin.post(SEARCH, json=INDEX).raise_for_status()
    subscribe(admin, dict(SHOW, season=1, episode=13))
    assert not app.state.jobs.claim()
    admin.post(CONFIG, json=dict(EDIT, revision=2, scenario="ambiguous")).raise_for_status()
    run()
    job = subscribe(admin, NEXT)
    assert run()["status"] == "checking"
    assert calls == ["连接测试"]
    admin.post(CONFIG, json=dict(EDIT, revision=3, scenario="offline")).raise_for_status()
    run()
    run()
    assert admin.get(BASE + "/" + job).json()["status"] == "checking"
    assert calls == ["连接测试"] and not count()


def test_pansou_backoff_expiry_and_no_credential_leak(admin, monkeypatch):
    calls = []
    records = [[], TimeoutError(), [], "found", []]

    async def search(card, url, token):
        calls.append((url, token))
        entry = records.pop(0)
        if isinstance(entry, Exception):
            raise entry
        if entry == "found":
            return [fnos_sources.manual(card, **SHARE).model_copy(update={"expires_at": int(time.time()) + 90})]
        return entry

    monkeypatch.setattr(fnos_sources, "search", search)
    r = admin.post(SEARCH, json=INDEX)
    assert r.json()["has_token"] and INDEX["token"] not in r.text
    job = subscribe(admin)
    path = f"{ADMIN}/requests/{job}/retry"
    for status in ("waiting", "waiting", "review"):
        result = run()
        assert result["status"] == status and result["next_run"] > time.time()
        assert count() == 0
        if status != "review":
            admin.post(path, json={}).raise_for_status()
    listing = admin.get(SEARCH).json()
    candidate = listing["items"][0]["candidates"][0]
    assert candidate["expires_at"] <= time.time() + 90
    assert candidate["url"] == SHARE["url"]
    for value in (SHARE["code"], "fixture42", INDEX["token"]):
        assert value not in admin.get(BASE).text and value not in admin.get(BASE + "/" + job).text
        assert value.encode() not in app.state.setup.database.read_bytes()
    admin.post(path, json={}).raise_for_status()
    assert run()["status"] == "waiting"
    assert admin.post(ADMIN + "/candidates/" + candidate["id"] + "/confirm", json={}).status_code == 409
    assert not count() and calls == [(INDEX["url"], INDEX["token"])] * 5


def test_manual_approval_is_admin_only_scoped_and_idempotent(admin):
    admin.post(SEARCH, json={"mode": "manual", "revision": 1}).raise_for_status()
    job = subscribe(admin)
    assert run()["status"] == "waiting"
    path = f"{ADMIN}/requests/{job}/manual"
    for bad in [dict(label="第七个秋天 2016"), dict(url="https://elsewhere.test/s/abc"),
                dict(label="第七个秋天 已失效"), dict(files=["第七个秋天 2005.mkv"])]:
        assert admin.post(path, json=SHARE | bad).status_code == 422
    for _ in range(2):
        admin.post(path, json=SHARE).raise_for_status()
    offers = admin.get(SEARCH).json()["items"][0]["candidates"]
    assert len(offers) == 1
    confirm = ADMIN + "/candidates/" + offers[0]["id"] + "/confirm"
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.post(confirm, auth=AUTH, json={}).status_code == 401
    admin.post("/api/admin/login", json=CREDENTIALS).raise_for_status()
    admin.post(CONFIG, json=dict(EDIT, revision=2, scenario="forbidden")).raise_for_status()
    assert admin.post(confirm, json={}).status_code == 409 and not count()
    admin.post(CONFIG, json=dict(EDIT, revision=3)).raise_for_status()
    for _ in range(2):
        admin.post(confirm, json={}).raise_for_status()
    assert count() == 1 and admin.get(BASE + "/" + job).json()["status"] == "submitted"


def test_lease_expiry_and_late_worker_cannot_undo_cancel(admin):
    job = subscribe(admin)
    queue = app.state.jobs
    stale = queue.claim()
    assert not queue.claim()
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_jobs SET lease_until=1")
    replacement = queue.claim()
    assert replacement["generation"] > stale["generation"]
    asyncio.run(queue.process(stale))
    assert queue.get(job)["attempts"] == 0
    admin.post(BASE + "/" + job + "/cancel", json={}).raise_for_status()
    asyncio.run(queue.process(replacement))
    assert queue.get(job)["status"] == "cancelled" and count() == 0


def test_source_change_does_not_forward_old_token_or_accept_stale_revision(admin, monkeypatch):
    seen = []

    async def search(card, url, token):
        seen.append((url, token))
        if "bad.test" in url:
            raise ValueError("do not expose " + token)
        return []

    monkeypatch.setattr(fnos_sources, "search", search)
    admin.post(SEARCH, json=INDEX).raise_for_status()
    assert admin.post(SEARCH, json=INDEX).status_code == 409
    bad = admin.post(SEARCH, json=dict(INDEX, revision=2, url="https://bad.test", token=""))
    assert bad.status_code == 422 and seen[-1][1] == ""
    assert admin.get(SEARCH).json()["revision"] == 2
    saved = admin.post(SEARCH, json=dict(INDEX, revision=2, url="https://changed.test", token="")).json()
    assert not saved["has_token"] and seen[-1][1] == ""


def test_tmdb_title_must_come_from_trusted_wall_and_not_be_forged(admin, monkeypatch):
    def request(*args):
        return [dict(id=817, title="测试电影", adult=False, release_date="2020-10-01")]

    monkeypatch.setattr(cinema, "_request", request)
    admin.post(CONFIG, json=dict(EDIT, revision=1, tmdb_enabled=True, tmdb_token="test-only")).raise_for_status()
    movie = dict(id="movie-817", title="测试电影", year="2020", kind="movie")
    assert admin.post(BASE, json=movie).status_code == 422
    assert admin.get("/api/cinema/trending").json()["source"] == "tmdb"
    assert admin.post(BASE, json=dict(movie, title="任意查询")).status_code == 422
    assert subscribe(admin, movie)


def test_worker_resumes_after_shutdown_without_open_page(home, monkeypatch):
    monkeypatch.setattr(fnos_jobs, "DEMO_RETRY", 1)
    monkeypatch.setattr(fnos_jobs, "INDEX_DELAY", 1)
    with TestClient(app, base_url=ROOT, headers=HEADERS) as first:
        claim(first)
        job = subscribe(first)
        deadline = time.monotonic() + 4
        while app.state.jobs.get(job)["attempts"] == 0 and time.monotonic() < deadline:
            time.sleep(.03)
        assert app.state.jobs.get(job)["attempts"] > 0
    with TestClient(app, base_url=ROOT, headers=HEADERS) as second:
        # No browser polling: check persistence via the database, without waking the scheduler.
        deadline = time.monotonic() + 8
        while app.state.jobs.get(job)["status"] != "ready" and time.monotonic() < deadline:
            time.sleep(.05)
        assert second.get(BASE + "/" + job, auth=AUTH).json()["status"] == "ready"
        assert count() == 1


def test_confirmed_submission_recovers_without_another_search(admin, monkeypatch):
    job = subscribe(admin)
    assert run()["status"] == "waiting"
    admin.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
    assert run()["status"] == "submitted"
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=?", (int(time.time()) + 120,))
    restored = fnos_jobs.Jobs(app.state.setup)
    restored.retry(job)
    asyncio.run(restored.process(restored.claim()))
    assert restored.get(job)["status"] == "submitted"
    assert restored.get(job)["attempts"] == 2 and count() == 1
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=1")
    restored.retry(job)
    asyncio.run(restored.process(restored.claim()))
    assert restored.get(job)["status"] == "ready"
    admin.post(SEARCH, json={"revision": 1, "mode": "manual"}).raise_for_status()
    assert run()["attempts"] == 2 and count() == 1


@pytest.mark.parametrize("action", ["cancel", "switch"])
def test_late_pansou_response_cannot_publish_after_cancel_or_scope_change(admin, monkeypatch, action):
    async def search(card, url, token):
        if card.title == "连接测试":
            return []
        if action == "cancel":
            app.state.jobs.cancel(job)
        else:
            app.state.setup.save({"FNOS_LIBRARY": '{"library_id":"animation","scenario":"normal","imported":false}'})
            app.state.jobs.changed()
        return [fnos_sources.manual(card, **SHARE)]

    monkeypatch.setattr(fnos_sources, "search", search)
    admin.post(SEARCH, json=INDEX).raise_for_status()
    job = subscribe(admin)
    asyncio.run(app.state.jobs.process(app.state.jobs.claim()))
    assert not admin.get(BASE).json()["items"]
    with connect(app.state.setup.database) as db:
        assert not db.execute("SELECT 1 FROM fn_candidates").fetchone()
    assert not count()


def test_expired_offer_and_subscription_limit(admin):
    job = subscribe(admin)
    admin.post(f"{ADMIN}/requests/{job}/manual", json=SHARE).raise_for_status()
    offer = admin.get(SEARCH).json()["items"][0]["candidates"][0]["id"]
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_candidates SET expires_at=1")
    assert admin.post(f"{ADMIN}/candidates/{offer}/confirm", json={}).status_code == 409
    assert not count()
    app.state.request_times.extend([time.monotonic()] * 60)
    assert admin.post(BASE, json=NEXT).status_code == 429
