"""No real accounts or outside requests. Exercise the configured Chat Completions client."""
import asyncio
import json

import httpx2
import pytest

from app import fnos_advisor, fnos_drive, fnos_identify as ai, fnos_sites, fnos_sources, providers
from app.fnos_catalog import Card


MODEL = dict(url="https://model.example.org/v1/chat/completions", model="offline", key="test-model-value")
CARD = Card(id="movie-27205", title="盗梦空间", year="2010", kind="movie")
ITEM = fnos_sources.manual(CARD, "https://pan.quark.cn/s/private-share", "盗梦空间 2010",
                           ["private-sibling.mkv"], "V7rX")
FILE = fnos_drive.File("private-file", "稻梦空尖.2010.2160p.mkv", 20480,
                       "private-parent/盗梦空间 2010/稻梦空尖.2010.2160p.mkv", "private-digest")


def check(**kwargs):
    options = dict(config=MODEL, card=CARD, original="Inception", candidate=ITEM, file=FILE)
    return asyncio.run(ai.identify(**(options | kwargs)))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    async def offline(*args):
        pytest.fail("unexpected network request")
    monkeypatch.setattr(fnos_sites, "_resolve", offline)


def test_one_owner_approved_file_only(monkeypatch, caplog):
    seen = []

    async def resolve(host, port, **kwargs):
        assert (host, port) == ("model.example.org", 443)
        return "203.0.113.1"

    def respond(req):
        assert req.method == "POST"
        assert req.url.scheme == "https" and req.url.path == "/v1/chat/completions"
        assert req.headers["host"] == "model.example.org"
        assert req.headers["authorization"] == "Bearer " + MODEL["key"]
        body = json.loads(req.content)
        assert set(body) == {"model", "messages"} and body["model"] == MODEL["model"]
        system, user = body["messages"]
        assert system["role"] == "system" and "谐音" in system["content"]
        assert user["role"] == "user"
        row, = json.loads(user["content"])
        seen.append(row)
        content = json.dumps({"status": "likely", "reasons": ["homophone"]})
        return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(fnos_sites, "_resolve", resolve)
    monkeypatch.setattr(providers, "_client",
                        lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(respond), trust_env=False))
    video = dict(status="ok", width=3840, height=2160, duration=7411.8, frames=["private-image"], path="private-path")
    item = ITEM.model_copy(update={"label": "盗梦空间 V7rX 2010 提取码 ABCD https://private.invalid"})
    result = check(video=video, candidate=item)
    assert result == {"status": "likely", "reasons": ["文件名读音与片名相近。"]}
    row, = seen
    assert row["filename"] == FILE.name and row["description"] == "盗梦空间 2010"
    assert row["video"] == {"width": 3840, "height": 2160, "duration": 7412}
    assert row["parent"] == dict(title_match=True, year_match=True, season_match=False, episode_match=False)
    assert row["target"] == dict(title=CARD.title, original="Inception", year=CARD.year, season=None, episode=None)
    assert row["size_bytes"] == FILE.size
    for private in ("private-", "V7rX", "ABCD", "https://", CARD.id, MODEL["key"]):
        assert private not in json.dumps(row) + caplog.text


@pytest.mark.parametrize("hidden", [
    "https://pan.quark.cn/s/private", "pan.baidu.com/s/private", "magnet:?xt=private",
    "/Users/private/some film", r"C:\private\film.mp4", "file:///private", "smb://private/sample",
    "V7rX", "v7rx", "提取码：private", "访问码 private", "密码 private", "Cookie: private",
    "bearer private", "API_KEY=private", "sid=private", "tok\u200ben：private",
    "https%253A%252F%252Fprivate.com", "data:image/jpeg;base64,private", "18405551234",
    "private@example.test", "138-5678-9000", "tmdb_id-5678", "<img src=private>", "123456789abcdef123456789abcd",
])
def test_display_label_filters_private_values(hidden):
    label = ai.label("电影 " + hidden, ITEM.code)
    assert not any(part in label.lower() for part in ["private", "v7rx", "5678", "abcdef", "18405551234", "http"])


@pytest.mark.parametrize("reply", [
    {}, [], None, {"status": "likely", "reasons": []}, {"status": "likely", "reasons": "title"},
    {"status": "likely", "reasons": ["homophone", "initials"]}, {"status": "likely", "reasons": ["extra"]},
    {"status": "different", "reasons": ["homophone"]}, {"status": ["likely"], "reasons": ["homophone"]},
    {"status": "likely", "reasons": [{}]}, {"status": "likely", "reasons": ["private-response"]},
    {"status": "run", "reasons": ["homophone"]}, {"status": "likely", "reasons": ["homophone"], "save": True},
])
def test_hostile_replies_cannot_authorize_or_speak_to_the_owner(monkeypatch, reply):
    async def chat(*args):
        return reply

    monkeypatch.setattr(fnos_advisor, "_chat", chat)
    assert check() == {"status": "unavailable", "reasons": ["AI 暂时无法判断，请手动核对。"]}


@pytest.mark.parametrize(("name", "reason", "expected"), [
    ("Inception.2010.mp4", "title", "likely"), ("DMKJ.2010.mp4", "initials", "likely"),
    ("盜夢空間.mp4", "variant", "likely"), ("1234.2010.4K.mp4", "homophone", "unsure"),
    ("7bef39c0.mp4", "initials", "unsure"), ("第三部.mp4", "title", "unsure"),
    ("盗梦空间.2011.mkv", "title", "different"), ("盗梦空间.S01E02.mkv", "title", "different"),
    ("u09x8we.2010.4k.WEB-DL.mkv", "initials", "unsure"), ("稻.梦.空.尖.mkv", "homophone", "likely"),
    ("private-file.mp4", "title", "unsure"), ("private-digest.mkv", "title", "unsure"),
    ("private-share.mkv", "title", "unsure"), ("test-model-value.mkv", "title", "unsure"),
])
def test_only_bounded_hints_and_check_for_conflicts(monkeypatch, name, reason, expected):
    async def chat(config, prompt, data):
        assert "private" not in json.dumps(data) and "test-model-value" not in json.dumps(data)
        return {"status": "likely", "reasons": [reason]}

    monkeypatch.setattr(fnos_advisor, "_chat", chat)
    assert check(file=fnos_drive.File(FILE.id, name, 4096, digest=FILE.digest))["status"] == expected


@pytest.mark.parametrize("error", [ValueError("private"), TimeoutError("private"), fnos_advisor.DiscoveryError("private")])
def test_unavailable_or_cancelled(monkeypatch, error):
    async def chat(*args):
        raise error

    monkeypatch.setattr(fnos_advisor, "_chat", chat)
    assert check(config=None)["status"] == "unavailable"
    assert check()["status"] == "unavailable" and "private" not in str(check())
    error = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        check()
