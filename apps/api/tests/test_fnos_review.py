"""Interactive review from subscription to a single verified receipt. No network."""
import base64
import json

import pytest

from app import fnos_advisor, fnos_drive, fnos_review, fnos_sources, fnos_video_check
from app.database import connect
from app.fnos_main import app
from test_fnos_receive import (ADMIN, AUTH, BASE, FILE, SECRET, TARGET, configure, enable,
                               home, pan, pause_receiver, portal, run, subscribe, tick, wall)

FUZZY = fnos_drive.File("f100", "稻梦空尖.2010.4k.mkv", 12345, "私人目录/稻梦空尖.2010.4k.mkv", "secret-digest")
FRAME = "data:image/jpeg;base64,AA=="


def setup_job(wall, monkeypatch, *, armed=False, file=FUZZY):
    lib = portal(wall, monkeypatch)
    if armed:
        enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    if not armed:
        enable(wall)
    assert run()["status"] == "review"
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)
    lib.files = [file]
    return lib, job


def review(wall, job, action="list", **attrs):
    return wall.post(f"{ADMIN}/requests/{job}/review", json=dict(action=action, **attrs))


def listing(wall, job, *, matched=False):
    visible = wall.post(f"{BASE}/{job}/resources", json={})
    visible.raise_for_status()
    assert bool(visible.json()["items"]) == matched
    assert visible.json()["review_count"] == 1
    assert FUZZY.name not in visible.text and "ticket" not in visible.text
    reply = review(wall, job)
    reply.raise_for_status()
    for value in [SECRET, "xT9R", "1offline", "私人目录", "secret-digest", "https://"]:
        assert value not in reply.text
    data = reply.json()
    assert 0 < data["expires_in"] <= 300
    entry, = data["items"]
    assert entry["matched"] == matched
    assert entry["destination"] == "/电影库"
    return entry


def test_single_file_no_persistent_grant(wall, monkeypatch):
    lib, job = setup_job(wall, monkeypatch)
    lib.files += [fnos_drive.File(str(i), name, 100) for i, name in enumerate([
        "文件.2011.4k.mkv", "名称.720p.mp4", "名称.2010.S01E02.mkv", "花絮.4k.mkv",
        "匿名.tmdb-11111.4k.mkv", "a.exe", "../x.mkv"])]
    entry = listing(wall, job)
    assert entry["name"] == FUZZY.name and entry["can_save"]
    ticket = entry["ticket"]
    assert not review(wall, job).json()["ai_enabled"]
    assert review(wall, job, "identify", ticket=ticket, confirmed=True).json()["status"] == "unavailable"
    for op in ["save", "identify", "dismiss"]:
        for invalid in [{}, {"ticket": ticket}, {"ticket": ticket, "confirmed": 1},
                        {"ticket": ticket, "confirmed": True, "name": "a.mkv"}]:
            assert review(wall, job, op, **invalid).status_code == 422
    assert not tick(True) and not lib.created
    assert review(wall, job, "save", ticket=ticket, confirmed=True).json() == {"ok": True}
    assert len(lib.writes) == 1 and lib.writes[0][2] == FUZZY
    assert review(wall, job, "save", ticket=ticket, confirmed=True).status_code == 409
    with connect(app.state.setup.database) as db:
        row = db.execute("SELECT grants,receipt FROM fn_receive WHERE job=?", (job,)).fetchone()
        assert row["grants"] == "{}" and FUZZY.name.encode() not in row["receipt"]
    assert tick(True) and app.state.jobs.get(job)["status"] == "cloud_saved"
    assert not tick(True) and len(lib.writes) == 1


def test_obfuscated_manifest_stays_manual(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)

    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        share = dict(url="https://pan.quark.cn/s/1offline", note="盗梦空间 2010",
                     password="xT9R", files=[FUZZY.name])
        result = fnos_sources._collect(card, {"quark": [share]}, "")
        assert not result and result.uncertain[0].manual_only
        return result

    configure(wall, monkeypatch, primary)
    job = subscribe(wall, TARGET)
    assert run()["status"] == "review"
    # Even if the drive now has an apparently exact name, the index conflict
    # requires a human to approve. No automatic read or write by the receiver.
    assert tick() and not lib.checked and not lib.created
    entry = listing(wall, job)
    assert entry["can_save"] and not entry["matched"]
    assert review(wall, job, "dismiss", ticket=entry["ticket"], confirmed=True).json() == {"ok": True}
    assert app.state.jobs.get(job)["status"] == "waiting"
    assert review(wall, job).status_code == 409 and not lib.created
    with connect(app.state.setup.database) as db:
        assert db.execute("SELECT COUNT(*) FROM fn_search_exclusions WHERE job=?", (job,)).fetchone()[0] == 1


def test_advice_requires_separate_consent_and_uses_no_images(wall, monkeypatch):
    lib, job = setup_job(wall, monkeypatch, armed=True)
    app.state.setup.save({"FNOS_ADVISOR": json.dumps(dict(key="fake-key", model="mock", url="https://example.test"))})
    calls = []

    async def chat(config, prompt, data):
        calls.extend(data)
        return {"status": "likely", "reasons": ["homophone"]}

    async def probe(provider, share, account, file):
        assert provider == "quark" and share.code == "xT9R" and file == FUZZY
        return dict(status="ok", width=3840, height=1600, duration=7200, frames=[FRAME])

    monkeypatch.setattr(fnos_advisor, "_chat", chat)
    monkeypatch.setattr(fnos_video_check, "probe", probe)
    entry = listing(wall, job)
    ticket = entry["ticket"]
    assert review(wall, job).json()["ai_enabled"]
    assert review(wall, job, "probe", ticket=ticket).json()["frames"] == [FRAME]
    assert review(wall, job, "identify", ticket=ticket).status_code == 422 and not calls
    assert review(wall, job, "identify", ticket=ticket, confirmed=True).json()["status"] == "likely"
    assert calls[0]["video"] == dict(width=3840, height=1600, duration=7200)
    for value in [SECRET, "xT9R", "1offline", "私人目录", "secret-digest", "fake-key", FRAME]:
        assert value not in json.dumps(calls, ensure_ascii=False)
    assert tick(True) and not lib.writes and not lib.created


@pytest.mark.parametrize("case", ["expired", "job", "revision", "ticket", "changed", "directory", "logout"])
def test_save_revalidates_approval(wall, monkeypatch, case):
    lib, job = setup_job(wall, monkeypatch)
    ticket = listing(wall, job)["ticket"]
    if case == "expired":
        next(iter(app.state.jobs.reviews.entries.values())).until = 0
    elif case == "job":
        app.state.jobs.change_quality(job, "4k", "720p")
    elif case == "revision":
        app.state.setup.save({"FNOS_PASSWORD": AUTH[1]})
    elif case == "ticket":
        assert listing(wall, job)["ticket"] != ticket
    elif case == "changed":
        lib.files = [fnos_drive.File("new", FUZZY.name, FUZZY.size), FILE]
    elif case == "directory":
        lib.tree["0"] = []
    else:
        wall.post("/api/admin/logout", json={}).raise_for_status()
    reply = review(wall, job, "save", ticket=ticket, confirmed=True)
    assert reply.status_code in (401, 409)
    assert not lib.created and not lib.writes and not tick(True)


def test_samples_are_bounded_and_independent(wall, monkeypatch):
    lib, job = setup_job(wall, monkeypatch)
    ticket = listing(wall, job)["ticket"]
    url = f"{ADMIN}/requests/{job}/sample"
    raw = b"x" * FUZZY.size
    data = dict(ticket=ticket, header=base64.b64encode(raw).decode(), size=len(raw), tail="")
    calls = []

    async def analyze(head, tail, size):
        calls.append((head, tail, size))
        return dict(status="ok", duration=30, width=3840, height=2160, frames=[FRAME])

    monkeypatch.setattr(fnos_video_check, "analyze", analyze)
    for bad in [dict(data, header="?"), dict(data, header=""), dict(data, size=1),
                dict(data, tail="YQ=="), dict(data, path="/foo"), dict(data, url="https://example.test")]:
        assert wall.post(url, json=bad).status_code == 422
    assert not calls
    assert wall.post(url, json=data).json()["frames"] == [FRAME]
    assert calls == [(raw, b"", len(raw))]
    batch = next(iter(app.state.jobs.reviews.entries.values()))
    assert not batch.choices[ticket].video and not lib.writes


@pytest.mark.parametrize("case", ["invalid", "resolution", "ai"])
def test_conflicts_survive_refresh_and_prevent_background_save(wall, monkeypatch, case):
    lib, job = setup_job(wall, monkeypatch, armed=True, file=FILE)
    entry = listing(wall, job, matched=True)

    async def probe(*args):
        return {"status": "invalid"} if case == "invalid" else dict(status="ok", width=1280, height=720)

    async def identify(*args):
        return dict(status="unsure", reasons=["信息不足"])

    monkeypatch.setattr(fnos_video_check, "probe", probe)
    monkeypatch.setattr(fnos_review.fnos_identify, "identify", identify)
    if case == "ai":
        assert review(wall, job, "identify", ticket=entry["ticket"], confirmed=True).json()["status"] == "unsure"
    else:
        assert review(wall, job, "probe", ticket=entry["ticket"]).json()["warning"]
    assert tick(True) and not lib.created
    entry = listing(wall, job)
    assert entry["can_save"] == (case == "ai")
    result = review(wall, job, "save", ticket=entry["ticket"], confirmed=True)
    assert result.status_code == (200 if case == "ai" else 409)
    assert len(lib.writes) == int(case == "ai")



@pytest.mark.parametrize("description,files,expected", [
    ("稻梦空尖 2010 4K", [], True), ("DMKJ 2010 1080p", [], True),
    ("稻梦空尖 2010 4K", ["DMKJ.2010.4k.mkv"], True),
    ("盗梦空间 2010", ["预告片.4k.mkv"], False),
    ("盗梦空间 2010", ["其他.2011.4k.mkv"], False),
    ("盗梦空间 2010", ["其他.2010.S01E02.mkv"], False),
    ("DMKJ 2011 4K", [], False), ("DMKJ 2010 4K 已失效", [], False),
    ("随机数字 2010 4K", [], False), ("其他信息", ["00001.mkv"], False),
])
def test_only_plausible_index_hints_reach_review(description, files, expected):
    row = dict(url="https://pan.quark.cn/s/one", note=description, files=files)
    results = fnos_sources._collect(fnos_review.Card(**TARGET), {"quark": [row]}, "")
    assert not results and bool(results.uncertain) == expected
    assert all(c.manual_only and not c.qualities and not c.files for c in results.uncertain)


@pytest.mark.parametrize("field", ["分享码", "取件码", "登录凭证", "群号", "解压码"])
def test_secret_fields_are_not_displayed_or_sent(field):
    assert fnos_review.fnos_identify.label(f"电影 {field} Ab42") == "电影"


def test_probe_holds_file_before_read_and_after_quality_change(wall, monkeypatch):
    lib, job = setup_job(wall, monkeypatch, armed=True, file=FILE)
    entry = listing(wall, job, matched=True)

    async def probe(*args):
        assert await app.state.receiver.tick() and not lib.created
        return dict(status="ok", width=1280, height=720)

    monkeypatch.setattr(fnos_video_check, "probe", probe)
    assert review(wall, job, "probe", ticket=entry["ticket"]).json()["warning"]
    current = "4k"
    for grade in ["1080p", "720p"]:
        app.state.jobs.change_quality(job, current, grade)
        assert run()["status"] == "review"
        assert tick(True) and not lib.created
        assert listing(wall, job)["can_save"] == (grade == "720p")
        current = grade


def test_family_listing_omits_only_blocked_file(wall, monkeypatch):
    lib, job = setup_job(wall, monkeypatch, armed=True, file=FILE)
    entry = listing(wall, job, matched=True)

    async def probe(*args):
        return dict(status="invalid")

    monkeypatch.setattr(fnos_video_check, "probe", probe)
    assert review(wall, job, "probe", ticket=entry["ticket"]).json()["warning"]
    lib.files.append(fnos_drive.File("other", "盗梦空间.2010.4k.mkv", 1024))
    app.state.setup.save({"FNOS_PASSWORD": AUTH[1]})
    wall.post("/api/admin/logout", json={}).raise_for_status()
    response = wall.post(f"{BASE}/{job}/resources", json={}, auth=AUTH)
    assert response.json()["items"] == [dict(provider="夸克网盘", quality="4k", size=1024)]
    assert "review_count" not in response.json() and "ticket" not in response.text
    assert review(wall, job).status_code == 401
