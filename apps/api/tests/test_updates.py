"""Only an authenticated combined hub administrator may request an upgrade."""

import json
import secrets

import httpx2
import pytest

from app import claim

HOST = "192.168.1.20"
ORIGIN = f"https://{HOST}:8443"
BASE = "/api/updates"
TARGET = {"version": "v1.4.0"}
STATUS = {
    "enabled": True, "current": "v1.3.0", "latest": TARGET["version"], "notes": "改进影视播放",
    "changes": ["cinema"], "checkedAt": "2026-12-28T16:10:00Z", "phase": "idle", "message": "",
    "taskId": None, "available": True,
}


@pytest.fixture
def service(monkeypatch, tmp_path):
    ready = tmp_path / "ready"
    ready.touch()
    monkeypatch.setattr("app.maintenance.READY", ready)
    calls = []
    responses = []

    def reply(request):
        calls.append(request)
        if responses:
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return httpx2.Response(200, json={**STATUS, "private": "internal"})

    def transport(*, uds, trust_env):
        assert uds == "/run/updater/service.sock" and trust_env is False
        return httpx2.MockTransport(reply)

    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", transport)
    monkeypatch.setenv("SMART_HOME_LAN_IP", HOST)
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")
    monkeypatch.setenv("SMART_HOME_UPDATES", "1")
    return calls, responses


def setup(client, owner):
    state = client.get("/api/auth/session").json()
    if "claim" in state:
        _, code = claim.issue(client.app.state.db_path)
        owner = {**owner, "claim_code": code}
    return client.post("/api/auth/setup", json=owner)


@pytest.fixture
def hub(service, browser):
    with browser(ORIGIN) as client:
        client.headers.update({"origin": ORIGIN, "x-forwarded-proto": "https"})
        yield client


def test_anonymous_and_cinema_members_cannot_read_check_or_apply(hub, owner, service):
    for expected in (401, 403):
        assert hub.get(BASE).status_code == expected
        assert hub.post(BASE + "/check").status_code == expected
        assert hub.post(BASE + "/apply", json=TARGET).status_code == expected
        if expected == 401:
            assert setup(hub, owner).status_code == 201
            member = {"username": "家人", "password": secrets.token_urlsafe(16)}
            user = hub.post("/api/users", json=member).json()
            assert hub.patch("/api/users/" + user["id"], json={"cinema": True}).status_code == 200
            assert hub.post("/api/auth/login", json=member).json()["cinema"] is True
    assert not service[0]


@pytest.mark.parametrize("feature", ["SMART_HOME_COMBINED", "SMART_HOME_UPDATES"])
def test_not_installed(monkeypatch, service, browser, owner, feature):
    monkeypatch.delenv(feature)
    with browser(ORIGIN) as client:
        client.headers.update({"origin": ORIGIN, "x-forwarded-proto": "https"})
        assert setup(client, owner).status_code == 201
        assert client.get(BASE).json() == {"enabled": False}
        assert client.post(BASE + "/check").status_code == 404
        assert client.post(BASE + "/apply", json=TARGET).status_code == 404
        assert not service[0]


def test_fixed_socket_commands_and_public_fields_only(hub, owner, service):
    calls, _ = service
    assert setup(hub, owner).status_code == 201
    hub.headers["authorization"] = "test"
    assert hub.get(BASE + "?path=/apply").json() == STATUS
    assert hub.post(BASE + "/check", json={"arbitrary": True}).json() == STATUS
    assert hub.post(BASE + "/apply", json=TARGET).json() == STATUS
    assert [(r.method, str(r.url)) for r in calls] == [
        ("GET", "http://updater/status"), ("POST", "http://updater/check"), ("POST", "http://updater/apply"),
    ]
    assert not calls[0].content and not calls[1].content
    assert json.loads(calls[2].content) == TARGET
    assert all("cookie" not in r.headers and "authorization" not in r.headers for r in calls)


def test_bad_requests_never_reach_service(hub, owner, service):
    assert setup(hub, owner).status_code == 201
    for data in ({}, {"version": "latest"}, {"version": "v1.4.0\n"}, {**TARGET, "image": "other"}):
        assert hub.post(BASE + "/apply", json=data).status_code == 422
    for headers in ({"origin": "https://evil.invalid"}, {"x-smart-home": ""}):
        assert hub.post(BASE + "/check", headers=headers).status_code == 403
        assert hub.post(BASE + "/apply", headers=headers, json=TARGET).status_code == 403
    assert hub.post(BASE + "/rollback").status_code == 404
    assert not service[0]


def test_conflict_and_service_failures_are_not_retried(hub, owner, service):
    calls, responses = service
    assert setup(hub, owner).status_code == 201
    responses.extend([
        httpx2.Response(409, json={"detail": "升级正在进行", "private": "internal"}),
        httpx2.Response(307, headers={"location": "http://other/"}),
        httpx2.ConnectError("internal"), httpx2.Response(200, json={**STATUS, "phase": "internal"}),
    ])
    conflict = hub.post(BASE + "/apply", json=TARGET)
    assert conflict.status_code == 409 and conflict.json() == {"detail": "升级正在进行"}
    for code in (503, 503, 502):
        response = hub.get(BASE)
        assert response.status_code == code
        assert response.json()["detail"] and "internal" not in response.text
    assert len(calls) == 4


def test_revoke_an_open_admin_session_before_apply(hub, owner, service, database):
    from app.database import connect

    assert setup(hub, owner).status_code == 201
    assert hub.get(BASE).json()["available"]
    with connect(database) as db:
        db.execute("UPDATE users SET role='member'")
    assert hub.post(BASE + "/apply", json=TARGET).status_code == 403
    assert len(service[0]) == 1


def test_claimed_home_cannot_offer_first_setup_again(hub, owner, database, browser):
    from app.database import connect

    assert setup(hub, owner).status_code == 201
    with connect(database) as db:
        db.execute("DELETE FROM users")
    with pytest.raises(RuntimeError, match="中枢管理员记录缺失"):
        with browser(ORIGIN):
            pytest.fail("A claimed home must not offer registration again")
