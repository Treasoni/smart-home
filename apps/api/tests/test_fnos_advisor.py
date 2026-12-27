import asyncio
import json

import pytest

from app import fnos_advisor as advisor, fnos_sites, fnos_sources
from app.fnos_catalog import Card

AI = {"url": "https://ai.example.org/v1/chat/completions", "key": "private-key", "model": "test-model"}
CATALOG = "https://catalog.example.org/sources.json"
SITE = "https://search.example.org/lookup"
CARD = Card(id="sample-orbit", title="回声航线", kind="tv", year="2026", season=2, episode=13)
URL = "https://pan.quark.cn/s/share_secret"
SHARE = fnos_sources.manual(CARD, URL, "回声航线 2026 S02E13", ["私有路径/回声航线 2026 S02E13 4K.mkv"], "ABCD")


@pytest.fixture
def peer(monkeypatch):
    calls, replies = [], []

    async def fetch(url, *, payload=None, token=""):
        calls.append((url, payload, token))
        result = replies.pop(0)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, bytes):
            return result
        if payload:
            result = {"choices": [{"message": {"content": json.dumps(result)}}]}
        return json.dumps(result).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    return calls, replies


def test_choose_exposes_no_raw_form_values(peer):
    calls, replies = peer
    replies.append({"index": 1})
    options = [{"kind": "html", "parameter": "hidden_account", "url": SITE},
               {"kind": "html", "parameter": "KW", "value": "private input"}]
    assert asyncio.run(advisor.choose(AI, options)) == 1
    (url, payload, token), = calls
    assert url == AI["url"] and token == AI["key"] and payload["model"] == AI["model"]
    assert json.loads(payload["messages"][1]["content"]) == [{"kind": "html", "parameter": "other"},
                                                             {"kind": "html", "parameter": "kw"}]
    assert all(s not in str(payload) for s in (SITE, AI["key"], "hidden_account", "private input"))


@pytest.mark.parametrize("answer", [
    {"index": True}, {"index": -1}, {"index": 1}, {"index": "0"}, {"index": 0.0}, {"index": None},
    {"index": 0, "reason": "未经审核的文字"}, [0], b"{}", b"{", b'{"choices":[]}', TimeoutError("secret"),
    ValueError("secret"), b'{"choices":[{"message":{"content":null}}]}',
])
def test_invalid_selection_or_unavailable_ai_falls_back_to_local_behavior(peer, answer):
    calls, replies = peer
    replies.extend([answer, answer])
    assert asyncio.run(advisor.choose(AI, [{"kind": "html", "parameter": "q"}])) is None
    assert asyncio.run(advisor.recommend(AI, CARD, [SHARE])) is None
    assert len(calls) == 2


def test_candidate_privacy_and_eligible_indices(peer):
    calls, replies = peer
    items = [SHARE.model_copy(update={"verdict": "invalid"}), SHARE.model_copy(update={"expires_at": 1}), SHARE]
    before = [c.model_dump() for c in items]
    replies.append({"index": 0})
    selected, reason = asyncio.run(advisor.recommend(AI, CARD, items))
    assert selected == 2 and "标有目标年份" in reason and "目标季集" in reason and "UHD" in reason
    assert [c.model_dump() for c in items] == before
    (_, payload, _), = calls
    assert all(s not in str(payload) + reason for s in (AI["key"], CARD.title, "S02E13", "2026",
                                                       SHARE.code, SHARE.url, "share_secret", "私有路径"))
    assert json.loads(payload["messages"][1]["content"]) == [
        {"drive": "quark", "year_match": True, "episode_match": True, "quality": "UHD", "manifest": True},
    ]


def test_no_model_call_when_disabled_or_no_viable_choices(peer):
    calls, _ = peer
    assert asyncio.run(advisor.choose(AI, [])) is None
    assert asyncio.run(advisor.recommend(AI, CARD, [SHARE.model_copy(update={"verdict": "invalid"})])) is None
    assert asyncio.run(advisor.recommend({}, CARD, [SHARE])) is None
    plugins = asyncio.run(advisor.discover(None, "", CARD.title))
    assert plugins and all(row["kind"] == "plugin" and row["plugin"] and not row["url"] for row in plugins)
    assert calls == []


def test_ignore_quality_of_other_episodes_in_a_bundle(peer):
    calls, replies = peer
    item = SHARE.model_copy(update={"files": ["回声航线 2026 S02E14 4K.mkv", "回声航线 2026 S02E13 1080p.mkv"]})
    replies.append({"index": 0})
    _, reason = asyncio.run(advisor.recommend(AI, CARD, [item]))
    assert "UHD" not in reason and "HD" in reason
    assert "UHD" not in str(calls)


def test_model_can_only_reorder_existing_same_site_forms(peer):
    calls, replies = peer
    replies.extend([
        b'<form action="/first"><input name="s"></form><form action="/second"><input name="kw"></form>',
        {"index": 1}, f'<a href="{URL}">{CARD.title} 2026 S02E13</a>'.encode(),
    ])
    rule, results = asyncio.run(fnos_sites.probe(CARD, SITE, "auto", advisor=lambda opts: advisor.choose(AI, opts)))
    assert rule == {"kind": "html", "url": "https://search.example.org/second", "parameter": "kw"}
    assert len(results) == 1 and results[0].verdict == "review" and results[0].url == URL
    assert calls[0][1:] == calls[2][1:] == (None, "")
    assert calls[1][0] == AI["url"] and calls[1][2] == AI["key"]
    assert "search.example.org" not in str(calls[1]) and CARD.title not in str(calls[1])


def test_only_valid_declarative_proposals_returned_no_probe_or_secret_leak(peer):
    calls, replies = peer
    replies.extend([{"sources": [
        None, {}, {"kind": "plugin", "plugin": "../foo"}, {"url": "http://example.org"},
        {"url": "https://localhost/"}, {"url": SITE + "?password=123"}, {"url": 12},
        {"url": SITE, "parameter": "pwd="}, {"url": SITE, "kind": ["html"]}, {"url": SITE, "kind": "js"},
        {"url": SITE, "name": "测试站", "script": "untrusted", "parameter": "q", "kind": "json", "enabled": True},
        {"url": SITE, "parameter": "q"}, {"kind": "plugin", "plugin": "panta"},
    ]}, {"sources": [
        {"url": "https://ai.example.org/private%2Dkey"}, {"url": "https://ai.example.org/private-key"},
        {"url": "https://other.example.org", "name": "untrusted", "reason": "untrusted"},
    ]}])
    results = asyncio.run(advisor.discover(AI, CATALOG, CARD.title))
    assert len(results) == 3 and results[0]["name"] == "测试站" and results[0]["kind"] == "json"
    assert results[1]["plugin"] == "panta" and results[2]["name"] == "other.example.org"
    assert all(set(row) == {"name", "url", "kind", "plugin", "parameter", "reason"} for row in results)
    assert "untrusted" not in str(results) and AI["key"] not in str(results)
    assert len(calls) == 2 and calls[0] == (CATALOG, None, "")
    url, payload, token = calls[1]
    assert url == AI["url"] and token == AI["key"]
    assert all(s not in str(payload) for s in (CARD.title, AI["key"], CATALOG, SITE, "untrusted"))


def test_catalog_bound_and_ai_downgrade(peer):
    calls, replies = peer
    replies.extend([[{"url": SITE + str(i)} for i in range(50)], TimeoutError("private-key")])
    results = asyncio.run(advisor.discover(AI, CATALOG, CARD.title))
    assert len(results) == 10 and all("AI 暂不可用" in item["reason"] for item in results)
    assert AI["key"] not in str(results) and len(calls) == 2


@pytest.mark.parametrize("data", [b"{}", {"sources": [None, "bad"]}, [], b"not JSON", OSError("private-key")])
def test_invalid_catalog_distinct_from_model_error(peer, data):
    calls, replies = peer
    replies.extend([data, ValueError("private-key")])
    with pytest.raises(advisor.DiscoveryError, match="共享目录") as catalog:
        asyncio.run(advisor.discover(AI, CATALOG, CARD.title))
    with pytest.raises(advisor.DiscoveryError, match="AI 推荐") as model:
        asyncio.run(advisor.discover(AI, "", CARD.title))
    assert len(calls) == 2 and AI["key"] not in str(catalog.value) + str(model.value)


def test_block_unapproved_destinations_before_fetch(peer):
    calls, _ = peer
    with pytest.raises(ValueError, match="共享目录"):
        asyncio.run(advisor.discover(None, "https://127.0.0.1/", CARD.title))
    assert asyncio.run(advisor.recommend(AI | {"url": "http://example.org"}, CARD, [SHARE])) is None
    assert calls == []


def test_cancellation_is_not_converted_to_a_model_failure(peer):
    calls, replies = peer
    replies.append(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(advisor.recommend(AI, CARD, [SHARE]))
