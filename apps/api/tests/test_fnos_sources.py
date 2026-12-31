import asyncio
import json
import time
from types import SimpleNamespace

import httpx2 as httpx
import pytest

from app import fnos_sources as sources
from app.fnos_catalog import Card

MOVIE = Card(id="sample-tide", kind="movie", year="2026", title="潮汐邮局")
EPISODE = Card(id="sample-orbit", kind="tv", year="2026", title="回声航线", season=2, episode=13)
SERIES = EPISODE.model_copy(update={"season": None, "episode": None})
SERVICE = "https://search.test/pansou/"
SHARE = "https://pan.quark.cn/s/abcdef"
TOKEN = "private-token"


@pytest.fixture
def index(monkeypatch):
    requests = []
    replies = []

    def respond(request):
        requests.append(request)
        response = replies.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, httpx.Response):
            return response
        return httpx.Response(200, json=response)

    original = httpx.AsyncClient

    def client(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        assert kwargs["timeout"].read <= 5
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return requests, replies


def test_search_bounded_and_deduplicated_by_provider_and_share_id(index):
    requests, replies = index
    files = [{"path": "潮汐邮局 (2026)/潮汐邮局 2026.mkv"}]
    replies.append({"code": 0, "data": {"merged_by_type": {
        "quark": [
            {"url": SHARE + "?tracking=1", "note": MOVIE.title},
            {"url": SHARE + "/?pwd=Ab13", "note": "潮汐邮局 2026 提取码：Ab13", "files": files},
            {"url": SHARE + "other", "note": "其他影片 2026"},
            {"url": SHARE + "old", "note": "潮汐邮局 2019"},
        ],
        "115": [{"url": "https://115.com/s/abcdef", "note": MOVIE.title}],
        "baidu": [{"url": SHARE, "note": MOVIE.title}],
    }}})
    items = asyncio.run(sources.search(MOVIE, SERVICE, TOKEN))
    assert len(items) == 2 and all(c.verdict == "review" for c in items)
    quark, cloud = items
    assert quark.key != cloud.key
    assert quark.code == "Ab13" and quark.url == SHARE and quark.files == [files[0]["path"]]
    assert "Ab13" not in quark.label and "abcdef" not in repr(quark)
    assert sources.Candidate.model_validate_json(quark.model_dump_json()) == quark
    request, = requests
    assert request.method == "POST" and str(request.url) == SERVICE + "api/search"
    assert request.headers["authorization"] == "Bearer " + TOKEN
    assert request.extensions["timeout"]["read"] == 5
    assert json.loads(request.content) == {"kw": MOVIE.title, "res": "merge",
                                           "cloud_types": ["baidu", "quark", "aliyun", "115"]}


def test_drive_filter_sent_to_index_and_plugin_without_dropping_revocations(index):
    requests, replies = index
    batch = sources.SeriesBatch()
    drives = ("115", "baidu")
    replies.extend([{"merged_by_type": {
        "115": [{"url": "https://115.com/s/abcdef", "note": MOVIE.title}],
        "quark": [{"url": SHARE, "note": MOVIE.title}, {"url": SHARE + "old", "expired": True}],
    }}, {"total": 0}])
    found = asyncio.run(sources.search(MOVIE, SERVICE, TOKEN, drives=drives, batch=batch))
    assert {c.key for c in found} == {"115:abcdef", "quark:abcdef"}
    assert found.withdrawn == {"quark:abcdefold"}
    assert asyncio.run(sources.search(MOVIE, SERVICE, TOKEN, drives=drives, batch=batch, plugin="test_site")) == []
    assert asyncio.run(sources.search(MOVIE, SERVICE, TOKEN, drives=drives, batch=batch)) == found
    primary, plugin = [json.loads(request.content) for request in requests]
    assert primary == {"kw": MOVIE.title, "res": "merge", "cloud_types": list(drives)}
    assert plugin == primary | {"src": "plugin", "plugins": ["test_site"]}


@pytest.mark.parametrize("drives", [(), ("unknown",), ("115", "115"), ("baidu", "invalid"), (115,)])
def test_invalid_drive_groups_do_not_send_a_request(index, drives):
    with pytest.raises(ValueError, match="网盘类型"):
        asyncio.run(sources.search(MOVIE, SERVICE, TOKEN, drives=drives))
    assert not index[0]


def test_series_batch_reuses_raw_responses_per_drive_group_with_separate_deadlines(index, monkeypatch):
    requests, replies = index
    clock = 100
    monkeypatch.setattr(sources, "time", SimpleNamespace(monotonic=lambda: clock, time=time.time))
    batch = sources.SeriesBatch()
    earlier = EPISODE.model_copy(update={"episode": 12})
    preferred = ("115", "baidu")
    fallback = ("quark", "aliyun")
    replies.extend([{"merged_by_type": {"115": [
        {"url": "https://115.com/s/season", "note": "回声航线 S02E12"},
    ]}}, {"merged_by_type": {"quark": [{"url": SHARE, "note": "回声航线 S02E13"}]}}, {"total": 0}])

    def search(card, drives):
        return asyncio.run(sources.search(card, SERVICE, TOKEN, drives=drives, batch=batch))

    assert search(EPISODE, preferred) == []
    clock += 5
    assert search(EPISODE, fallback)[0].url == SHARE
    assert search(earlier, preferred[::-1])[0].key == "115:season"
    assert search(earlier, fallback) == []
    assert len(requests) == 2
    clock += 25
    assert search(earlier, preferred) == []
    assert search(EPISODE, fallback)[0].url == SHARE
    assert [json.loads(req.content)["cloud_types"] for req in requests] == [
        list(preferred), list(fallback), list(preferred),
    ]


def test_series_batch_limits_drive_groups_and_does_not_mix_series_or_empty_results(index):
    requests, replies = index
    batch = sources.SeriesBatch()
    replies.extend([{"total": 0}] * 6)
    for card, drives in [(EPISODE, None), (EPISODE, None), (EPISODE, ("115",)), (EPISODE, ("quark",)),
                         (EPISODE, None), (MOVIE, None), (EPISODE, None)]:
        assert asyncio.run(sources.search(card, SERVICE, TOKEN, batch=batch, drives=drives)) == []
    assert len(requests) == 6


def test_ignore_expired_invalid_and_echoed_credentials(index):
    requests, replies = index
    bad = [
        {"valid": False}, {"status": "expired"}, {"expired": True}, {"expires_at": 1},
        {"expires_at": "2000-01-01T00:00:00+00:00"}, {"expires_at": "bad"},
        {"note": "潮汐邮局 已失效"}, {"url": SHARE + "?pwd=private%2Dtoken"},
        {"note": "潮汐邮局 " + TOKEN}, {"password": TOKEN}, {"files": ["潮汐邮局 " + TOKEN + ".mp4"]},
        {"files": [None]}, {"files": ["无关.mkv"]}, {"files": ["潮汐邮局.2026.mkv"] * 101},
    ]
    replies.append({"merged_by_type": {"quark": [
        {"note": MOVIE.title, "url": SHARE + str(i)} | row for i, row in enumerate(bad)
    ]}})
    assert asyncio.run(sources.search(MOVIE, SERVICE, TOKEN)) == []
    assert len(requests) == 1


def test_empty_search_and_per_drive_limits(index):
    requests, replies = index
    replies.append({"total": 0})
    assert asyncio.run(sources.search(MOVIE, SERVICE, "")) == []
    assert "authorization" not in requests[0].headers
    replies.append({"merged_by_type": {"quark": [{"note": MOVIE.title, "url": SHARE + str(i)}
                                                   for i in range(120)]}})
    assert len(asyncio.run(sources.search(MOVIE, SERVICE, ""))) == 8


def test_duplicate_shares_respect_earliest_deadline_and_revocation(index):
    _, replies = index
    future = int(time.time()) + 600
    share = {"note": MOVIE.title, "url": SHARE}
    other = {"note": MOVIE.title, "url": SHARE + "b"}
    replies.append({"merged_by_type": {"quark": [
        share | {"expires_at": future * 1000}, share | {"expires_at": future + 10}, share,
        other, other | {"expired": True}, other,
    ]}})
    result, = asyncio.run(sources.search(MOVIE, SERVICE, ""))
    assert result.expires_at == future
    assert sources.manual(MOVIE, SHARE, "潮汐邮局", []).expires_at is None


def test_episode_filename_and_long_relative_path_remain_readable():
    path = "归档/" * 40 + "回声航线第2季第13集.mkv"
    candidate = sources.manual(EPISODE, SHARE, "回声航线S02E13 (2026)", [path])
    assert candidate.verdict == "review"
    assert candidate.files == [path]
    assert "文件名符合" in candidate.reason


@pytest.mark.parametrize("url", [
    "http://pan.quark.cn/s/test", "https://pan.quark.cn.invalid/s/test", "https://pan.quark.cn:443/s/test",
    "https://pan.quark.cn@untrusted.test/s/test", "https://115.com/s/../link", "https://127.0.0.1/s/test",
    SHARE + "?pwd=abcd&pwd=conflict", SHARE + "?pwd=wrong!",
])
def test_bad_share_is_never_fetched(index, url):
    with pytest.raises(ValueError):
        sources.manual(MOVIE, url, MOVIE.title, [])
    assert index[0] == []


@pytest.mark.parametrize("url", [
    "", "ftp://search.test", "https://user:secret@search.test", SERVICE + "?token=test",
    SERVICE + "#settings", "http://169.254.169.254", "http://0.0.0.0", "http://224.0.0.2",
])
def test_bad_service_never_receives_title(index, url):
    with pytest.raises(ValueError):
        asyncio.run(sources.search(MOVIE, url, TOKEN))
    assert index[0] == []


def test_failed_search_is_not_reported_as_empty(index):
    requests, replies = index
    replies.extend([
        httpx.Response(302, headers={"location": "https://other.test/"}),
        {"code": 403, "message": TOKEN, "data": {"total": 0}},
        {"data": {"merged_by_type": "invalid"}},
        httpx.Response(200, content=b'{"total":0}' + b" " * 1024 * 1024),
        httpx.ReadTimeout(TOKEN),
    ])
    for expected in [ValueError] * 4 + [TimeoutError]:
        with pytest.raises(expected) as raised:
            asyncio.run(sources.search(MOVIE, SERVICE, TOKEN))
        assert TOKEN not in str(raised.value)
    assert len(requests) == 5 and all(req.url.host == "search.test" for req in requests)


@pytest.mark.parametrize("target,label,files", [
    (MOVIE, "潮汐邮局 2015", []),
    (MOVIE, "潮汐邮局 2026", ["潮汐邮局.2015.mp4"]),
    (MOVIE, "潮汐邮局", ["潮汐邮局.花絮.mp4", "潮汐邮局.srt"]),
    (MOVIE, "潮汐邮局", ["潮汐邮局 S01E01.mp4"]),
    (EPISODE, "回声航线 S01E13", []),
    (EPISODE, "回声航线", ["回声航线.2026.S01E13.mkv", "回声航线.2026.S02E12.mp4"]),
    (EPISODE, "回声航线", ["回声航线 第1季第13集.avi"]),
])
def test_manual_conflicts_are_rejected(target, label, files):
    assert sources.manual(target, SHARE, label, files).verdict == "invalid"


def test_only_explicit_simulated_targets_can_match_automatically(index):
    for card in (MOVIE, EPISODE):
        item = sources.simulated(card)
        assert item.verdict == "exact" and item.files and not item.url
        assert sources.manual(card, SHARE, item.label, item.files).verdict == "review"
        assert sources.manual(card, SHARE, item.label, []).verdict == "review"
    assert "S02E13" in sources.simulated(EPISODE).files[0]
    assert sources.simulated(SERIES).verdict == "review"
    assert sources.simulated(MOVIE.model_copy(update={"year": ""})).verdict == "review"
    assert index[0] == []


def test_original_title_is_a_review_only_fallback_on_indexed_files(index):
    requests, replies = index
    card = Card(id="movie-27205", title="盗梦空间", kind="movie", year="2010")
    rows = [
        {"note": "盗梦空间 2010", "files": ["Inception.2010.2160p.mkv"]},
        {"note": "盗梦空间 2008", "files": ["Inception.2010.2160p.mkv"]},
        {"note": "盗梦空间 2010", "files": ["Inception.2011.2160p.mkv"]},
        {"note": "盗梦空间 2010", "files": ["Inception.2010.S01E03.4k.mkv"]},
        {"note": "盗梦空间 2010", "files": ["Inception.2010.trailer.4k.mkv"]},
        {"note": "盗梦空间 2010", "files": ["Inception.2010.2160p.mkv"], "expired": True},
        {"note": "稻梦空尖 2010", "files": ["稻梦空尖.2010.2160p.mkv"], "original": "稻梦空尖"},
        {"note": "盗梦空间 2010", "files": ["u09x8we.2010.2160p.mkv"], "original_title": "u09x8we"},
    ]
    replies.append({"merged_by_type": {"quark": [dict(row, url=SHARE + str(i)) for i, row in enumerate(rows)]}})
    batch = sources.SeriesBatch()
    assert asyncio.run(sources.search(card, SERVICE, TOKEN, batch=batch)) == []
    result = asyncio.run(sources.search(card, SERVICE, TOKEN, batch=batch, original="Inception"))
    assert result.withdrawn == {"quark:abcdef5"}
    item, = result
    assert item.verdict == "review" and item.key == "quark:abcdef0" and item.qualities == ["4k"]
    assert asyncio.run(sources.search(card, SERVICE, TOKEN, batch=batch)) == []
    request, = requests
    assert json.loads(request.content)["kw"] == card.title
    assert b"Inception" not in request.content


def test_concurrent_original_titles_are_request_scoped(monkeypatch):
    started = asyncio.Event()
    second = asyncio.Event()

    async def respond(request):
        name = json.loads(request.content)["kw"]
        if name == "甲片":
            started.set()
            await second.wait()
        else:
            await started.wait()
            second.set()
        return httpx.Response(200, json={"merged_by_type": {"quark": [
            {"url": SHARE + title, "note": name, "files": [title + ".2026.1080p.mkv"]}
            for title in ("Alpha", "Beta")
        ]}})

    monkeypatch.setattr(sources.providers, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)))

    async def run():
        a = Card(id="movie-31", title="甲片", kind="movie", year="2026")
        b = Card(id="movie-32", title="乙片", kind="movie", year="2026")
        return await asyncio.gather(sources.search(a, SERVICE, TOKEN, original="Alpha"),
                                    sources.search(b, SERVICE, TOKEN, original="Beta"))

    first, second_items = asyncio.run(run())
    assert [r.key for r in first] == ["quark:abcdefAlpha"]
    assert [r.key for r in second_items] == ["quark:abcdefBeta"]
