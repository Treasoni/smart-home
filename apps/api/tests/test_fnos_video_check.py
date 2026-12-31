"""Read-only video verification. Synthetic media and in-memory provider responses only."""
import asyncio
import base64
import json
import logging
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest

from app import fnos_drive as drive, fnos_video_check as video
from app.transfer_types import Account, Share

FILE = drive.File("1", "sample.mp4", 15, "sample.mp4")
SHARE = Share("trial-share", "X3By")
ACCOUNT = Account("session=private-test", "a" * 32)
LINK = "https://cdn.example.org/video?signature=signed-test-link"
DENIED = {"status": "unavailable"}


def test_authorized_share_rechecked_and_cdn_receives_only_pinned_ranges(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    received = []
    requests = []

    async def resolve(host):
        assert host == "cdn.example.org"
        return "93.184.216.34"

    def serve(request):
        requests.append(request)
        if request.url.host == "drive-pc.quark.cn":
            assert request.headers["Cookie"] == ACCOUNT.credential
            route = request.url.path.removeprefix("/1/clouddrive")
            if route == "/share/sharepage/token":
                assert json.loads(request.content) == {"pwd_id": SHARE.share_id, "passcode": SHARE.code}
                return httpx2.Response(200, json={"code": 0, "data": {"stoken": "private-test-share"}})
            if route == "/share/sharepage/detail":
                assert request.url.params["stoken"] == "private-test-share"
                item = {"fid": FILE.id, "file_name": FILE.name, "size": FILE.size,
                        "dir": False, "file_type": 1, "share_fid_token": "private-test-file"}
                return httpx2.Response(200, json={"code": 0, "data": {"list": [item]}, "metadata": {"_total": 1}})
            assert route == "/file/download" and request.method == "POST"
            assert json.loads(request.content) == {
                "fids": [FILE.id], "fids_token": ["private-test-file"],
                "pwd_id": SHARE.share_id, "stoken": "private-test-share"}
            return httpx2.Response(200, json={"code": 0, "status": 200, "data": [{
                "fid": FILE.id, "size": FILE.size, "file_name": FILE.name, "download_url": LINK}]})
        assert str(request.url) == LINK.replace("cdn.example.org", "93.184.216.34")
        assert request.method == "GET" and request.headers["Host"] == "cdn.example.org"
        assert request.extensions["sni_hostname"] == "cdn.example.org"
        assert not ({"cookie", "authorization", "referer"} & set(request.headers))
        interval = request.headers["Range"]
        chunk = {"bytes=0-5": b"123456", "bytes=13-14": b"YZ"}[interval]
        return httpx2.Response(206, headers={"Content-Range": interval.replace("=", " ") + "/15",
                                             "Set-Cookie": "sensitive=tracking; Path=/; Secure"}, content=chunk)

    async def analyze(head, tail, size):
        received.append((head, tail, size))
        return {"status": "ok"}

    monkeypatch.setattr(video.fnos_sites, "_resolve", resolve)
    monkeypatch.setattr(video, "HEAD", 6)
    monkeypatch.setattr(video, "TAIL", 2)
    monkeypatch.setattr(video, "analyze", analyze)
    monkeypatch.setattr(drive, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(serve)))
    assert asyncio.run(video.probe("quark", SHARE, ACCOUNT, FILE)) == {"status": "ok"}
    assert received == [(b"123456", b"YZ", 15)] and len(requests) == 5
    for changed in (replace(FILE, path="new/sample.mp4"), replace(FILE, digest="ab"), replace(FILE, size=13)):
        before = len(requests)
        assert asyncio.run(video.probe("quark", SHARE, ACCOUNT, changed)) == DENIED
        assert len(requests) == before + 2
    assert all(secret not in caplog.text for secret in ("private-test", "signed-test-link", "trial-share", SHARE.code))


@pytest.mark.parametrize("url", ["http://cdn.example.org/file", "https://localhost/test",
                                   "https://127.0.0.1/movie", "https://cdn.example.org:123/movie",
                                   "https://a@cdn.example.org/m", "https://cdn.example.org/a#b",
                                   "https://cdn.example.org/a\\b", "https://cdn.example.org/x\r\n", None])
def test_cdn_credentials_fragments_and_private_destinations_rejected(url, monkeypatch):
    async def deny(*args):
        pytest.fail("invalid URL must not be resolved")

    monkeypatch.setattr(video.fnos_sites, "_resolve", deny)
    with pytest.raises(ValueError):
        asyncio.run(video._cdn(url))


def test_nonpublic_dns_refused_before_requests(monkeypatch):
    async def local(*args, **kwargs):
        return [(0, 0, 0, "", ("10.1.1.1", 443))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", local)
    with pytest.raises(video.fnos_sites.NonPublicHost):
        asyncio.run(video._cdn(LINK))


@pytest.mark.parametrize("status,span,data", [
    (301, "bytes 0-2/10", b"123"), (200, "bytes 0-2/10", b"123"), (403, "bytes 0-2/10", b"123"),
    (206, "bytes 0-1/10", b"123"), (206, "bytes 0-2/11", b"123"), (206, "bytes 0-2/10", b"1234"),
    (206, "bytes 0-2/10", b"12"),
])
def test_wrong_or_unbounded_ranges_rejected(monkeypatch, status, span, data):
    calls = []

    def serve(req):
        calls.append(req)
        return httpx2.Response(status, headers={"Location": "https://example.org/next",
                                               "Content-Range": span}, content=data)

    monkeypatch.setattr(drive, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(serve)))
    with pytest.raises(ValueError):
        asyncio.run(video._range("https://93.184.216.34", "example.org", 0, 2, 10))
    assert len(calls) == 1


def test_unsupported_or_denied_never_saves_or_fetches_another_location(monkeypatch):
    requests = []

    def serve(req):
        requests.append(req)
        return httpx2.Response(403)

    monkeypatch.setattr(drive, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(serve)))
    for provider in ("quark", "115", "baidu"):
        assert asyncio.run(video.probe(provider, SHARE, ACCOUNT, FILE)) == DENIED
    assert len(requests) == 1 and requests[0].url.path.endswith("/share/sharepage/token")


def test_reject_overlapping_samples_and_bound_lengths_before_decoder(monkeypatch):
    monkeypatch.setattr(video, "_analyze", lambda *a: pytest.fail("must not analyze invalid samples"))
    monkeypatch.setattr(video, "HEAD", 4)
    monkeypatch.setattr(video, "TAIL", 2)
    for args in [(b"", b"ab", 2), (b"1234", b"78", 5), (b"12345", b"", 99), (b"1", b"678", 10),
                 (b"1", b"", True), (b"1", b"", 2**61), ("text", b"", 10)]:
        assert asyncio.run(video.analyze(*args)) == DENIED


def test_sample_layout_metadata_frames_cleanup_and_no_network_protocol(monkeypatch):
    sample = None

    def run(binary, *args):
        nonlocal sample
        assert args[args.index("-protocol_whitelist") + 1] == "file"
        assert "hls" not in args[args.index("-format_whitelist") + 1]
        if binary == "ffprobe":
            sample = Path(args[-1])
            assert sample.read_bytes() == b"head" + b"\x00" * 4 + b"tail"
            return json.dumps({"streams": [
                {"codec_type": "video", "disposition": {"attached_pic": 1}, "width": 100, "height": 100},
                {"codec_type": "video", "width": 1920, "height": 1080, "duration": "6040.5"},
            ], "format": {"format_name": "mov,mp4"}}).encode()
        assert binary == "ffmpeg" and args[args.index("-i") + 1] == str(sample)
        return b"\xff\xd8frame\xff\xd9" * 5

    monkeypatch.setattr(video, "_run", run)
    data = asyncio.run(video.analyze(b"head", b"tail", 12))
    assert not sample.exists() and data["status"] == "ok" and data["duration"] == 6040.5
    assert data["width"] == 1920 and data["height"] == 1080
    assert len(data["frames"]) == 3 and base64.b64decode(data["frames"][0].split(",")[1]) == b"\xff\xd8frame\xff\xd9"


def test_partial_or_unreadable_sample_not_proof_of_invalid_video(monkeypatch):
    monkeypatch.setattr(video, "_run", lambda *a: b'{"streams":[{"codec_type":"audio"}]}')
    assert asyncio.run(video.analyze(b"head", b"", 8)) == DENIED
    assert asyncio.run(video.analyze(b"head", b"", 4)) == {"status": "invalid"}
    monkeypatch.setattr(video, "_run", lambda *a: b'{"streams":[]}')
    assert asyncio.run(video.analyze(b"head", b"", 4)) == DENIED
    monkeypatch.setattr(video, "_run", lambda *a: b'bad')
    assert asyncio.run(video.analyze(b"head", b"", 4)) == DENIED


def test_real_synthetic_movie_when_tools_installed(tmp_path, monkeypatch):
    # The combined image ships both tools. Development hosts may only have an
    # FFmpeg executable, in which case the API must remain safely unavailable.
    if not (shutil.which("ffprobe") and shutil.which("ffmpeg")):
        monkeypatch.setattr(shutil, "which", lambda *a: None)
        assert asyncio.run(video.analyze(b"sample", b"", 6)) == DENIED
        return
    path = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=3",
                    "-c:v", "mpeg4", "-g", "15", "-threads", "1", str(path)], timeout=10, check=True)
    data = path.read_bytes()
    result = asyncio.run(video.analyze(data, b"", len(data)))
    assert (result["width"], result["height"], result["duration"]) == (320, 180, 3)
    assert 1 <= len(result["frames"]) <= 3 and result["frames"][0].startswith("data:image/jpeg;base64,/9j/")


@pytest.mark.parametrize("tag", ["chi", "zho", "cmn", "zh-CN", "zh-Hant-TW", "YUE", "chs"])
def test_technical_fields_are_derived_without_track_names_or_external_links(monkeypatch, tag):
    def run(binary, *args):
        if binary == "ffmpeg":
            return b""
        entries = args[args.index("-show_entries") + 1]
        assert "stream_tags=language" in entries and "title" not in entries and "filename" not in entries
        return json.dumps({"format": {"format_name": "matroska", "duration": "10"}, "streams": [
            {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 1600,
             "color_transfer": "smpte2084", "tags": {"title": "private"}},
            {"codec_type": "audio", "codec_name": "aac", "tags": {"language": tag}},
            {"codec_type": "audio", "codec_name": "aac", "tags": {"language": "eng"}},
            {"codec_type": "audio", "codec_name": "private", "tags": {"language": "secret"}},
            {"codec_type": "subtitle", "tags": {"language": tag, "title": "private"}},
            {"codec_type": "subtitle", "tags": {"language": "zh-private", "title": "中文"}},
        ]}).encode()

    monkeypatch.setattr(video, "_run", run)
    result = asyncio.run(video.analyze(b"head", b"tail", 12345000))
    assert result["video_codec"] == "H.265" and result["hdr"] == "PQ"
    assert result["audio_codecs"] == ["AAC"] and result["audio_tracks"] == 3
    assert result["chinese_audio"] == result["chinese_subtitles"] == 1
    assert result["subtitle_tracks"] == 2 and result["bitrate_kbps"] == 9876
    assert all(secret not in json.dumps(result) for secret in ["private", "secret", '"title"', '"language"'])


def test_partial_transport_stream_no_invented_estimates_or_languages(monkeypatch):
    def run(binary, *args):
        if binary == "ffmpeg":
            return b""
        return json.dumps({"format": {"format_name": "mpegts", "duration": "2"}, "streams": [
            {"codec_type": "video", "codec_name": "private", "width": 1920, "height": 1080,
             "color_transfer": "arib-std-b67"},
            {"codec_type": "audio", "codec_name": "opus"},
        ]}).encode()

    monkeypatch.setattr(video, "_run", run)
    result = asyncio.run(video.analyze(b"head", b"tail", 12345000))
    assert result["status"] == "ok" and result["hdr"] == "HLG"
    assert result["audio_codecs"] == ["Opus"] and result["chinese_audio"] == 0
    assert result["subtitle_tracks"] == 0 and "video_codec" not in result
    assert "duration" not in result and "bitrate_kbps" not in result
