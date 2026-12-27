"""Exercise the live adapters together against simulated HTTP services and real SQLite."""
import json
from dataclasses import replace
from urllib.parse import parse_qs

import httpx2
import pytest

from app import cinema, fnos_drive, fnos_jobs, fnos_live, providers
from app.fnos_main import app
from test_fnos_drive import DriveAPI, OTHER, SHARE, TARGET
from test_fnos_jobs import ADMIN, AUTH, BASE, CONFIG, EDIT, INDEX, SEARCH, admin, count, home, run, subscribe

MOVIE = dict(id="movie-817", title="测试电影", year="2020", kind="movie")
HOSTS = {"115": "115.com", "quark": "pan.quark.cn", "baidu": "pan.baidu.com"}
LIVE = dict(enabled=True, url="https://nas.test", token="stub-session", library="lib")
VIDEO = replace(TARGET, name="测试电影.2020.mkv", path="测试电影.2020.mkv")
TMDB_TOKEN = "stub-tmdb-access"


def configure(c, monkeypatch, drive, items):
    def tmdb(path, token):
        assert token == TMDB_TOKEN
        return [dict(id=817, title=MOVIE["title"], adult=False, release_date="2020-10-01")]

    def nas(req):
        assert req.method == "GET" and req.url.host == "nas.test"
        assert req.headers["X-Emby-Token"] == LIVE["token"] and "Cookie" not in req.headers
        if req.url.path == "/emby/Users/Me":
            data = {"Id": "family"}
        elif req.url.path == "/emby/Users/family/Views":
            data = {"Items": [{"Id": "lib", "Name": "家庭片库", "CollectionType": "movies"}]}
        else:
            assert req.url.path == "/emby/Users/family/Items" and req.url.params["ParentId"] == "lib"
            data = {"Items": items, "TotalRecordCount": len(items), "StartIndex": 0}
        return httpx2.Response(200, json=data)

    def pansou(req):
        assert req.method == "POST" and str(req.url) == INDEX["url"] + "/api/search"
        assert req.headers["Authorization"] == "Bearer " + INDEX["token"]
        assert "X-Emby-Token" not in req.headers and "Cookie" not in req.headers
        keyword = json.loads(req.content)["kw"]
        assert keyword in ("连接测试", MOVIE["title"])
        # Deliberately different from the drive's actual filename.
        candidate = {"url": f"https://{HOSTS[drive.key]}/s/{SHARE.share_id}", "password": SHARE.code,
                     "note": "测试电影 2020", "files": ["测试电影 2020 索引推荐.mp4"]}
        groups = {drive.key: [candidate]} if keyword == MOVIE["title"] else {}
        return httpx2.Response(200, json={"code": 0, "data": {"merged_by_type": groups}})

    monkeypatch.setattr(cinema, "_request", tmdb)
    monkeypatch.setattr(fnos_live, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(nas)))
    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(pansou)))
    monkeypatch.setattr(fnos_drive, "_client", drive.client)
    revision = c.get(CONFIG).json()["revision"]
    for url, edit in (
        (CONFIG, dict(EDIT, tmdb_enabled=True, tmdb_token=TMDB_TOKEN)),
        (SEARCH, INDEX),
        (ADMIN + "/live", LIVE),
        (ADMIN + "/drives", dict(drive=drive.key, enabled=True, destination=drive.account.destination,
                                 credential=drive.account.credential)),
    ):
        saved = c.post(url, json=dict(edit, revision=revision))
        assert saved.status_code == 200, saved.text
        assert not any(secret in saved.text for secret in (TMDB_TOKEN, INDEX["token"], LIVE["token"], "private-test"))
        revision = saved.json()["revision"]
    return revision


@pytest.mark.parametrize("provider", HOSTS)
@pytest.mark.parametrize("lost_reply", [False, True], ids=["acknowledged", "lost-reply"])
def test_single_file_waits_for_drive_and_library(admin, monkeypatch, provider, lost_reply, caplog):
    drive = DriveAPI(provider)
    drive.folders[""] = [replace(OTHER, name="测试电影.2019.mkv"), VIDEO]
    items = []
    revision = configure(admin, monkeypatch, drive, items)
    feed = admin.get("/api/cinema/trending").json()
    assert feed["source"] == "tmdb" and feed["items"][0]["id"] == MOVIE["id"]
    job = subscribe(admin, MOVIE)
    assert run()["status"] == "review" and not drive.requests
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    base = f"{ADMIN}/candidates/{candidate['id']}"
    assert admin.post(base + "/confirm", json={}).status_code == 409
    inspected = admin.post(base + "/inspect", json={"revision": revision})
    assert inspected.status_code == 200, inspected.text
    assert not inspected.json()["demo"] and not drive.writes
    selected, = inspected.json()["files"]
    assert selected["name"] == VIDEO.name and selected["size"] == VIDEO.size
    assert "id" not in selected and "private-" not in inspected.text
    body = dict(revision=revision, ticket=selected["ticket"], authorized=True)
    assert admin.post(base + "/save", json=dict(body, authorized=False)).status_code == 422
    assert admin.post(base + "/save", json=dict(body, ticket="0" * 32)).status_code == 409
    for _ in range(2):
        result = admin.post(base + "/save", json=body)
        assert result.status_code == 202 and result.json() == {"ok": True}
    assert not drive.writes
    if lost_reply:
        drive.failed_response = httpx2.ReadTimeout("private-test")
    assert run()["status"] == "verifying"
    pending = admin.get(BASE + "/" + job)
    assert pending.json()["status"] == "verifying"
    write, = drive.writes
    if provider == "quark":
        assert json.loads(write.content)["fid_list"] == [VIDEO.id]
    elif provider == "115":
        assert parse_qs(write.content.decode())["file_id"] == [VIDEO.id]
    else:
        assert parse_qs(write.content.decode())["fsidlist"] == ["[" + VIDEO.id + "]"]

    def check():
        admin.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
        return run()["status"]

    def wall():
        response = admin.post("/api/cinema/fnos/availability", json={"targets": [MOVIE]})
        response.raise_for_status()
        assert response.json()["mode"] == "live"
        return response.json()

    # Discard all in-memory tickets. Recheck solely from durable state.
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    assert admin.post(base + "/save", json=body).status_code == 202
    assert check() == "verifying"
    drive.destination = [replace(VIDEO, id="55")]
    assert check() == "submitted" and count() == 0
    missing = wall()
    assert missing["results"][0]["status"] == "missing" and "home_url" not in missing
    items.append({"Id": "private-media", "Name": MOVIE["title"], "Type": "Movie", "ParentId": "lib",
                  "PlayAccess": "Full", "ProductionYear": 2020, "ProviderIds": {"Tmdb": "817"}})
    assert check() == "ready" and not app.state.jobs.claim()
    assert len(drive.writes) == 1 and count() == 0

    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.post(base + "/save", json=body, auth=AUTH).status_code == 401
    family = admin.get(BASE, auth=AUTH)
    assert family.json()["items"][0]["status"] == "ready"
    entry = admin.post("/api/cinema/fnos/availability", json={"targets": [MOVIE]}, auth=AUTH)
    assert entry.json()["results"][0]["status"] == "present" and entry.json()["home_url"] == LIVE["url"] + "/v/"
    for secret in (SHARE.code, SHARE.share_id, TMDB_TOKEN, INDEX["token"], LIVE["token"],
                   "private-media", "private-test", "private-token", VIDEO.name):
        assert secret not in pending.text + family.text + entry.text + caplog.text
        assert secret.encode() not in app.state.setup.database.read_bytes()
