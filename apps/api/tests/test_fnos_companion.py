"""Exercise the full admin routes and persistent queue without network, NAS or credentials."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest

from app import fnos_companion as companion, fnos_discovery, fnos_sources, providers
from app.database import connect
from app.fnos_main import app
from app.setup_store import SetupStore
from test_fnos_jobs import ADMIN, INDEX, SEARCH, home, subscribe
from test_fnos_quality import TARGET, offer, wall

ENABLE = ADMIN + "/companion/enable"
PAUSE = ADMIN + "/companion/pause"
PROBE = ADMIN + "/companion/probe"


@pytest.fixture(autouse=True)
def controller(monkeypatch):
    monkeypatch.setenv("FNOS_COMPANION", "1")
    monkeypatch.setenv("FNOS_BUNDLED_PANSOU_URL", fnos_discovery.BUNDLED_URL)
    monkeypatch.setattr(companion, "_START_SECONDS", 0.05)
    state = dict(running=False, healthy=True, calls=[], disconnected=False)

    def respond(request):
        assert request.url.host == "pansou"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if request.url.port == 8889:
            assert request.method == "POST" and not request.content
            assert request.headers["x-cinema-control"] == "1"
            action = request.url.path
            assert action in ("/start", "/stop", "/status")
            if state["disconnected"]:
                raise OSError
            if action != "/status":
                state["calls"].append(action)
                state["running"] = action == "/start"
            return httpx2.Response(200, json={"running": state["running"]})
        assert request.url.port == 8888 and request.url.path == "/api/health"
        ok = state["running"] and state["healthy"]
        return httpx2.Response(200, json={"status": "ok" if ok else "unhealthy", "auth_enabled": False})

    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    return state


def queue():
    with connect(app.state.setup.database) as db:
        return [tuple(row) for row in db.execute("SELECT * FROM fn_jobs ORDER BY id")]


def test_off_by_default_control_is_admin_only_and_idempotent(wall, controller):
    info = wall.get(SEARCH).json()["companion"]
    assert not info["ready"] and not info["enabled"] and not controller["calls"]
    assert wall.post(ENABLE, headers={"Origin": "https://elsewhere.test"}, json={"revision": 0}).status_code == 403
    assert wall.post(ENABLE, json={"revision": 0, "command": "start"}).status_code == 422
    assert wall.post(SEARCH, json={"revision": 0, "bundled": True, "mode": "pansou"}).status_code == 409
    assert wall.post(PROBE, json={"revision": 0, "film": TARGET["id"]}).status_code == 409
    assert not controller["calls"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: wall.post(ENABLE, json={"revision": 0}).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    assert wall.post(ENABLE, json={"revision": 1}).json() == {"revision": 1}
    assert controller["calls"] == ["/start"] and wall.get(SEARCH).json()["companion"]["ready"]
    assert wall.post(PAUSE, json={"revision": 1}).json() == {"revision": 2, "stopped": True}
    assert not controller["running"] and fnos_discovery._pan(app.state.setup) == ("", "")
    wall.post("/api/admin/logout", json={}).raise_for_status()
    assert wall.post(ENABLE, json={"revision": 2}).status_code == 401


def test_existing_external_needs_confirmation_and_failed_start_keeps_everything(wall, controller):
    store = app.state.setup
    store.save({"FNOS_SEARCH_MODE": "pansou", "FNOS_PANSOU_URL": INDEX["url"],
                "FNOS_PANSOU_TOKEN": INDEX["token"]})
    subscribe(wall, TARGET)
    old = queue(), store.values.copy()
    assert wall.post(ENABLE, json={"revision": 1}).status_code == 409
    assert not controller["calls"] and (queue(), store.values) == old
    impact = wall.get(SEARCH).json()["companion"]["impact"]
    assert impact["pending"] == 1 and impact["external"]
    edit = dict(revision=1, confirm=impact)
    controller["healthy"] = False
    assert wall.post(ENABLE, json=edit).status_code == 503
    assert controller["calls"] == ["/start", "/stop"] and not controller["running"]
    assert (queue(), store.values) == old and store.revision == 1
    controller["healthy"] = True
    wall.post(ENABLE, json=edit).raise_for_status()
    assert fnos_discovery._pan(store) == (fnos_discovery.BUNDLED_URL, "")
    assert INDEX["token"] not in wall.get(SEARCH).text
    saved = queue()
    assert saved != old[0]
    wall.post(ENABLE, json={"revision": 2}).raise_for_status()
    assert queue() == saved


def test_probe_only_transmits_selected_title_and_distinguishes_source_errors(wall, monkeypatch):
    wall.post(ENABLE, json={"revision": 0}).raise_for_status()
    subscribe(wall, TARGET)
    before = queue()
    replies = [1, 0, None]

    async def search(card, url, token):
        assert card.title == TARGET["title"] and url == fnos_discovery.BUNDLED_URL and not token
        reply = replies.pop(0)
        if reply is None:
            raise TimeoutError
        return [offer(card, "4k")] if reply else []

    monkeypatch.setattr(fnos_sources, "search", search)
    assert wall.post(PROBE, json={"revision": 1, "film": "unknown"}).status_code == 422
    request = {"revision": 1, "film": TARGET["id"]}
    assert wall.post(PROBE, json=request).json() == {"count": 1}
    assert wall.post(PROBE, json=request).json() == {"count": 0}
    assert wall.post(PROBE, json=request).status_code == 503
    assert not replies and queue() == before and app.state.setup.revision == 1
    with connect(app.state.setup.database) as db:
        for table in ("fn_candidates", "fn_search_log", "fn_receive", "fn_operations"):
            assert not db.execute("SELECT * FROM " + table).fetchall()


def test_pause_discards_late_search_preserves_follows_and_stops_even_if_controller_lost(wall, controller, monkeypatch):
    wall.post(ENABLE, json={"revision": 0}).raise_for_status()
    jobs = app.state.jobs
    subscribe(wall, TARGET)
    row = jobs.claim()
    with connect(app.state.setup.database) as db:
        db.execute("""INSERT INTO fn_follows(id,library,film,target,mode,season,picks,episodes,next_run)
                      VALUES('f','wall','tv-1429',?,'all',0,'[]','[]',42)""",
                   (json.dumps(dict(id="tv-1429", kind="tv", title="追剧", year="2013")),))

    async def late(card, url, token):
        controller["disconnected"] = True
        assert wall.post(PAUSE, json={"revision": 1}).json() == {"revision": 2, "stopped": False}
        return [offer(card, "4k")]

    monkeypatch.setattr(fnos_sources, "search", late)
    asyncio.run(jobs.process(row))
    assert not jobs.claim() and jobs.mode == "manual"
    with connect(app.state.setup.database) as db:
        assert not db.execute("SELECT * FROM fn_candidates").fetchall()
        assert db.execute("SELECT next_run FROM fn_follows").fetchone()[0] == 42
    controller["disconnected"] = False
    assert wall.post(PAUSE, json={"revision": 2}).json()["stopped"]
    assert wall.post(ENABLE, json={"revision": 2}).status_code == 409
    assert not controller["running"] and companion._impact(jobs).follows == 1


@pytest.mark.parametrize("paused", [True, False])
def test_reconcile_restores_only_confirmed_choice_after_restart(wall, controller, paused):
    wall.post(ENABLE, json={"revision": 0}).raise_for_status()
    if paused:
        wall.post(PAUSE, json={"revision": 1}).raise_for_status()
    store = SetupStore(app.state.setup.database)
    controller["running"] = paused
    before = queue()

    async def restart():
        task = asyncio.create_task(companion.reconcile(store))
        try:
            async with asyncio.timeout(1):
                while controller["running"] == paused:
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(restart())
    assert queue() == before and store.revision == app.state.setup.revision
    assert controller["running"] is not paused


def test_private_control_ignores_late_replies_and_never_calls_http(monkeypatch, controller):
    import socket

    def serve():
        for verb, reply in ((b"status", b"0"), (b"start", b"1"), (b"stop", b"0")):
            data = parent.recv(64)
            assert len(data[:16]) == 16 and data[16:] == verb
            parent.send(b"x" * 16 + b"1")
            parent.send(data[:16] + reply)

    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    with parent, child, ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setenv("FNOS_CONTROL_FD", str(child.fileno()))
        parent.settimeout(2)
        task = executor.submit(serve)
        for action, ready in [("status", False), ("start", True), ("stop", False)]:
            assert asyncio.run(companion._control(action)) is ready
        task.result()
        assert not controller["calls"]
        assert fnos_discovery.conflicts_with_bundle("http://127.0.0.1:8888")
        assert not fnos_discovery.conflicts_with_bundle("https://my-search.test")
        assert not fnos_discovery.conflicts_with_bundle("http://pansou:8888")
        with pytest.raises(ValueError):
            companion._embedded("start --another")


def test_failed_private_controller_does_not_fall_back_to_network(monkeypatch, controller):
    monkeypatch.setenv("FNOS_CONTROL_FD", "missing")
    assert not asyncio.run(companion._stop())
    assert controller["calls"] == []


@pytest.mark.parametrize("restart", ["active", "disabled", "paused", "unavailable"])
def test_startup_grace_applies_only_to_queue_when_previously_enabled(monkeypatch, restart):
    from types import SimpleNamespace
    events = []
    settings = {"FNOS_SEARCH_MODE": "pansou", "FNOS_PANSOU_BUNDLED": "1"}
    if restart == "paused":
        settings["FNOS_PANSOU_PAUSED"] = "1"
    if restart == "disabled":
        settings.clear()

    async def health():
        events.append("health")
        return len(events) == 2

    async def run():
        events.append("jobs")

    monkeypatch.setattr(companion, "_healthy", health)
    monkeypatch.setattr(companion, "_START_SECONDS", 0.02 if restart == "unavailable" else 1)
    asyncio.run(companion.run_jobs(SimpleNamespace(store=SimpleNamespace(values=settings), run=run)))
    assert events == ["health"] * {"active": 2, "unavailable": 1}.get(restart, 0) + ["jobs"]
