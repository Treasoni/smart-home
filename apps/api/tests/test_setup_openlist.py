"""Contract tests for the bundled OpenList client. Every HTTP request is in memory."""
import asyncio
import json
import re

import httpx2
import pytest
from fastapi import HTTPException

from app import setup_openlist as service

ADMIN = "fixture-admin-token"
PASSWORD = "fixture-password"
SECRET = "fixture-grant"
ADMIN_ROW = {"role": 2, "base_path": "/", "disabled": False}
READER_ROW = {"role": 0, "base_path": "/已共享/电影", "disabled": False}
GUEST_ROW = {"role": 1, "base_path": "/", "disabled": True}


def rows(*items):
    return {"total": len(items), "content": list(items)}


def storage(path="/家庭电影", driver="115 Open", **extra):
    return {"driver": driver, "mount_path": path, "status": "work", "webdav_policy": "native_proxy",
            "disabled": False, **extra}


@pytest.fixture
def mock(monkeypatch):
    original = httpx2.AsyncClient
    calls = []
    answers = []

    def handle(request):
        assert request.url.scheme == "http" and request.url.host == "openlist" and request.url.port == 5244
        assert request.url.path.startswith("/api/") and request.headers["Accept-Encoding"] == "identity"
        assert not any(secret in str(request.url) for secret in (ADMIN, PASSWORD, SECRET))
        if request.url.path.startswith("/api/admin/"):
            assert request.headers["Authorization"] == ADMIN
        else:
            assert "Authorization" not in request.headers
        assert not request.headers.get("Cookie")
        calls.append(request)
        assert answers, "Unexpected OpenList request"
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx2.Response):
            return answer
        return httpx2.Response(200, json={"code": 200, "data": answer})

    def client(**options):
        assert options["trust_env"] is False and options["follow_redirects"] is False
        return original(transport=httpx2.MockTransport(handle), **options)

    monkeypatch.setattr(service.httpx2, "AsyncClient", client)

    def respond(*replies):
        answers.extend(replies)
        return calls

    yield respond
    assert not answers


def rejects(operation, status=422):
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(operation)
    assert rejected.value.status_code == status
    assert not any(secret in rejected.value.detail for secret in (ADMIN, PASSWORD, SECRET))


@pytest.mark.parametrize(("initialized", "initialize"), [(False, True), (True, True), (True, False)])
def test_initial_setup_only_when_explicitly_requested(mock, initialized, initialize):
    calls = mock({"initialized": initialized})
    expected = [("GET", "/api/public/init_status")]
    if not initialized:
        mock(None)
        expected.append(("POST", "/api/public/init/setup"))
    mock({"token": ADMIN})
    expected.append(("POST", "/api/auth/login"))
    assert asyncio.run(service.login("owner", PASSWORD, initialize=initialize)) == ADMIN
    assert [(r.method, r.url.path) for r in calls] == expected
    assert all(json.loads(r.content) == {"username": "owner", "password": PASSWORD} for r in calls[1:])


@pytest.mark.parametrize(("user", "password"), [("", PASSWORD), ("a:b", PASSWORD), ("owner", " "),
                                                ("bad\n", PASSWORD)])
def test_invalid_credentials_never_leave_process(mock, user, password):
    rejects(service.login(user, password, initialize=True))
    assert not mock()


def test_first_launch_cannot_silently_initialize_or_set_a_weak_password(mock):
    calls = mock({"initialized": False}, {"initialized": False})
    rejects(service.login("owner", PASSWORD, initialize=False))
    rejects(service.login("owner", "short", initialize=True))
    assert [r.method for r in calls] == ["GET", "GET"]


@pytest.mark.parametrize("token", [None, 42, "", "test\r\nInjected: 1", "非英文"])
def test_invalid_admin_token_is_not_reused(mock, token):
    mock({"initialized": True}, {"token": token})
    rejects(service.login("owner", PASSWORD, initialize=False))


@pytest.mark.parametrize(("reply", "status"), [
    (httpx2.Response(302, headers={"Location": "https://elsewhere.test/"}, text=SECRET), 502),
    (httpx2.Response(503, text=SECRET), 502),
    (httpx2.Response(200, content=b"{"), 502),
    (httpx2.Response(200, content=b" " * (2 * 1024 * 1024 + 1)), 502),
    (httpx2.Response(200, headers={"Content-Encoding": "unexpected"}, content=b"{}"), 502),
    (httpx2.Response(200, json={"code": 403, "message": SECRET}), 422),
    (httpx2.ReadTimeout(SECRET), 502),
    ({"initialized": "false"}, 502),
])
def test_bad_or_oversized_response_is_not_disclosed_or_retried(mock, reply, status):
    calls = mock(reply)
    rejects(service.login("owner", PASSWORD, initialize=True), status)
    assert len(calls) == 1


@pytest.mark.parametrize("users", [
    rows(), rows({**GUEST_ROW, "disabled": False}), rows({**READER_ROW, "base_path": "/"}),
    rows({**READER_ROW, "base_path": ""}), rows({"role": 0, "disabled": False}),
    rows({**READER_ROW, "base_path": "/./"}), rows({**READER_ROW, "base_path": "/a/../"}),
    rows({**READER_ROW, "base_path": 42}), rows({**GUEST_ROW, "disabled": "false"}),
    rows({"disabled": False, "base_path": "/movies"}),
    {"total": 501, "content": [ADMIN_ROW]}, {"total": 1, "content": [None]},
])
def test_no_new_mount_for_unchecked_or_public_readers(mock, users):
    calls = mock(users)
    rejects(service.mount(ADMIN, "115", {"access_token": SECRET}))
    assert len(calls) == 1 and calls[0].url.path == "/api/admin/user/list"


@pytest.mark.parametrize("path", ["/", "/./", "/a/../", 42])
def test_no_new_mount_if_root_is_used_or_unverifiable(mock, path):
    calls = mock(rows(ADMIN_ROW), rows(storage(path)))
    rejects(service.mount(ADMIN, "baidu", {}))
    assert len(calls) == 2 and all(r.method == "GET" for r in calls)


def test_unsupported_drive_cannot_create_a_storage(mock):
    rejects(service.mount(ADMIN, "quark", {}))
    assert not mock()


@pytest.mark.parametrize(("drive", "driver"), [("115", "115 Open"), ("baidu", "BaiduNetdisk")])
def test_create_proxy_storage_with_grant_only_in_request_body(mock, drive, driver):
    calls = mock(rows(ADMIN_ROW, GUEST_ROW, READER_ROW), rows(storage("/旧存储")), None)
    grant = {"access_token": SECRET, "refresh_token": "fixture-refresh"}
    path = asyncio.run(service.mount(ADMIN, drive, grant))
    assert re.fullmatch("/cinema-" + drive + "-[a-f0-9]{10}", path)
    assert [r.url.path for r in calls] == ["/api/admin/user/list", "/api/admin/storage/list",
                                         "/api/admin/storage/create"]
    for request in calls[:2]:
        assert request.method == "GET" and request.url.params["page"] == "1"
        assert request.url.params["per_page"] == "500"
    assert calls[-1].method == "POST"
    data = json.loads(calls[-1].content)
    assert data["driver"] == driver and data["mount_path"] == path
    assert data["disable_index"] and data["web_proxy"] and data["webdav_policy"] == "native_proxy"
    assert json.loads(data["addition"]) == grant


def test_storage_creation_with_unknown_result_is_never_repeated(mock):
    calls = mock(rows(ADMIN_ROW), rows(), httpx2.ReadTimeout(SECRET))
    rejects(service.mount(ADMIN, "115", {"access_token": SECRET}), 502)
    assert [r.method for r in calls] == ["GET", "GET", "POST"]


@pytest.mark.parametrize(("drive", "driver"), [
    ("115", "115 Open"), ("115", "115 Cloud"), ("quark", "Quark"), ("quark", "QuarkOpen"),
    ("quark", "QuarkTV"), ("baidu", "BaiduNetdisk"),
])
def test_only_safe_working_proxy_mounts_of_selected_drive(mock, drive, driver):
    mock(rows(
        storage("/", driver), storage("/../private", driver), storage("/a//b", driver),
        storage("/disabled", driver, disabled=True), storage("/offline", driver, status="unavailable"),
        storage("/redirect", driver, webdav_policy="302_redirect"), storage("/other", "Local"),
        storage("/家庭电影", driver), storage("/收藏/电视剧", driver),
    ))
    assert asyncio.run(service.mounts(ADMIN, drive)) == ("/家庭电影", "/收藏/电视剧")


def test_no_matching_mount_does_not_fall_back_to_another_drive(mock):
    mock(rows(storage(driver="BaiduNetdisk")))
    rejects(service.mounts(ADMIN, "quark"))


def test_reader_is_jailed_to_selected_directory_and_read_only(mock):
    calls = mock(None, None)
    path = "/家庭电影/纪录片"
    user, password = asyncio.run(service.reader(ADMIN, path))
    other_user, other_password = asyncio.run(service.reader(ADMIN, path))
    assert user and password and user != other_user and password != other_password
    assert calls[0].method == "POST" and calls[0].url.path == "/api/admin/user/create"
    assert json.loads(calls[0].content) == {
        "username": user, "password": password, "base_path": path, "role": 0, "permission": 256,
    }


@pytest.mark.parametrize("path", ["/", "//other", "/data/..", "relative"])
def test_reader_never_receives_access_to_an_unbounded_path(mock, path):
    rejects(service.reader(ADMIN, path))
    assert not mock()
