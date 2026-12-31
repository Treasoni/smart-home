"""No live provider or real keys. Exercise the authenticated API and pinned transport."""
import asyncio
import json
import socket
import ssl
from types import SimpleNamespace

import httpx2 as httpx
import pytest

from app import fnos_advisor as advisor, fnos_discovery as discovery, fnos_model as model, fnos_sites as sites, providers
from app.fnos_main import app
from test_fnos_jobs import ADMIN, SEARCH, admin, home

ROOT = "https://api.deepseek.com"
AI = ADMIN + "/sources/ai"
SECRET = "private-fake-model-token"
EDIT = dict(enabled=True, revision=1, key=SECRET, model="deepseek-flash", url=ROOT)
FENCE = chr(96) * 3


@pytest.fixture
def remote(monkeypatch):
    state = SimpleNamespace(requests=[], replies=[], dns=[])

    async def resolve(host, port, *, public_dns):
        assert port == 443 and not public_dns
        state.dns.append(host)
        return "203.0.113.2"

    def respond(request):
        assert request.url.host == "203.0.113.2"
        assert request.headers["host"] == request.extensions["sni_hostname"] == state.dns[-1]
        assert request.headers["authorization"] == "Bearer " + SECRET
        state.requests.append(request)
        reply = state.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(sites, "_resolve", resolve)
    monkeypatch.setattr(providers, "_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False))
    return state


def answer(text='{"index":0}'):
    return {"choices": [{"message": {"content": text, "reasoning_content": SECRET}}]}


@pytest.mark.parametrize("url,expected", [
    (ROOT, ROOT + "/chat/completions"), (ROOT + "/", ROOT + "/chat/completions"),
    (ROOT + "/v1", ROOT + "/v1/chat/completions"),
    ("https://API.DEEPSEEK.COM:443", ROOT + "/chat/completions"),
    ("https://api.openai.com", "https://api.openai.com/v1/chat/completions"),
    ("https://api.siliconflow.cn/v1/", "https://api.siliconflow.cn/v1/chat/completions"),
    ("https://custom.example/", "https://custom.example/v1/chat/completions"),
    ("https://custom.example/proxy/v1", "https://custom.example/proxy/v1/chat/completions"),
    ("https://custom.example/entry/", "https://custom.example/entry/"),
    (ROOT + "/chat/completions", ROOT + "/chat/completions"),
])
def test_chat_endpoint(url, expected):
    assert model.endpoint(url) == expected
    assert model.endpoint(expected) == expected


def test_deepseek_existing_settings_and_single_request(admin, remote):
    app.state.setup.save({discovery.AI: json.dumps({k: EDIT[k] for k in ("url", "model", "key")})})
    before = admin.get(SEARCH).json()
    assert before["discovery"]["ai"] == dict(url=ROOT, model=EDIT["model"], has_key=True, needs_confirmation=True)
    old = dict(EDIT, key="", revision=before["revision"])
    remote.replies.append(answer())
    assert admin.post(AI + "/test", json=old).json() == {"ok": True}
    request, = remote.requests
    assert request.method == "POST" and request.url.path == "/chat/completions"
    assert request.extensions["timeout"]["read"] > 12
    body = json.loads(request.content)
    assert body["model"] == "deepseek-flash"
    assert body["response_format"] == dict(type="json_object") and body["thinking"] == dict(type="disabled")
    assert json.loads(body["messages"][1]["content"]) == [{"kind": "json"}]
    assert SECRET not in str(body) and admin.get(SEARCH).json() == before
    for changed in [ROOT + "/v1", ROOT + "/chat/completions", "https://changed.example"]:
        for route in ("/models", "/test"):
            assert admin.post(AI + route, json=dict(old, url=changed)).status_code == 422
    assert len(remote.requests) == 1
    assert discovery.needs_confirmation(app.state.setup)
    admin.post(AI, json=old).raise_for_status()
    assert not discovery.needs_confirmation(app.state.setup)
    assert len(remote.requests) == 1


@pytest.mark.parametrize("url,expected", [
    (ROOT, "/models"), (ROOT + "/chat/completions", "/models"),
    ("https://api.openai.com", "/v1/models"),
    ("https://api.siliconflow.cn/v1", "/v1/models"),
    ("https://custom.example/prefix/v1/chat/completions/", "/prefix/v1/models"),
])
def test_list_requires_no_model_and_only_returns_distinct_ids(admin, remote, url, expected):
    remote.replies.append({"data": [
        {"id": "z/test", "owner": SECRET}, {"id": "a"}, {"id": "a"},
        {"id": "prefix-" + SECRET}, {"id": "https://example.test"}, {"id": "bad\nvalue"},
        {"id": "a" * 81}, {"name": SECRET}, {"id": 7}, "bad",
    ]})
    before = admin.get(SEARCH).json()
    r = admin.post(AI + "/models", json=dict(EDIT, model="", url=url))
    assert r.json() == {"models": ["a", "z/test"]} and SECRET not in r.text
    request, = remote.requests
    assert request.method == "GET" and request.url.path == expected and not request.content
    assert admin.get(SEARCH).json() == before


def test_list_reuses_saved_credential_without_resubmitting_it(admin, remote):
    revision = admin.post(AI, json=EDIT).json()["revision"]
    remote.replies.append({"data": [{"id": "known"}]})
    response = admin.post(AI + "/models", json=dict(EDIT, revision=revision, key="", model=""))
    assert response.json() == {"models": ["known"]} and len(remote.requests) == 1


@pytest.mark.parametrize("route", ["/models", "/test"])
def test_invalid_requests_and_stale_session_do_not_call_network(admin, remote, route):
    for extra in [{"url": "http://api.deepseek.com"}, {"url": "https://api.deepseek.com/?secret=1"},
                  {"url": "https://api.deepseek.com/x/../v1"}, {"url": "https://localhost"},
                  {"key": ""}, {"key": "Bearer " + SECRET}, {"enabled": False}]:
        assert admin.post(AI + route, json=EDIT | extra).status_code == 422
    assert admin.post(AI + route, json=dict(EDIT, revision=0)).status_code == 409
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.post(AI + route, json=EDIT).status_code == 401
    assert not remote.dns


def test_listing_not_allowed_for_arbitrary_paths_or_credential_queries(admin, remote):
    result = admin.post(AI + "/models", json=dict(EDIT, url="https://custom.example/private"))
    assert result.status_code == 422 and "直接填写" in result.json()["detail"]
    for url, opts in [(ROOT + "/models?x=y", {}), (ROOT + "/other", {}),
                      (ROOT + "/models", {"payload": {}}), (ROOT + "/models", {"public_dns": True}),
                      (ROOT + "/models", {"tvbox_http": True})]:
        with pytest.raises(ValueError):
            asyncio.run(sites.fetch(url, token=SECRET, model_listing=True, **opts))
    assert not remote.dns


@pytest.mark.parametrize("status,hint", [
    (301, "跳转"), (400, "模型"), (401, "密钥"), (402, "余额"), (403, "权限"), (404, "模型"),
    (405, "请求方式"), (422, "模型"), (429, "频率"), (500, "上游"), (503, "上游"),
])
@pytest.mark.parametrize("route", ["/models", "/test"])
def test_status_not_remote_message_is_exposed(admin, remote, status, hint, route):
    remote.replies.append(httpx.Response(status, json={"error": SECRET}, headers={"location": "https://bad.example"}))
    r = admin.post(AI + route, json=EDIT)
    assert r.status_code == 422 and hint in r.json()["detail"] and str(status) in r.text
    assert SECRET not in r.text and "bad.example" not in r.text and len(remote.requests) == 1


@pytest.mark.parametrize("exc,hint", [
    (sites.VirtualHost(SECRET), "虚拟地址"), (sites.NonPublicHost(SECRET), "非公网"),
    (socket.gaierror(SECRET), "DNS"), (ssl.SSLError(SECRET), "证书"),
    (httpx.ConnectError(SECRET), "网络"), (httpx.ReadTimeout(SECRET), "超时"),
])
def test_stage_diagnostics_private(admin, remote, monkeypatch, exc, hint):
    async def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(sites, "_resolve", fail)
    r = admin.post(AI + "/test", json=EDIT)
    assert r.status_code == 422 and hint in r.json()["detail"] and SECRET not in r.text
    assert not remote.requests


def test_model_list_is_optional_and_repeatable_only_on_manual_request(admin, remote):
    remote.replies += [{"data": [None]}, {"bad": SECRET}, answer(FENCE + 'json\n{"index":0}\n' + FENCE)]
    for _ in range(2):
        r = admin.post(AI + "/models", json=EDIT)
        assert r.status_code == 422 and "直接填写" in r.json()["detail"] and SECRET not in r.text
    assert admin.post(AI + "/test", json=EDIT).json() == {"ok": True}
    assert len(remote.requests) == 3


@pytest.mark.parametrize("content", ["", '{"index":1}', '[{"index":0}]', 'invalid', '{}{}',
                                      FENCE + 'json\n{"index":0}\n' + FENCE + '\nUnexpected text'])
def test_reject_wrong_chat_response_without_retry(admin, remote, content):
    remote.replies.append(answer(content))
    r = admin.post(AI + "/test", json=EDIT)
    assert r.status_code == 422 and "格式不兼容" in r.json()["detail"] and SECRET not in r.text
    assert len(remote.requests) == 1


def test_non_deepseek_custom_unchanged_and_batch_timeout_preserved(remote):
    remote.replies.append(answer())
    result = asyncio.run(advisor._chat(dict(EDIT, url="https://custom.example/proxy"), "test", [], batch=True))
    assert result == {"index": 0}
    req, = remote.requests
    assert req.url.path == "/proxy" and set(json.loads(req.content)) == {"model", "messages"}
    assert req.extensions["timeout"]["read"] >= 40
