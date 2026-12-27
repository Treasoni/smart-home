"""TMDB setup diagnostics use only synthetic keys and local response doubles."""
import asyncio
import http.client
import json
import socket
import ssl
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app import fnos_proxy, setup_checks
from test_fnos_jobs import ADMIN, CONFIG, home
from test_fnos_quality import wall

KEY = "01bC" * 8
TOKEN = "test.access-token.sentinel"
PROXY = "http://10.4.5.6:7890"


def verify(value, proxy=""):
    return asyncio.run(setup_checks.verify("tmdb", {"TMDB_READ_TOKEN": value, "FNOS_PROXY": proxy}))


@pytest.fixture
def upstream(monkeypatch):
    connect = Mock()
    monkeypatch.setattr(fnos_proxy.http.client, "HTTPSConnection", connect)
    response = connect.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps({"results": [{"id": 42, "title": "样片", "adult": False}]}).encode()
    return connect


@pytest.mark.parametrize(("value", "expected"), [
    (KEY, KEY), (" api_key=" + KEY + "\n", KEY), ("API_KEY = " + KEY, KEY),
    (TOKEN, TOKEN), ("  bEaReR  " + TOKEN, TOKEN), ("Authorization: Bearer " + TOKEN, TOKEN),
])
def test_accepts_either_credential_and_saves_only_value(upstream, value, expected):
    assert setup_checks.draft("tmdb", {"TMDB_READ_TOKEN": value}, {}, False) == {"TMDB_READ_TOKEN": expected}
    assert verify(value) == "已获取 TMDB 中文周榜"
    assert upstream.call_count == 1 and upstream.call_args.args == ("api.themoviedb.org",)
    conn = upstream.return_value
    method, path = conn.request.call_args.args
    headers = conn.request.call_args.kwargs["headers"]
    assert method == "GET"
    base = "/3/trending/movie/week?language=zh-CN"
    if expected == KEY:
        assert path == base + "&api_key=" + KEY and "Authorization" not in headers
    else:
        assert path == base and headers["Authorization"] == "Bearer " + TOKEN
    conn.close.assert_called_once()


@pytest.mark.parametrize("value", [
    "", "Bearer ", "Bearer Bearer " + TOKEN, "api_key=" + TOKEN,
    "https://example.org/?api_key=" + KEY, "Bearer " + TOKEN + "\r\nInjected: true",
])
def test_invalid_paste_rejected_without_request(upstream, value):
    with pytest.raises(HTTPException) as error:
        verify(value)
    assert error.value.status_code == 422 and KEY not in error.value.detail and TOKEN not in error.value.detail
    upstream.assert_not_called()


@pytest.mark.parametrize(("status", "hint"), [
    (401, "401"), (403, "403"), (429, "429"), (503, "503"), (407, "代理"), (301, "重定向"), (404, "API 权限"),
])
def test_admin_http_hints_do_not_echo_upstream_or_follow_redirects(upstream, status, hint):
    response = upstream.return_value.getresponse.return_value
    response.status = status
    response.read.return_value = response.reason = KEY
    with pytest.raises(HTTPException) as error:
        verify(KEY)
    assert error.value.status_code == 422
    assert hint in error.value.detail and KEY not in error.value.detail
    response.read.assert_not_called()
    assert upstream.call_count == 1
    upstream.return_value.close.assert_called_once()


@pytest.mark.parametrize(("issue", "proxy", "hint"), [
    (socket.gaierror(TOKEN), "", "DNS"), (ssl.SSLCertVerificationError(TOKEN), "", "证书"),
    (ssl.SSLError(TOKEN), "", "TLS"), (TimeoutError(TOKEN), "", "超时"),
    (ConnectionRefusedError(TOKEN), "", "Docker"), (ConnectionRefusedError(TOKEN), PROXY, "通过代理"),
    (http.client.RemoteDisconnected(TOKEN), PROXY, "通过代理"),
    (TimeoutError(TOKEN), PROXY, "通过代理"),
])
def test_connection_hints_are_actionable_and_redacted(upstream, issue, proxy, hint):
    upstream.return_value.request.side_effect = issue
    with pytest.raises(HTTPException) as error:
        verify(TOKEN, proxy)
    assert error.value.status_code == (504 if isinstance(issue, TimeoutError) else 422)
    assert hint in error.value.detail and TOKEN not in error.value.detail and PROXY not in error.value.detail
    if proxy:
        upstream.return_value.set_tunnel.assert_called_once_with("api.themoviedb.org", 443)
    upstream.return_value.close.assert_called_once()


@pytest.mark.parametrize("body", [
    b"<html>login</html>", b'{"results":{}}', b'{"success":false,"results":[]}', b'{"results":[{}]}',
])
def test_protocol_failure_is_not_reported_as_auth_failure(upstream, body):
    upstream.return_value.getresponse.return_value.read.return_value = body
    with pytest.raises(HTTPException) as error:
        verify(KEY)
    assert "周榜数据" in error.value.detail


def test_empty_but_valid_list_accepts_credential(upstream):
    upstream.return_value.getresponse.return_value.read.return_value = b'{"results":[]}'
    assert verify(KEY) == "已连接 TMDB，当前电影周榜没有可展示的影片"


def test_check_uses_draft_or_saved_key_without_saving(wall, upstream):
    route = ADMIN + "/tmdb/test"
    old = wall.get(CONFIG).json()
    draft = dict(revision=old["revision"], tmdb_token="api_key=" + KEY)
    assert wall.post(route, json={"revision": old["revision"]}).status_code == 422
    response = wall.post(route, json=draft)
    assert response.status_code == 200 and KEY not in response.text
    assert wall.get(CONFIG).json() == old
    saved = wall.post(ADMIN + "/wall", json=draft)
    assert saved.json()["tmdb_enabled"] and KEY not in saved.text
    assert wall.post(route, json=draft).status_code == 409
    revision = saved.json()["revision"]
    assert wall.post(route, json=dict(revision=revision)).status_code == 200
    upstream.return_value.getresponse.return_value.status = 401
    failed = wall.post(ADMIN + "/wall", json=dict(revision=revision, tmdb_token=TOKEN))
    assert failed.status_code == 422 and "401" in failed.text and TOKEN not in failed.text
    assert wall.get(CONFIG).json() == saved.json()
