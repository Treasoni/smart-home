"""Admin review desk. Isolated SQLite, fake drives, TMDB and model, no external services."""
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx2
import pytest

from app import fnos_advisor, fnos_drive, fnos_schedule, fnos_skill_quark, fnos_skill_worker
from app.database import connect
from app.fnos_main import app
from app.fnos_skill_types import Entry
from test_fnos_drive_library import preview
from test_fnos_jobs import ADMIN, AUTH, BASE, admin, home, run, subscribe
from test_fnos_library import add, media, run as scan
from test_fnos_quality import TARGET, wall
from test_fnos_receive import FILE, SECRET, enable, pan, pause_receiver, portal, tick
from test_fnos_review import review
from test_fnos_skills import native

DESK = ADMIN + "/desk"


def get(wall, suffix=""):
    response = wall.get(DESK + suffix)
    return response.raise_for_status().json()


def mode(wall, value, **changes):
    body = dict(mode=value, revision=get(wall)["revision"], confirmed=True)
    return wall.post(DESK + "/mode", json=body | changes)


def edit(wall, job, action, value="", **changes):
    data = get(wall, "/" + job)
    body = dict(action=action, value=value, revision=data["revision"], generation=data["generation"], confirmed=True)
    return wall.post(f"{DESK}/{job}", json=body | changes)


def received(wall, monkeypatch, target=TARGET):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, target)
    assert run()["status"] == "review"
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)
    return lib, job


def candidate(wall, job):
    response = wall.post(f"{BASE}/{job}/resources", json={}).raise_for_status()
    assert response.json()["review_count"] == 1
    item, = review(wall, job).raise_for_status().json()["items"]
    assert item["can_save"]
    return item


def test_desk_only_for_independent_library_admin(admin):
    assert admin.get(DESK).status_code == 409


def test_family_has_no_desk_or_private_aliases(wall):
    app.state.setup.save({"FNOS_PASSWORD": AUTH[1]})
    job = subscribe(wall, TARGET)
    edit(wall, job, "alias", "私有别名").raise_for_status()
    old = get(wall, "/" + job)
    wall.post("/api/admin/logout", json={}).raise_for_status()
    assert "私有别名" not in wall.get(f"{BASE}/{job}", auth=AUTH).raise_for_status().text
    for path in ("", "/stock", "/" + job):
        assert wall.get(DESK + path, auth=AUTH).status_code == 401
    body = dict(confirmed=True, revision=old["revision"])
    assert wall.post(f"{DESK}/mode", json=dict(body, mode="auto"), auth=AUTH).status_code == 401
    payload = dict(body, action="alias", value="别名", generation=old["generation"])
    assert wall.post(f"{DESK}/{job}", json=payload, auth=AUTH).status_code == 401
    stock = dict(body, item="f" * 32, grade="4k")
    assert wall.post(f"{DESK}/stock", json=stock, auth=AUTH).status_code == 401


def test_modes_confirmation_version_and_receiver_lease(wall, monkeypatch):
    lib, job = received(wall, monkeypatch)
    initial = get(wall)
    assert initial["mode"] == "smart"
    assert mode(wall, "auto", confirmed=False).status_code == 422
    cautious = mode(wall, "cautious").raise_for_status().json()
    assert cautious["mode"] == "cautious" and cautious["revision"] > initial["revision"]
    assert mode(wall, "auto", revision=initial["revision"]).status_code == 409
    assert not tick(True) and not lib.writes
    assert mode(wall, "smart").raise_for_status().json()["mode"] == "smart"
    assert app.state.receiver._claim()["id"] == job
    assert mode(wall, "cautious").status_code == 409
    assert edit(wall, job, "retry").status_code == 409


def test_cautious_subscription_never_acquires_automatic_grant(wall, monkeypatch):
    mode(wall, "cautious").raise_for_status()
    lib, job = received(wall, monkeypatch)
    assert not tick(True)
    mode(wall, "auto").raise_for_status()
    assert not tick(True) and not lib.writes
    item = candidate(wall, job)
    review(wall, job, "save", ticket=item["ticket"], confirmed=True).raise_for_status()
    assert tick(True) and len(lib.writes) == 1


@pytest.mark.parametrize("identical", [True, False])
def test_auto_resolves_only_identical_copies_and_keeps_checking_in_cautious_mode(wall, monkeypatch, identical):
    lib, job = received(wall, monkeypatch)
    first = replace(FILE, digest="a" * 40)
    second = replace(FILE, id="2", name="盗梦空间.2010.4k.mkv", digest=("a" if identical else "b") * 40,
                     subtitles=("盗梦空间.2010.4k.zh.srt",))
    lib.files = [first, second]
    assert tick() and not lib.writes
    mode(wall, "auto").raise_for_status()
    assert tick(True)
    if not identical:
        assert not lib.writes and app.state.jobs.get(job)["status"] == "review"
        return
    assert [f for _, _, f in lib.writes] == [second]
    mode(wall, "cautious").raise_for_status()
    assert tick(True) and app.state.jobs.get(job)["status"] == "cloud_saved"


def test_alias_consent_encryption_retry_forget_and_stale_state(wall, monkeypatch):
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    assert run()["status"] == "review"
    before = get(wall, "/" + job)
    assert before["ratings"][0]["quality"] == "4k"
    for bad in ("盗梦空间", "https://example.test", "inception.mp4"):
        assert edit(wall, job, "alias", bad).status_code == 422
    assert edit(wall, job, "alias", "Inception", confirmed=False).status_code == 422
    edit(wall, job, "alias", " Inception ").raise_for_status()
    after = get(wall, "/" + job)
    name, = after["aliases"]
    assert name["name"] == "Inception" and after["generation"] > before["generation"]
    assert edit(wall, job, "alias", "INCEPTION").status_code == 422
    assert edit(wall, job, "retry", generation=before["generation"]).status_code == 409
    with connect(app.state.setup.database) as db:
        assert b"Inception" not in db.execute("SELECT info FROM fn_aliases").fetchone()[0]
    edit(wall, job, "forget", name["id"]).raise_for_status()
    assert not get(wall, "/" + job)["aliases"]
    assert edit(wall, job, "forget", name["id"]).status_code == 409
    assert run()["status"] == "review"
    edit(wall, job, "retry").raise_for_status()
    assert app.state.jobs.get(job)["status"] == "queued"
    assert any(e["kind"] == "alias" for e in get(wall, "/" + job)["events"])
    summary = get(wall)["history"]
    assert any(e["id"] == job and e["title"] == TARGET["title"] for e in summary)
    for secret in ["Inception", "xT9R", "1offline", "https://"]:
        assert secret not in str(summary)


def test_suggestions_use_minimal_input_require_consent_and_recheck_generation(wall, monkeypatch):
    job = subscribe(wall, TARGET)
    for action in ("suggest", "translations"):
        assert edit(wall, job, action).status_code == 422
    model = dict(key="example-key", model="mock", url="https://example.test")
    app.state.setup.save({"FNOS_ADVISOR": json.dumps(model), "FNOS_TOKEN": "test-token"})
    calls = []

    async def chat(config, prompt, data):
        assert config["key"] == model["key"]
        assert data == [dict(title=TARGET["title"], kind="movie", year="2010")]
        calls.append("model")
        return dict(aliases=["Inception", "Inception", model["key"], "https://example.test", "盗梦空间", 9])

    def respond(request):
        assert str(request.url) == "https://api.themoviedb.org/3/movie/27205/alternative_titles"
        assert request.headers["authorization"] == "Bearer test-token"
        calls.append("tmdb")
        return httpx2.Response(200, json={"id": 27205, "titles": [
            {"iso_3166_1": "TW", "title": "全面啟動"}, {"iso_3166_1": "TW", "title": "test-token"},
            {"iso_3166_1": "US", "title": "Inception"}, {"iso_3166_1": "FR", "title": "Autre"}]})

    monkeypatch.setattr(fnos_advisor, "_chat", chat)
    monkeypatch.setattr(fnos_schedule, "_client", lambda: httpx2.AsyncClient(
        transport=httpx2.MockTransport(respond), trust_env=False))
    assert get(wall)["ai"] and get(wall, "/" + job)["tmdb"]
    for action in ("suggest", "translations"):
        assert edit(wall, job, action, confirmed=False).status_code == 422
    assert calls == []
    assert edit(wall, job, "suggest").raise_for_status().json()["names"] == ["Inception"]
    assert edit(wall, job, "translations").raise_for_status().json()["names"] == ["全面啟動", "Inception"]
    assert calls == ["model", "tmdb"] and not get(wall, "/" + job)["aliases"]

    async def change_quality(*args):
        app.state.jobs.change_quality(job, "4k", "1080p")
        return dict(aliases=["过期推荐"])

    monkeypatch.setattr(fnos_advisor, "_chat", change_quality)
    stale = edit(wall, job, "suggest")
    assert stale.status_code == 409 and "过期推荐" not in stale.text
    assert not get(wall, "/" + job)["aliases"]

    async def cancel(*args):
        app.state.jobs.cancel(job)
        return dict(aliases=["Inception"])

    monkeypatch.setattr(fnos_advisor, "_chat", cancel)
    assert edit(wall, job, "suggest").status_code == 409
    assert edit(wall, job, "alias", "Inception").status_code == 409


def test_shared_stock_upgrade_restores_local_edition_and_stale_snapshot_rejected(media, wall, monkeypatch):
    folder, _ = media
    film = folder / "盗梦空间.2010.720p.mp4"
    film.write_bytes(b"original")
    film.with_suffix(".nfo").write_text("<movie><title>盗梦空间</title><tmdbid>27205</tmdbid></movie>")
    sid = add(wall)
    scan(sid)
    pan(wall, monkeypatch, grade="720p")
    stock = get(wall, "/stock?q=盗梦")
    assert stock["total"] == 1 and not get(wall, "/stock?page=1")["items"]
    assert not get(wall, "/stock?q=不存在")["items"]
    assert wall.get(DESK + "/stock?page=-1").status_code == 422
    item, = stock["items"]
    assert item["provider"] == "local" and item["quality"] == "720p" and item["shared"]
    assert item["higher"] == ["4k", "1080p"] and item["tmdb"] == 27205
    assert str(folder) not in str(item) and film.name not in str(item)
    body = dict(item=item["id"], grade="4k", confirmed=True, revision=stock["revision"])
    for changes, status in [({"confirmed": False}, 422), ({"grade": "720p"}, 409), ({"revision": 0}, 409)]:
        assert wall.post(DESK + "/stock", json=body | changes).status_code == status
    job = wall.post(DESK + "/stock", json=body).raise_for_status().json()["job"]
    assert get(wall)["upgrades"] == [job]
    assert wall.post(DESK + "/stock", json=body).status_code == 409
    assert wall.post(f"{BASE}/{job}/cancel", json={}).status_code == 409
    assert get(wall, "/" + job)["upgrading"]
    assert run()["status"] == "review" and not tick(True)
    family = wall.get(f"{BASE}/{job}").raise_for_status().json()
    assert family["upgrading"] and not family["quality_editable"]
    for change in (dict(expected="4k", quality="720p"), dict(quality="720p")):
        assert wall.post(f"{BASE}/{job}/quality", json=change).status_code == 409
    edit(wall, job, "restore").raise_for_status()
    assert not get(wall)["upgrades"] and app.state.jobs.get(job)["status"] == "ready"
    assert get(wall, "/" + job)["edition"]["quality"] == "720p"
    assert film.read_bytes() == b"original"
    film.rename(folder / "not-a-film.txt")
    scan(sid)
    assert not get(wall, "/stock")["items"]
    assert wall.post(DESK + "/stock", json=body).status_code == 409


def test_cloud_upgrade_keeps_original_receipt_and_requires_separate_confirmation(wall, monkeypatch):
    original = replace(FILE, id="old", name="盗梦空间.2010.720p.mkv")
    lib, job = received(wall, monkeypatch, dict(TARGET, quality="720p"))
    lib.files = [original]
    assert tick() and tick(True)
    assert app.state.jobs.get(job)["status"] == "cloud_saved"
    previous, = lib.writes
    assert previous[2] == original
    with connect(app.state.setup.database) as db:
        receipt = db.execute("SELECT receipt FROM fn_receive WHERE job=?", (job,)).fetchone()[0]
    assert original.name.encode() not in receipt
    assert get(wall, "/" + job)["higher"] == ["4k", "1080p"]
    assert edit(wall, job, "upgrade", "720p").status_code == 409
    edit(wall, job, "upgrade", "4k").raise_for_status()
    assert edit(wall, job, "upgrade", "4k").status_code == 409
    assert app.state.jobs.get(job)["target"]["quality"] == "4k"
    edit(wall, job, "restore").raise_for_status()
    old = app.state.jobs.get(job)
    assert old["status"] == "cloud_saved" and old["target"]["quality"] == "720p"
    assert edit(wall, job, "restore").status_code == 409
    with connect(app.state.setup.database) as db:
        assert tuple(db.execute("SELECT receipt,grants FROM fn_receive WHERE job=?", (job,)).fetchone()) == (
            receipt, "{}")
    lib.files = [FILE]
    edit(wall, job, "upgrade", "4k").raise_for_status()
    assert run()["status"] == "review" and not tick(True)
    item = candidate(wall, job)
    assert item["upgrade"] and not item["duplicate"] and item["quality"] == "4k"
    assert lib.writes == [previous]
    review(wall, job, "save", ticket=item["ticket"], confirmed=True).raise_for_status()
    assert len(lib.writes) == 2 and lib.writes[-1][2] == FILE and lib.writes[-1][1] != previous[1]
    assert lib.created[-1] == lib.created[-2] + " - 4K"
    assert edit(wall, job, "restore").status_code == 409

    async def arrived(drive, account, file):
        assert (drive, account.destination) == lib.writes[-1][:2]
        assert file.name == FILE.name and file.size == FILE.size
        return True

    monkeypatch.setattr(fnos_drive, "arrived", arrived)
    assert tick(True) and app.state.jobs.get(job)["status"] == "cloud_saved"
    result = get(wall, "/" + job)
    assert not result["upgrading"] and result["edition"]["quality"] == "4k"
    assert not result["higher"] and not get(wall)["upgrades"]
    assert {"upgrade", "restore"} <= {e["kind"] for e in result["events"]}
    for private in (SECRET, "xT9R", "1offline", FILE.name, original.name):
        assert private not in str(result)
    with connect(app.state.setup.database) as db:
        prior = db.execute("SELECT receipt FROM fn_editions WHERE job=? AND grade='720p'", (job,)).fetchone()
        assert prior[0] == receipt
        assert db.execute("SELECT receipt FROM fn_receive WHERE job=?", (job,)).fetchone()[0] != receipt
    assert not tick(True) and len(lib.writes) == 2


def test_private_115_copy_blocks_automatic_quark_transfer_until_confirmed(wall, native, monkeypatch):
    # Native login supplies the private 115 library. Route Quark to its own web fixture.
    monkeypatch.setattr(fnos_skill_worker, "adapter", lambda d: fnos_skill_quark if d == "quark" else native)
    native.tree["a1"] = [Entry("private", "盗梦空间.2010.720p.mkv", False, 100)]
    preview(wall, "115")
    stock = get(wall, "/stock?q=盗梦")
    old, = stock["items"]
    assert old["provider"] == "115" and not old["shared"] and not old["higher"]
    body = dict(item=old["id"], grade="4k", confirmed=True, revision=stock["revision"])
    assert wall.post(DESK + "/stock", json=body).status_code == 409
    lib, job = received(wall, monkeypatch)
    assert tick() and not lib.writes
    assert get(wall, "/" + job)["events"][0]["kind"] == "duplicate"
    assert "115" not in wall.get(f"{BASE}/{job}").json()["message"]
    item = candidate(wall, job)
    assert item["duplicate"] and not item["upgrade"]
    params = dict(ticket=item["ticket"], confirmed=True, alias="Inception")
    assert review(wall, job, "save", **params).status_code == 409
    assert not lib.writes and not get(wall, "/" + job)["aliases"]
    review(wall, job, "save", **params, duplicate=True).raise_for_status()
    assert tick(True) and len(lib.writes) == 1
    assert get(wall, "/" + job)["aliases"][0]["name"] == "Inception"
    assert not native.copies


def test_uncertain_receipt_reconcile_only_verifies_and_never_resubmits(wall, monkeypatch):
    lib, job = received(wall, monkeypatch)
    lib.visible = False
    assert tick()
    assert edit(wall, job, "reconcile").status_code == 409
    for _ in range(12):
        assert tick(True)
    assert app.state.jobs.get(job)["status"] == "cloud_check"
    assert get(wall, "/" + job)["can_verify"] and not tick(True)
    lib.visible = True
    edit(wall, job, "reconcile").raise_for_status()
    assert tick() and app.state.jobs.get(job)["status"] == "cloud_saved"
    assert not get(wall, "/" + job)["can_verify"] and len(lib.writes) == 1
    assert edit(wall, job, "reconcile").status_code == 409


def test_tv_aliases_are_title_scoped_and_reject_mismatched_tmdb_identity(wall, monkeypatch):
    series = dict(id="tv-1396", title="绝命毒师", year="2008", kind="tv")
    app.state.jobs.remember(SimpleNamespace(items=[SimpleNamespace(**series)]))
    first, second = (subscribe(wall, dict(series, season=1, episode=i)) for i in (1, 2))
    movie = subscribe(wall, TARGET)
    token = "a" * 32
    app.state.setup.save({"FNOS_TOKEN": token})
    responses = [27205, 1396]

    def respond(request):
        assert str(request.url) == "https://api.themoviedb.org/3/tv/1396/alternative_titles?api_key=" + token
        assert "authorization" not in request.headers
        return httpx2.Response(200, json={"id": responses.pop(0), "results": [
            {"iso_3166_1": "US", "title": "Breaking Bad"}]})

    monkeypatch.setattr(fnos_schedule, "_client", lambda: httpx2.AsyncClient(
        transport=httpx2.MockTransport(respond), trust_env=False))
    error = edit(wall, first, "translations")
    assert error.status_code == 422 and "Breaking Bad" not in error.text and token not in error.text
    title, = edit(wall, first, "translations").raise_for_status().json()["names"]
    assert title == "Breaking Bad" and not get(wall, "/" + first)["aliases"]
    edit(wall, first, "alias", title).raise_for_status()
    alias, = get(wall, "/" + second)["aliases"]
    assert alias["name"] == title and not get(wall, "/" + movie)["aliases"]
    assert edit(wall, movie, "forget", alias["id"]).status_code == 409
    edit(wall, second, "forget", alias["id"]).raise_for_status()
    assert not get(wall, "/" + first)["aliases"]


def test_model_failure_never_returns_provider_error_or_loses_manual_alias(wall, monkeypatch):
    job = subscribe(wall, TARGET)
    model = dict(key="example-key", model="mock", url="https://example.test")
    app.state.setup.save({"FNOS_ADVISOR": json.dumps(model)})
    edit(wall, job, "alias", "Inception").raise_for_status()

    async def fail(*args):
        raise fnos_advisor.DiscoveryError("example-key")

    monkeypatch.setattr(fnos_advisor, "_chat", fail)
    response = edit(wall, job, "suggest")
    assert response.status_code == 422 and model["key"] not in response.text
    assert get(wall, "/" + job)["aliases"][0]["name"] == "Inception"


def test_new_local_copy_before_quark_submission_stops_automatic_write(media, wall, monkeypatch):
    folder, _ = media
    sid = add(wall)
    scan(sid)
    lib, job = received(wall, monkeypatch)
    film = folder / "盗梦空间.2010.4k.mp4"

    def arrived_locally():
        film.write_bytes(b"new local version")
        scan(sid)

    lib.before = arrived_locally
    assert tick()
    assert not lib.writes and not tick(True)
    assert film.read_bytes() == b"new local version"
    details = get(wall, "/" + job)
    assert details["edition"]["provider"] == "local"
    assert not details["can_verify"] and edit(wall, job, "reconcile").status_code == 409
