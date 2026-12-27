"""No network. Exercise the administrator workflow and WebDAV requests together."""
import json

import pytest

from app import fnos_cloud as cloud, fnos_cloud_files as files, fnos_discovery
from app.database import connect
from app.fnos_main import app
from test_fnos_cloud_files import CONFIG, INBOX, LIBRARY, server
from test_fnos_jobs import ADMIN, BASE, CREDENTIALS, home, subscribe
from test_fnos_quality import MOVIE_CARD, TARGET, wall

CLOUD = ADMIN + "/cloud"
VIDEO = files.Remote("盗梦空间.2010.2160P.mkv", 98765, '"private-tag"')
FOLDER = "盗梦空间 (2010) {tmdb-27205}"
DEST = f"Movies/{FOLDER}/{FOLDER}.mkv"


def configure(client, drive="115"):
    revision = client.get(CLOUD).json()["revision"]
    r = client.post(CLOUD, json=dict(CONFIG, drive=drive, revision=revision, enabled=True))
    r.raise_for_status()
    assert CONFIG["password"] not in r.text
    assert r.json()["drives"] == client.get(CLOUD).json()["drives"]
    return {"revision": r.json()["revision"], "drive": drive}


@pytest.mark.parametrize("drive", ["115", "quark", "baidu"])
def test_real_dav_contract_copy_once_no_implicit_writes(wall, server, monkeypatch, drive):
    import test_fnos_cloud_files as fixture
    src = INBOX + "/" + VIDEO.name
    dst = LIBRARY + "/" + DEST
    monkeypatch.setattr(fixture, "SRC", src)
    monkeypatch.setattr(fixture, "DST", dst)
    monkeypatch.setattr(fixture, "SOURCE", VIDEO)
    server.files[src] = VIDEO
    server.saved = VIDEO
    job = subscribe(wall, TARGET)
    base = configure(wall, drive)
    assert not server.calls
    response = wall.post(CLOUD + "/preview", json=base)
    response.raise_for_status()
    plan, = response.json()["plans"]
    assert plan["source"] == "待整理/" + VIDEO.name and plan["target"] == "影视库/" + DEST
    assert all(r.method == "PROPFIND" for r in server.calls)
    assert VIDEO.etag.strip('"') not in response.text and not plan["ai"]
    body = dict(base, ticket=plan["ticket"])
    for change, status in [({"target": "../something"}, 422), ({"revision": 0}, 409),
                           ({"drive": "115" if drive != "115" else "baidu"}, 409)]:
        assert wall.post(CLOUD + "/copy", json=body | change).status_code == status
    assert wall.post(CLOUD + "/copy", json=body, headers={"origin": "https://other.test"}).status_code == 403
    assert wall.post(CLOUD + "/copy", json=body).status_code == 200
    assert wall.post(CLOUD + "/copy", json=body).status_code == 409
    assert [r.method for r in server.calls if r.method != "PROPFIND"] == ["MKCOL", "MKCOL", "COPY"]
    assert server.files[dst] == server.files[src] == VIDEO
    assert all(r.method in ("COPY", "MKCOL", "PROPFIND") for r in server.calls)
    assert CONFIG["password"].encode() not in app.state.setup.database.read_bytes()
    family = wall.get(BASE).text
    assert VIDEO.name not in family and plan["ticket"] not in family
    assert wall.get(f"{BASE}/{job}").json()["status"] == "queued"
    second, = wall.post(CLOUD + "/preview", json=base).json()["plans"]
    assert wall.post(CLOUD + "/copy", json=dict(base, ticket=second["ticket"])).status_code == 422
    assert len([r for r in server.calls if r.method == "COPY"]) == 1


def test_cloud_auth_clear_and_changed_endpoint_never_reuses_secret(wall, server):
    base = configure(wall)
    for change in [{"user": "new"}, {"url": "https://other.example/dav/inbox"}]:
        edit = CONFIG | base | {"enabled": True, "password": ""} | change
        assert wall.post(CLOUD, json=edit).status_code == 422
    assert wall.post(CLOUD + "/preview", json=dict(base, use_ai=True)).status_code == 422
    cleared = wall.post(CLOUD, json=dict(base, enabled=False)).json()
    assert not any(d["configured"] for d in cleared["drives"])
    assert wall.post(CLOUD + "/preview", json={**base, "revision": cleared["revision"]}).status_code == 409
    assert not server.calls
    wall.cookies.clear()
    assert wall.get(CLOUD).status_code == 401
    assert wall.post(CLOUD + "/preview", json=base).status_code == 401


def test_plans_only_allow_unambiguous_matching_files_and_single_episodes(wall):
    job = subscribe(wall, TARGET)
    entries = [VIDEO] + [files.Remote(s + ".mkv", 99, '"e"') for s in (
        "盗梦空间 2010 1080p", "盗梦空间 2010 4K 预告片", "盗梦空间 2010 4K tmdb-123",
        "盗梦空间 2011 4K", "盗梦空间 2010 S01E01 4K", "其他电影 2010 4K",
    )]
    plan, = cloud._plans(app.state.jobs, entries)
    assert plan.job == job and plan.source == VIDEO
    with connect(app.state.setup.database) as db:
        card = dict(id="tv-42", kind="tv", title="测试连续剧", year="2024", season=2, episode=3)
        db.execute("UPDATE fn_jobs SET film=?,target=? WHERE id=?", (card["id"], json.dumps(card), job))
    ep, = cloud._plans(app.state.jobs, [files.Remote("测试连续剧.2024.S02E0" + n + ".mp4", 22, '"v"') for n in "34"])
    assert ep.target[-2] == "Season 02" and ep.target[-1].endswith("S02E03.mp4")


def test_model_can_only_rank_anonymous_choices_and_cannot_authorize(wall, monkeypatch):
    job = subscribe(wall, MOVIE_CARD)
    lower = files.Remote("盗梦空间 2010 1080p.mp4", 901, '"private-two"')
    calls = []

    async def listing(config):
        return [VIDEO, lower]

    async def rank(config, prompt, data):
        assert "cloud-media-review" in prompt
        calls.append(data)
        return reply

    monkeypatch.setattr(files, "listing", listing)
    monkeypatch.setattr(cloud.fnos_advisor, "_chat", rank)
    app.state.setup.save({fnos_discovery.AI: json.dumps({"url": "https://example.test", "model": "test", "key": "demo"})})
    base = configure(wall)
    assert wall.post(CLOUD + "/preview", json=base).json()["plans"][0]["source"].endswith(VIDEO.name)
    assert not calls
    for reply in ({"order": [True, 0]}, {"order": [0, 0]}, {"order": [1, 0], "target": "unsafe"}, {"order": [0, 3]}):
        assert wall.post(CLOUD + "/preview", json=dict(base, use_ai=True)).status_code == 422
    reply = {"order": [1, 0]}
    result = wall.post(CLOUD + "/preview", json=dict(base, use_ai=True)).json()
    plan, = result["plans"]
    assert result["skipped"] == 1 and plan["source"].endswith(lower.name) and plan["ai"]
    assert calls[-1] == [{"index": 0, "group": 0, "quality": "4k", "format": ".mkv"},
                         {"index": 1, "group": 0, "quality": "1080p", "format": ".mp4"}]
    wall.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    assert wall.post(CLOUD + "/copy", json=dict(base, ticket=plan["ticket"])).status_code == 409


def test_confirmation_bound_to_session_and_expiry(wall, monkeypatch):
    async def listing(config):
        return [VIDEO]

    monkeypatch.setattr(files, "listing", listing)
    subscribe(wall, TARGET)
    base = configure(wall)
    plan, = wall.post(CLOUD + "/preview", json=base).json()["plans"]
    ticket = plan["ticket"]
    wall.cookies.clear()
    wall.post("/api/admin/login", json=CREDENTIALS).raise_for_status()
    assert wall.post(CLOUD + "/copy", json=dict(base, ticket=ticket)).status_code == 409
    plan, = wall.post(CLOUD + "/preview", json=base).json()["plans"]
    ticket = plan["ticket"]
    tickets = app.state.cloud_plans.entries
    tickets[ticket] = (0, *tickets[ticket][1:])
    assert wall.post(CLOUD + "/copy", json=dict(base, ticket=ticket)).status_code == 409
