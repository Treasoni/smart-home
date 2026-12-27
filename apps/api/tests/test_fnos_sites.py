import asyncio
import json

import httpx2 as httpx
import pytest

from app import fnos_sites as sites
from app.fnos_catalog import Card

URL = "https://search.example/find"
SHARE = "https://pan.quark.cn/s/abcdefgh"
CARD = Card(id="sample-orbit", title="回声航线", kind="tv", season=2, episode=13, year="2026")
NOTE = "回声航线 S02E13 (2026)"
RULE = {"url": URL, "parameter": "wd", "kind": "json"}


@pytest.fixture
def network(monkeypatch):
    seen, answers, requests, responses = [], ["8.8.8.8"], [], []
    original = httpx.AsyncClient

    async def resolve(loop, host, port, **kwargs):
        seen.append((host, port))
        return [(0, 0, 0, "", (answer, port)) for answer in answers]

    def respond(request):
        requests.append(request)
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        if isinstance(result, str):
            return httpx.Response(200, text=result)
        return httpx.Response(200, json=result)

    def client(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        assert kwargs["headers"]["Accept-Encoding"] == "identity"
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", client)
    return seen, answers, requests, responses


@pytest.mark.parametrize("url", [
    "http://search.example", "https://127.0.0.1", "https://127.1", "https://[::1]", "https://localhost",
    "https://printer.local", "https://foo.internal", "https://foo.home.arpa", "https://foo.onion",
    URL + "?key=x", URL + "#page", URL + "?", "https://test.example:9999", "https://test.example:0443",
    "https://example.example:443@search.example", "https://search.example//other", "https://user:pw@host.example",
    "https://user%40origin.example", "https://host.example\\@other.example", URL + "\r\nHost: other.example",
    URL + "/\udfff", URL + "/\u202eabc",
])
def test_reject_untrusted_endpoints_before_dns(network, url):
    with pytest.raises(ValueError):
        asyncio.run(sites.probe(CARD, url, "auto"))
    assert network[0] == []
    assert sites.public_url("https://SEARCH.example:443/find") == URL


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.7", "169.254.169.254", "100.100.100.200", "0.0.0.0", "239.1.2.3",
    "168.63.129.16", "::ffff:127.0.0.1", "64:ff9b::a00:1", "2002:7f00:1::", "ff02::1", "fe80::42", "fd00::1",
])
def test_reject_entire_mixed_dns_answer(network, ip):
    seen, answers, requests, _ = network
    answers.append(ip)
    with pytest.raises(ValueError):
        asyncio.run(sites.fetch(URL))
    assert seen == [("search.example", 443)]
    assert not requests


@pytest.mark.parametrize("ip", ["8.8.8.8", "2001:4860:4860::8888"])
def test_bind_validated_address_and_keep_tls_name(network, ip):
    seen, answers, requests, responses = network
    answers[:] = [ip]
    responses.append([{"name": NOTE, "link": SHARE}])
    item, = asyncio.run(sites.search(CARD, RULE))
    assert item.url == SHARE
    assert seen == [("search.example", 443)]
    request, = requests
    assert request.method == "GET" and request.url.host == ip and request.url.path == "/find"
    assert request.headers["host"] == request.extensions["sni_hostname"] == "search.example"
    assert request.url.params == httpx.QueryParams({"wd": CARD.title})
    assert "authorization" not in request.headers and "cookie" not in request.headers


def test_ai_only_header_and_no_cross_request_credentials(network):
    seen, _, requests, responses = network
    for url, kwargs in [(URL, {"token": "s"}), (URL + "?kw=q", {"payload": {}}),
                        (URL, {"payload": {}, "token": "a\r\nb"})]:
        with pytest.raises(ValueError):
            asyncio.run(sites.fetch(url, **kwargs))
    assert not seen
    responses.extend([{"ok": True}, []])
    payload = {"model": "sample"}
    assert json.loads(asyncio.run(sites.fetch(URL, payload=payload, token="private"))) == {"ok": True}
    assert asyncio.run(sites.search(CARD, RULE)) == []
    ai, index = requests
    assert ai.method == "POST" and ai.headers["authorization"] == "Bearer private"
    assert json.loads(ai.content) == payload and "authorization" not in index.headers


def test_network_and_search_format_failures(network):
    _, _, requests, responses = network
    responses.extend([
        httpx.Response(302, headers={"location": "https://another.example/"}), httpx.Response(429),
        httpx.Response(200, headers={"content-encoding": "gzip"}),
        httpx.Response(200, content=b"[]" + b" " * sites.providers.MAX_BYTES),
        "<html>login</html>", {"error": "please login"}, {"data": "private"},
        httpx.ConnectError("private"), httpx.ReadTimeout("private"),
    ])
    total = len(responses)
    for error in [ValueError] * (total - 1) + [TimeoutError]:
        with pytest.raises(error) as raised:
            asyncio.run(sites.search(CARD, RULE))
        assert "private" not in str(raised.value)
    assert len(requests) == total


def test_standard_json_only_keeps_evidence_in_matching_shares(network):
    _, _, requests, responses = network
    rows = [
        {"name": "回声航线 S01E13", "url": SHARE + "a"}, {"name": NOTE + " 预告", "url": SHARE + "b"},
        {"name": NOTE, "url": SHARE + "c", "expired": True}, {"name": NOTE, "url": SHARE + "d", "expires_at": 1},
        {"name": NOTE, "url": "https://invalid.example/s/abc"}, {"url": SHARE + "e"},
        {"title": NOTE, "share_url": SHARE, "pwd": "ABC1", "files": [{"path": NOTE + ".mkv"}]},
        {"note": NOTE, "link": SHARE + "?tracking=abcd"},
    ]
    responses.append({"data": {"results": rows}})
    rule, items = asyncio.run(sites.probe(CARD, URL, "auto"))
    item, = items
    assert rule == {"url": URL, "parameter": "q", "kind": "json"}
    assert item.label == NOTE and item.url == SHARE and item.code == "ABC1"
    assert item.files == [NOTE + ".mkv"] and item.verdict == "review" and len(requests) == 1


def test_public_same_origin_form_detection_and_pinned_rule(network):
    _, _, requests, responses = network
    forms = """
    <form action='//external.example/search'><input type=search name=external></form>
    <form method=post action=/write><input type=search name=write></form>
    <form action='/find?auth=private'><input type=search name=private></form>
    <form action=/login><input name=email><input type=password name=password></form>
    <form action='/a'><input name=kw></form><form action='/b'><input name=title type=search></form>
    """
    answers = f"""
    <script>var a='<a href="{SHARE}1">{NOTE}</a>'</script>
    <a href="{SHARE}2">错误影片</a>
    <li>{NOTE} <a href="{SHARE}">下载</a> 提取码：Az12</li>
    <a href="https://115.com/s/1234?password=BBB"><b>{NOTE}</b></a>
    <p><a href="{SHARE}3">回声航线 S02E12</a></p>
    <a href="https://other.example/deep">{NOTE}</a>
    """
    responses.extend([forms, answers, forms])

    async def advisor(options):
        assert options == [{"kind": "html", "parameter": name} for name in ("kw", "title")]
        return 1

    rule, items = asyncio.run(sites.probe(CARD, URL, "auto", advisor=advisor))
    assert rule == {"url": "https://search.example/b", "kind": "html", "parameter": "title"}
    assert [(c.key, c.code) for c in items] == [("quark:abcdefgh", "Az12"), ("115:1234", "BBB")]
    assert asyncio.run(sites.search(CARD, rule)) == []
    assert [r.url.path for r in requests] == ["/find", "/b", "/b"]
    assert requests[1].url.params["title"] == CARD.title


def test_unsupported_advisor_and_no_match_have_limited_search_budget(network):
    _, _, requests, responses = network
    responses.extend(["<form action=/a><input name=s></form>", "<html></html>", "<html></html>"])

    async def advisor(options):
        return "https://bad.example/"

    _, items = asyncio.run(sites.probe(CARD, URL, "html", advisor=advisor))
    assert items == []
    assert [r.url.path for r in requests] == ["/find", "/a", "/find"]


def test_explicit_parameter_single_get_and_bad_parameters_do_not_reach_network(network):
    _, _, requests, responses = network
    responses.append({"items": []})
    rule, items = asyncio.run(sites.probe(CARD, URL, "auto", "wd"))
    assert rule == RULE and items == []
    for parameter in ("token=x", "kw&key", "a" * 33):
        with pytest.raises(ValueError):
            asyncio.run(sites.probe(CARD, URL, "auto", parameter))
    assert len(requests) == 1


def test_required_get_parameter_falls_back_only_during_probe(network):
    _, _, requests, responses = network
    responses.extend([httpx.Response(422), httpx.Response(400), [{"url": SHARE, "title": NOTE}], httpx.Response(422)])
    rule, items = asyncio.run(sites.probe(CARD, URL, "json"))
    assert [c.label for c in items] == [NOTE]
    assert rule == {**RULE, "parameter": "keyword"}
    with pytest.raises(ValueError):
        asyncio.run(sites.search(CARD, rule))
    assert [next(iter(r.url.params)) for r in requests] == ["q", "kw", "keyword", "keyword"]


def test_plain_text_share_and_single_link_result_only(network):
    _, _, _, responses = network
    responses.append(f"""
        <div class="result-item"><div>{NOTE}</div><div><a href="{SHARE}">下载</a> 提取码 ABCX</div></div>
        <p>{NOTE} https://pan.baidu.com/s/1ABCDE?pwd=abcd</p>
        <p>{NOTE} {SHARE}a {SHARE}b</p>
        <li><a href="{SHARE}c">{NOTE}</a></li>
        <article>{NOTE} <a href="{SHARE}d">预告</a></article>
    """)
    items = asyncio.run(sites.search(CARD, {**RULE, "kind": "html"}))
    assert [(c.key, c.code) for c in items] == [
        ("baidu:1ABCDE", "abcd"), ("quark:abcdefgh", "ABCX"), ("quark:abcdefghc", ""),
    ]
    assert items[2].label == NOTE


def test_unrecognized_saved_rule_never_attempts_rederivation(network):
    for rule in ({}, RULE | {"kind": "auto"}, RULE | {"url": None}, RULE | {"parameter": None}):
        with pytest.raises(ValueError):
            asyncio.run(sites.search(CARD, rule))
    assert not network[0]
