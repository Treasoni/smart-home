"""The real admin API, workers and SQLite store. All network replies are simulated."""
import json
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from app import fnos_acquire, fnos_drive, fnos_jobs, fnos_sites, fnos_sources, providers
from app.fnos_main import app
from app.setup_store import SetupStore
from test_fnos_jobs import (
    ADMIN, AUTH, BASE, CREDENTIALS, INDEX, MOVIE, NEXT, SEARCH, SHARE,
    admin, count, home, run, subscribe,
)
from test_fnos_pipeline import DriveAPI, HOSTS, MOVIE as LIVE_MOVIE, SHARE as LIVE_SHARE, VIDEO, configure

S = ADMIN + "/sources/"
SITE = "https://catalog.example.org/search"
PROBE = dict(url=SITE, title=MOVIE["title"], name="家庭索引")
AI = dict(enabled=True, url="https://model.example.org/v1/chat/completions", model="example", key="private-ai-credential")


def payload(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


def source(title=MOVIE["title"], drive="quark", suffix="fixture42", **changes):
    return {"title": title, "url": f"https://{HOSTS[drive]}/s/{suffix}", "files": [title + " 2025.mkv"]} | changes


def edit(c, path, **data):
    version = c.get(SEARCH).json()["revision"]
    response = c.post(S + path, json=dict(data, revision=version))
    response.raise_for_status()
    return response.json()


def enable(c, **changes):
    preview = edit(c, "test", **(PROBE | changes))
    return edit(c, "enable", ticket=preview["ticket"])


def primary(monkeypatch, client, rows):
    def respond(req):
        body = json.loads(req.content)
        assert req.headers["Authorization"] == "Bearer " + INDEX["token"]
        group = [] if body["kw"] == "连接测试" else rows
        return httpx2.Response(200, json={"merged_by_type": {"quark": group}})
    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    client.post(SEARCH, json=INDEX).raise_for_status()


def retry(client, job):
    client.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
    return run()["status"]


@pytest.fixture
def fixture(monkeypatch):
    calls = []

    async def fetch(url, **kwargs):
        assert not kwargs
        calls.append(url)
        return payload([source(password=SHARE["code"])])

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    return calls


def test_probe_requires_admin_positive_preview_current_session_and_revision(admin, fixture):
    call = dict(PROBE, revision=1)
    assert admin.post(SEARCH, json={"revision": 1, "mode": "sites"}).status_code == 409
    for invalid in [dict(title="不存在"), dict(url="https://127.0.0.1/"), dict(parameter="q&here"),
                    dict(url="http://example.org"), dict(kind="plugin", plugin="invalid")]:
        assert admin.post(S + "test", json=call | invalid).status_code == 422
    response = admin.post(S + "test", json=call)
    assert response.status_code == 200 and SHARE["url"] not in response.text and SHARE["code"] not in response.text
    preview = response.json()
    assert not preview["source"]["enabled"] and preview["source"]["kind"] == "json" and preview["count"] == 1
    assert admin.get(SEARCH).json()["discovery"]["sources"] == []
    confirm = dict(revision=1, ticket=preview["ticket"])
    assert admin.post(S + "enable", json=confirm | {"url": SITE}).status_code == 422
    admin.post("/api/admin/logout", json={}).raise_for_status()
    for path in ("test", "enable", "discover", "change", "ai", "ai/test"):
        assert admin.post(S + path, auth=AUTH, json=confirm).status_code == 401
    admin.post("/api/admin/login", json=CREDENTIALS).raise_for_status()
    assert admin.post(S + "enable", json=confirm).status_code == 409
    another = edit(admin, "test", **PROBE)
    confirm["ticket"] = another["ticket"]
    config = admin.post(S + "enable", json=confirm).json()
    assert config["discovery"]["sources"][0]["enabled"]
    assert admin.post(S + "enable", json=confirm).status_code == 409
    assert admin.post(S + "enable", json=dict(confirm, revision=2)).status_code == 409
    assert SITE.encode() not in app.state.setup.database.read_bytes()


@pytest.mark.parametrize("mode", ["demo", "manual", "sites"])
def test_web_only_opt_in_restart_and_disable(admin, fixture, mode):
    entry, = enable(admin)["discovery"]["sources"]
    admin.post(SEARCH, json=dict(revision=2, mode=mode)).raise_for_status()
    fixture.clear()
    store = SetupStore(app.state.setup.database)
    assert store.values == app.state.setup.values
    job = subscribe(admin)
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    status = run()["status"]
    if mode == "sites":
        assert status == "review" and len(fixture) == 1
        assert all(s not in admin.get(BASE).text for s in ("家庭索引", "trace", SHARE["url"], SHARE["code"]))
        assert admin.get(SEARCH).json()["items"][0]["trace"] == ["家庭索引 · 1 条待核对"]
    else:
        assert status == "waiting" and not fixture
    fixture.clear()
    state = edit(admin, "change", action="disable", id=entry["id"])
    assert not state["items"][0]["candidates"]
    assert run()["status"] == "waiting" and not fixture
    assert admin.post(S + "change", json=dict(revision=4, action="enable", id=entry["id"])).status_code == 422
    replaced = enable(admin)["discovery"]["sources"]
    assert len(replaced) == 1 and replaced[0]["id"] == entry["id"]
    assert not edit(admin, "change", action="remove", id=entry["id"])["discovery"]["sources"]
    assert admin.get(BASE + "/" + job).status_code == 200


@pytest.mark.parametrize("case", ["exact", "empty", "expired", "trailer", "year", "weak", "wrong_episode"])
def test_authorized_sample_matrix(admin, monkeypatch, case):
    target = NEXT if case == "wrong_episode" else MOVIE
    title = target["title"]
    full = title + " " + target["year"] + (" S02E13" if target == NEXT else "")
    good = {"url": SHARE["url"], "note": full, "files": [full + ".mkv"]}
    change = {"expired": {"expired": True, "url": SHARE["url"] + "expired"}, "trailer": {"note": full + " 预告", "files": []},
              "year": {"note": title + " 2022"}, "weak": {"files": []},
              "wrong_episode": {"note": title + " S01E13", "files": [title + " S01E13.mkv"]}}
    primary(monkeypatch, admin, [] if case == "empty" else [good | change.get(case, {})])
    calls = []

    async def query(url):
        calls.append(url)
        assert parse_qs(urlsplit(url).query) == {"q": [title]}
        return payload([good, good | {"url": good["url"] + "?tracking=1"}])

    monkeypatch.setattr(fnos_sites, "fetch", query)
    enable(admin, title=title)
    calls.clear()
    subscribe(admin, target)
    assert run()["status"] == "review" and not count()
    item = admin.get(SEARCH).json()["items"][0]
    first, = item["candidates"]
    assert first["files"] == good["files"]
    assert len(calls) == (0 if case == "exact" else 1)
    assert first["source"] == ("PanSou" if case == "exact" else "家庭索引")
    assert not first["recommendation"]


def test_plugin_uses_only_tested_pansou_and_invalidates_on_change(admin, monkeypatch):
    seen = []

    def pan(request):
        data = json.loads(request.content)
        seen.append((request.url.host, data))
        rows = [{"note": SHARE["label"], "url": SHARE["url"]}] if "plugins" in data else []
        return httpx2.Response(200, json={"merged_by_type": {"quark": rows}})

    monkeypatch.setattr(providers, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(pan)))
    admin.post(SEARCH, json=INDEX).raise_for_status()
    enable(admin, kind="plugin", plugin="test_pan", url="")
    subscribe(admin)
    assert run()["status"] == "review"
    initial, probe, merged, fallback = seen
    assert "plugins" not in initial[1] and "plugins" not in merged[1]
    assert probe == fallback and probe[1]["src"] == "plugin" and probe[1]["plugins"] == ["test_pan"]
    updated = admin.post(SEARCH, json=dict(INDEX, url="https://other.test", token="", revision=3)).json()
    assert not updated["discovery"]["sources"][0]["enabled"] and not updated["items"][0]["candidates"]
    assert run()["status"] == "waiting" and "plugins" not in seen[-1][1]


def test_catalog_opt_in_limited_tests_and_individual_confirmation(admin, monkeypatch):
    calls = []
    catalog = "https://catalog.example.org/approved.json"

    async def fetch(url):
        calls.append(url)
        if url == catalog:
            return payload({"sources": [dict(url=f"https://s{i}.example.org/", parameter="kw") for i in range(5)]})
        if url.startswith("https://s1."):
            raise TimeoutError
        return f'<li>{MOVIE["title"]} 2025 <a href="{SHARE["url"]}">查看</a></li>'.encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert len(edit(admin, "discover", catalog=catalog)["suggestions"]) == 5 and calls == [catalog]
    result = edit(admin, "discover", catalog=catalog, title=MOVIE["title"], auto_test=True)["suggestions"]
    assert len(calls) == 5 and "超时" in result[1]["error"] and "preview" not in result[3]
    assert result[0]["preview"]["source"]["kind"] == "html"
    assert not admin.get(SEARCH).json()["discovery"]["sources"]
    enabled, = edit(admin, "enable", ticket=result[0]["preview"]["ticket"])["discovery"]["sources"]
    assert enabled["name"] == "s0.example.org" and enabled["parameter"] == "kw"
    assert admin.post(S + "enable", json=dict(revision=2, ticket=result[2]["preview"]["ticket"])).status_code == 409


def test_model_probe_is_private_does_not_save_and_settings_keep_existing_offers(admin, monkeypatch):
    primary(monkeypatch, admin, [{"url": SHARE["url"], "note": SHARE["label"], "files": SHARE["files"]}])
    subscribe(admin)
    assert run()["status"] == "review"
    before = admin.get(SEARCH).json()
    assert before["items"][0]["candidates"]
    requests = []

    async def fetch(url, *, payload, token):
        assert (url, token, payload["model"]) == (AI["url"], AI["key"], AI["model"])
        requests.append(payload["messages"])
        return b'{"choices":[{"message":{"content":"{\\"index\\":0}"}}]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert edit(admin, "ai/test", **AI) == {"ok": True}
    assert before == admin.get(SEARCH).json()
    assert len(requests) == 1
    saved = edit(admin, "ai", **AI)
    assert saved["items"] == before["items"] and len(requests) == 1
    assert saved["discovery"]["ai"] == {"url": AI["url"], "model": AI["model"], "has_key": True}
    assert edit(admin, "ai/test", **(AI | {"key": ""})) == {"ok": True}
    assert len(requests) == 2 and requests[0] == requests[1]
    for secret in (AI["key"], SHARE["url"], SHARE["code"], MOVIE["title"], INDEX["token"]):
        assert secret not in json.dumps(requests, ensure_ascii=False)
    version = saved["revision"]
    for invalid in ({"key": "", "url": "https://changed.example.org/"}, {"enabled": False},
                    {"url": "https://127.0.0.1/"}, {"model": AI["key"]}, {"key": AI["key"] * 500}):
        response = admin.post(S + "ai/test", json=dict(AI, revision=version) | invalid)
        assert response.status_code == 422 and AI["key"] not in response.text
    assert admin.post(S + "ai/test", json=dict(AI, revision=version - 1)).status_code == 409
    assert edit(admin, "ai", enabled=False)["items"] == before["items"] and len(requests) == 2
    assert AI["key"] not in admin.get(SEARCH).text and AI["key"].encode() not in app.state.setup.database.read_bytes()


@pytest.mark.parametrize("reply, expected", [
    (TimeoutError(AI["key"]), "超时"), (ValueError(AI["key"]), "拒绝请求"),
    (AI["key"].encode(), "格式不兼容"), (payload({"choices": [{"message": {"content": '{"index":false}'}}]}), "格式不兼容"),
])
def test_model_probe_sanitizes_remote_failures(admin, monkeypatch, reply, expected):
    async def fetch(*args, **kwargs):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    response = admin.post(S + "ai/test", json=dict(AI, revision=1))
    assert response.status_code == 422 and expected in response.text and AI["key"] not in response.text
    assert admin.get(SEARCH).json()["revision"] == 1


def test_model_probe_rejects_concurrent_configuration_edit(admin, monkeypatch):
    async def fetch(*args, **kwargs):
        app.state.setup.save({"FNOS_PLAYER": "none"})
        return payload({"choices": [{"message": {"content": '{"index":0}'}}]})

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert admin.post(S + "ai/test", json=dict(AI, revision=1)).status_code == 409
    assert not admin.get(SEARCH).json()["discovery"]["ai"]["has_key"]


def test_slow_primary_dedupe_ranking_and_optional_ai_safety(admin, monkeypatch):
    primary(monkeypatch, admin, [])
    error = False
    chats = []

    async def fail(*args, **kwargs):
        raise TimeoutError(INDEX["token"])

    async def fetch(url, *, payload=None, token=""):
        if payload:
            assert AI["url"] == url and token == AI["key"]
            chats.append(payload)
            if error:
                return b"bad model"
            return json.dumps({"choices": [{"message": {"content": '{"index":1}'}}]}).encode()
        assert not token
        if "backup" in url and error:
            raise ValueError("private network details")
        return json.dumps([source(), source(suffix="second", password=SHARE["code"])]).encode()

    monkeypatch.setattr(fnos_sources, "search", fail)
    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    enable(admin)
    enable(admin, name="备用", url="https://backup.example.org/")
    saved = edit(admin, "ai", **AI)
    assert saved["discovery"]["ai"]["has_key"] and AI["key"] not in json.dumps(saved)
    invalid = dict(AI, revision=5, url="https://changed.example.org", key="")
    assert admin.post(S + "ai", json=invalid).status_code == 422
    job = subscribe(admin)
    assert run()["status"] == "review" and len(chats) == 1
    item, = admin.get(SEARCH).json()["items"]
    assert "超时" in item["trace"][0] and len(item["candidates"]) == 2
    assert item["candidates"][0]["url"].endswith("second") and item["candidates"][0]["recommendation"]
    for secret in (AI["key"], SHARE["code"], SHARE["url"], MOVIE["title"], INDEX["token"], SITE):
        assert secret not in json.dumps(chats, ensure_ascii=False)
    error = True
    assert retry(admin, job) == "review"
    review = admin.get(SEARCH).json()["items"][0]
    assert all(not c["recommendation"] for c in review["candidates"])
    assert "按规则排序" in review["trace"][-1] and "解析失败" in review["trace"][-2]
    assert not count() and AI["key"].encode() not in app.state.setup.database.read_bytes()
    assert not edit(admin, "ai", enabled=False)["discovery"]["ai"]["has_key"]


def test_provider_revocation_requeues_and_skips_same_share_after_restart(admin, fixture, monkeypatch):
    primary(monkeypatch, admin, [{"url": "https://pan.quark.cn/s/privateRevoked", "note": SHARE["label"],
                                  "files": SHARE["files"]}])
    enable(admin)
    fixture.clear()
    subscribe(admin)
    assert run()["status"] == "review" and not fixture
    c, = admin.get(SEARCH).json()["items"][0]["candidates"]

    async def expired(*args):
        raise fnos_acquire.ExpiredShare()

    monkeypatch.setattr(fnos_acquire, "inspect", expired)
    assert admin.post(ADMIN + "/candidates/" + c["id"] + "/inspect", json={"revision": 3}).status_code == 422
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    assert run()["status"] == "review" and len(fixture) == 1
    replacement, = admin.get(SEARCH).json()["items"][0]["candidates"]
    assert replacement["url"] == SHARE["url"]
    assert b"privateRevoked" not in app.state.setup.database.read_bytes()


@pytest.mark.parametrize("provider", HOSTS)
def test_fallback_to_drive_and_verified_library(admin, monkeypatch, provider):
    drive = DriveAPI(provider)
    drive.folders[""] = [VIDEO]
    library = []
    configure(admin, monkeypatch, drive, library)

    async def empty(*args, **kwargs):
        return []

    async def fetch(url):
        return payload([source(LIVE_MOVIE["title"], provider, LIVE_SHARE.share_id,
                               files=[VIDEO.name], password=LIVE_SHARE.code)])

    monkeypatch.setattr(fnos_sources, "search", empty)
    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    version = enable(admin, title=LIVE_MOVIE["title"])["revision"]
    admin.get("/api/cinema/trending").raise_for_status()
    job = subscribe(admin, LIVE_MOVIE)
    assert run()["status"] == "review" and not drive.requests
    found, = admin.get(SEARCH).json()["items"][0]["candidates"]
    assert found["source"] == "家庭索引" and found["drive"] == provider
    base = f"{ADMIN}/candidates/{found['id']}"
    checked = admin.post(base + "/inspect", json=dict(revision=version)).json()
    assert not drive.writes
    ticket = checked["files"][0]["ticket"]
    admin.post(base + "/save", json=dict(ticket=ticket, authorized=True, revision=version)).raise_for_status()
    assert run()["status"] == "verifying" and len(drive.writes) == 1
    drive.destination = [replace(VIDEO, id="55")]
    assert retry(admin, job) == "submitted"
    library.append({"Id": "sample", "Name": LIVE_MOVIE["title"], "Type": "Movie", "ParentId": "lib",
                    "PlayAccess": "Full", "ProductionYear": 2020, "ProviderIds": {"Tmdb": "817"}})
    assert retry(admin, job) == "ready" and len(drive.writes) == 1


def test_mixed_sources_never_reintroduce_a_revoked_share(admin, monkeypatch, fixture):
    primary(monkeypatch, admin, [{"url": SHARE["url"], "note": SHARE["label"], "expired": True}])
    enable(admin)
    subscribe(admin)
    assert run()["status"] == "waiting"
    item, = admin.get(SEARCH).json()["items"]
    assert not item["candidates"] and "已排除" in item["trace"][-1]


@pytest.mark.parametrize("error", ["expired", "wrong", "network"])
def test_provider_result_overrides_index_claims_without_writes(admin, monkeypatch, error):
    drive = DriveAPI("quark")
    configure(admin, monkeypatch, drive, [])

    async def fetch(url):
        return payload([source(LIVE_MOVIE["title"], suffix="better", files=[VIDEO.name])])

    async def inspect(*args):
        if error == "wrong":
            return [replace(VIDEO, name="测试电影.2008.mkv", path="测试电影.2008.mkv")]
        raise fnos_drive.DriveError(error)

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    monkeypatch.setattr(fnos_drive, "inspect", inspect)
    version = enable(admin, title=LIVE_MOVIE["title"])["revision"]
    admin.get("/api/cinema/trending").raise_for_status()
    job = subscribe(admin, LIVE_MOVIE)
    assert run()["status"] == "review"
    found, = admin.get(SEARCH).json()["items"][0]["candidates"]
    assert found["source"] == "PanSou"
    path = ADMIN + "/candidates/" + found["id"] + "/inspect"
    assert admin.post(path, json={"revision": version}).status_code == 422
    if error == "network":
        assert not app.state.jobs.claim() and retry(admin, job) == "review"
    else:
        assert run()["status"] == "review"
    results = admin.get(SEARCH).json()["items"][0]["candidates"]
    assert results[0]["source"] == ("PanSou" if error == "network" else "家庭索引")
    assert {c["source"] for c in results} == {
        "network": {"PanSou"}, "wrong": {"PanSou", "家庭索引"}, "expired": {"家庭索引"}
    }[error]
    assert not drive.writes
