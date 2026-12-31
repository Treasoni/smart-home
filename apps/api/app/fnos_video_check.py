"""Read-only, bounded video samples. File names or links are never passed to FFmpeg."""
import asyncio
import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from . import fnos_drive as drive, fnos_sites, providers, transfer_quark as quark
from .transfer_types import Account, Drive, Share

HEAD = 6 * 1024 * 1024
TAIL = 2 * 1024 * 1024
_MAX_SIZE = 4 * 1024 ** 4
_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,flv,asf,mpeg"
_FLAGS = ["-v", "error", "-protocol_whitelist", "file", "-format_whitelist", _FORMATS,
          "-max_alloc", "67108864", "-max_streams", "32", "-threads", "1",
          "-probesize", str(HEAD), "-analyzeduration", "3000000"]
# One decoder per worker, including a worker thread completing after a client disconnects.
_decoder = threading.Lock()
_remote = asyncio.Lock()


def _run(program, *options):
    executable = shutil.which(program)
    if not executable:
        raise FileNotFoundError
    cmd = [executable, *options]
    if sys.platform.startswith("linux"):
        # Set limits inside the child. No preexec_fn in a threaded web process.
        cmd = [sys.executable, "-IS", "-c",
               "import os,resource,sys\n"
               "resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))\n"
               "resource.setrlimit(resource.RLIMIT_CPU, (3, 3))\n"
               "resource.setrlimit(resource.RLIMIT_CORE, (0, 0))\n"
               "os.execv(sys.argv[1],sys.argv[1:])", *cmd]
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=4, env={"PATH": os.defpath, "LC_ALL": "C", "OPENBLAS_NUM_THREADS": "1"})
    if len(result.stdout) > 1024 * 1024 or (result.returncode and program == "ffprobe"):
        raise ValueError
    return result.stdout


def _frames(path):
    # The available beginning may end partway through a packet. Accept only complete
    # JPEGs encoded by this invocation, never artwork from the file's attachments.
    try:
        raw = _run("ffmpeg", "-nostdin", "-filter_threads", "1", *_FLAGS, "-skip_frame", "nokey",
                   "-t", "60", "-i", path, "-map", "0:V:0", "-an", "-sn", "-dn", "-frames:v", "3",
                   "-vf", "scale=320:180:force_original_aspect_ratio=decrease", "-vsync", "vfr",
                   "-c:v", "mjpeg", "-threads", "1", "-q:v", "5", "-f", "image2pipe", "pipe:1")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    frames = []
    for image in raw.split(b"\xff\xd9", 3)[:-1]:
        if image.startswith(b"\xff\xd8") and len(image) <= 150_000:
            frames.append("data:image/jpeg;base64," + base64.b64encode(image + b"\xff\xd9").decode("ascii"))
    return frames


_VIDEO = {"h264": "H.264", "hevc": "H.265", "av1": "AV1", "vp9": "VP9", "vp8": "VP8",
          "mpeg2video": "MPEG-2", "mpeg4": "MPEG-4", "vc1": "VC-1", "vvc": "H.266"}
_AUDIO = {"ac3": "AC-3", "eac3": "E-AC-3", "aac": "AAC", "dts": "DTS", "truehd": "TrueHD",
          "opus": "Opus", "flac": "FLAC", "mp3": "MP3", "alac": "ALAC", "vorbis": "Vorbis"}
_HDR = {"smpte2084": "PQ", "arib-std-b67": "HLG"}


def _chinese_tag(stream):
    # Only use language identifiers, never track titles, attachment names or dialogue.
    tag = (stream.get("tags") or {}).get("language")
    return isinstance(tag, str) and bool(re.fullmatch(
        r"(?:chi|zho|zh|cmn|yue|chs|cht)(?:[-_](?:hans|hant|cn|tw|hk|sg|mo)){0,2}", tag, re.I))


def _technical(streams, video, duration, size):
    """Expose only counts, known labels and estimates. Missing tags prove nothing."""
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    result = dict(audio_tracks=len(audio), subtitle_tracks=len(subs),
                  chinese_audio=sum(map(_chinese_tag, audio)), chinese_subtitles=sum(map(_chinese_tag, subs)),
                  audio_codecs=list(dict.fromkeys(_AUDIO[s["codec_name"]] for s in audio
                                                  if s.get("codec_name") in _AUDIO)))
    if codec := _VIDEO.get(video.get("codec_name")):
        result["video_codec"] = codec
    if hdr := _HDR.get(video.get("color_transfer")):
        result["hdr"] = hdr
    if duration:
        # Includes the other streams and container overhead. Do not use the
        # apparent data rate of the partial/sparse sample.
        rate = round(size * 8 / duration / 1000)
        if 0 < rate <= 10_000_000:
            result["bitrate_kbps"] = rate
    return result


def _analyze(header, tail, size):
    if not _decoder.acquire(blocking=False):
        return {"status": "unavailable"}
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "sample")
            # Preserve offsets for MP4 files with the moov box after media data.
            # The gap is a sparse hole. It is never downloaded or filled in memory.
            with path.open("xb") as stream:
                stream.write(header)
                if tail:
                    stream.seek(size - len(tail))
                    stream.write(tail)
            data = json.loads(_run("ffprobe", *_FLAGS, "-show_entries",
                                   "stream=codec_type,codec_name,color_transfer,width,height,duration:"
                                   "stream_disposition=attached_pic:stream_tags=language:"
                                   "format=format_name,duration", "-of", "json", str(path)))
            streams = data.get("streams", [])
            if not isinstance(streams, list) or len(streams) > 32:
                return {"status": "unavailable"}
            video = next((s for s in streams if s.get("codec_type") == "video"
                          and not s.get("disposition", {}).get("attached_pic")), None)
            complete = len(header) + len(tail) == size
            if not video:
                if complete and streams and all(s.get("codec_type") == "audio" for s in streams):
                    return {"status": "invalid"}
                return {"status": "unavailable"}
            width, height = video["width"], video["height"]
            if not all(type(n) is int and 1 <= n <= 8192 for n in (width, height)):
                return {"status": "unavailable"}
            result = {"status": "ok", "width": width, "height": height, "frames": _frames(str(path))}
            meta = data.get("format", {})
            # Transport streams often report a duration computed only from
            # whatever bytes were available. Do not present it as a full runtime.
            if complete or meta.get("format_name", "").split(",")[0] in ("mov", "matroska", "avi", "asf"):
                for value in (video.get("duration"), meta.get("duration")):
                    try:
                        duration = float(value)
                    except (ValueError, TypeError, OverflowError):
                        continue
                    if math.isfinite(duration) and 0.01 <= duration <= 7 * 86400:
                        result["duration"] = round(duration, 2)
                        break
            result.update(_technical(streams, video, result.get("duration"), size))
            return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError):
        return {"status": "unavailable"}
    finally:
        _decoder.release()


async def analyze(header: bytes, tail: bytes, size: int) -> dict:
    """Analyze only a caller-authorized, non-overlapping head and optional tail."""
    if (type(size) is not int or not 0 < size <= _MAX_SIZE or type(header) is not bytes
            or type(tail) is not bytes or not 0 < len(header) <= HEAD or len(tail) > TAIL
            or len(header) + len(tail) > size or _decoder.locked()):
        return {"status": "unavailable"}
    return await asyncio.to_thread(_analyze, header, tail, size)


async def _quark_link(session, share, file):
    # Re-enumerate inside the same short-lived session, binding the provider's
    # file token to the exact identity, path, length and digest shown to the admin.
    manifest = await session.files(share)
    if file not in manifest:
        raise ValueError
    _, token = manifest[file]
    payload = await providers._json(
        session.client, "POST", quark._BASE + "/file/download",
        params={"pr": "ucpro", "fr": "pc", "entry": "ft", "uc_param_str": ""},
        json={"fids": [file.id], "fids_token": [token], "pwd_id": share.share_id, "stoken": session.token},
        follow_redirects=False)
    rows = payload.get("data")
    if (type(payload.get("code")) is not int or payload["code"] != 0 or payload.get("status", 200) != 200
            or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)):
        raise ValueError
    row = rows[0]
    if (row.get("fid", file.id) != file.id or str(row.get("size", file.size)) != str(file.size)
            or row.get("file_name", file.name) != file.name):
        raise ValueError
    return row.get("download_url")


async def _cdn(url):
    # Only an authenticated response from the provider can supply a URL. Resolve
    # a public HTTPS name once and pin that IP for both ranges with the original SNI.
    if (not isinstance(url, str) or len(url) > 8192 or not re.fullmatch(r"[!-~]+", url)
            or "#" in url or "\\" in url):
        raise ValueError
    origin = urlsplit(fnos_sites.public_url(url.partition("?")[0]))
    target = httpx2.URL(url)
    if target.host != origin.hostname or target.scheme != "https" or target.port not in (None, 443):
        raise ValueError
    address = await fnos_sites._resolve(origin.hostname)
    return target.copy_with(host=address), origin.hostname


async def _range(target, host, first, last, size):
    # A fresh client per request prevents both credential forwarding and CDN
    # cookies being carried into the next range. Do not follow redirects.
    headers = {"Host": host, "Range": f"bytes={first}-{last}", "Accept-Encoding": "identity"}
    async with drive._client() as client, client.stream(
        "GET", target, headers=headers, follow_redirects=False, extensions={"sni_hostname": host},
    ) as response:
        expected = last - first + 1
        if (response.status_code != 206
                or response.headers.get("content-range") != f"bytes {first}-{last}/{size}"
                or response.headers.get("content-encoding", "identity") != "identity"
                or response.headers.get("content-length", str(expected)) != str(expected)):
            raise ValueError
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > expected:
                raise ValueError
            body.extend(chunk)
        if len(body) != expected:
            raise ValueError
        return bytes(body)


async def probe(provider: Drive, share: Share, account: Account, file: drive.File) -> dict:
    """Ask the authorized drive for a read-only sample, never save or submit a task."""
    if (provider != "quark" or type(file.size) is not int or not 0 < file.size <= _MAX_SIZE
            or _remote.locked() or _decoder.locked()):
        return {"status": "unavailable"}
    try:
        async with _remote, asyncio.timeout(14), drive._session(provider, account, share) as session:
            target, host = await _cdn(await _quark_link(session, share, file))
            start = min(HEAD, file.size)
            header = await _range(target, host, 0, start - 1, file.size)
            tail = b""
            if file.size > start:
                tail = await _range(target, host, max(start, file.size - TAIL), file.size - 1, file.size)
        return await analyze(header, tail, file.size)
    except (drive.DriveError, *providers._FAILURES, KeyError, TypeError, OverflowError):
        return {"status": "unavailable"}
