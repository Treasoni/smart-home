"""Short-lived, viewer-bound playback. Never take a filesystem path or remote URL from a viewer."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import fnos_storage as storage, setup
from .fnos_requests import Body, guard_action

router = APIRouter(prefix="/api/cinema/local")
MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
        ".mkv": "video/x-matroska", ".webm": "video/webm", ".ts": "video/mp2t"}
# Local containers only. Do not let a playlist open URLs or arbitrary file references.
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,flv,asf,mpeg"
TTL = 900


class Play(Body):
    id: str = Field(pattern="^[a-f0-9]{32}$")
    convert: bool = False


class Stop(Body):
    token: str = Field(pattern="^[a-f0-9]{32}$")


def audience(request):
    if setup._signed_in(request):
        who = request.cookies[request.app.state.setup_cookie]
    elif getattr(request.app.state.setup, "combined", False):
        who = setup.home_session(request)
    else:
        who = request.headers.get("authorization", "")
    return hashlib.sha256((request.headers["host"] + "\0" + who).encode()).digest()


def _range(value, size):
    if not value:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})", value)
    if match and (match[1] or match[2]):
        start = int(match[1]) if match[1] else max(0, size - int(match[2]))
        end = min(size - 1, int(match[2])) if match[1] and match[2] else size - 1
        if 0 <= start <= end:
            return start, end
    raise HTTPException(416, "播放位置超出文件范围", headers={"Content-Range": f"bytes */{size}"})


def _readable(fs, data):
    item = fs.stat(data["path"])
    if item.is_dir or item.version != data["version"] or item.size != data["size"]:
        raise storage.StorageError("影片已变化，请重新扫描")


def _probe(path=None, *, header=None):
    if not shutil.which("ffprobe"):
        return {}
    cmd = ["ffprobe", "-v", "error", "-protocol_whitelist", "file" if path else "pipe", "-format_whitelist",
           FORMATS, "-show_entries", "stream=codec_type,codec_name,pix_fmt", "-of", "json", str(path) if path else "pipe:0"]
    proc = subprocess.run(cmd, input=header, capture_output=True, timeout=15 if path else 3, check=True)
    streams = {}
    for stream in json.loads(proc.stdout)["streams"]:
        streams.setdefault(stream["codec_type"], stream)
    return streams


def _silent_track(folder, data):
    # A browser may display video without reporting an unsupported audio track.
    # Check a bounded header, not an entire remote file. Unknown stays on direct play.
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        return False
    try:
        with storage.connect(folder) as fs, fs.open(data["path"], expected=data["version"]) as stream:
            audio = _probe(header=stream.read(512 * 1024)).get("audio", {})
            return audio.get("codec_name") in {"dts", "truehd", "eac3", "ac3"}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False


def _codecs(streams, force):
    video, audio = streams.get("video", {}), streams.get("audio", {})
    copy_video = not force and video.get("codec_name") == "h264" and video.get("pix_fmt") in ("yuv420p", "yuvj420p")
    copy_audio = not force and audio.get("codec_name") in ("aac", "mp3")
    return (["-c:v", "copy"] if copy_video else
            ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-threads", "2",
             "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]) + (
            ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-ac", "2"])


@dataclass
class Ticket:
    id: str
    viewer: bytes
    expires: float
    status: str = "ready"
    message: str = ""
    temp: tempfile.TemporaryDirectory | None = None
    output: Path | None = None
    task: asyncio.Task | None = None
    stopped: bool = False

    def stop(self):
        self.stopped = True
        if self.temp and (not self.task or self.task.done()):
            self.temp.cleanup()

    def convert(self, folder, data, force):
        try:
            self.temp = tempfile.TemporaryDirectory(prefix="cinema-play-")
            root = Path(self.temp.name)
            source = root / "input"
            output = root / "watch.mp4"
            if shutil.disk_usage(root).free < 2 * data["size"] + 512 * 1024**2:
                raise storage.StorageError("临时空间不足，无法转换，已保留原文件")
            with storage.connect(folder) as fs:
                _readable(fs, data)
                with fs.open(data["path"], expected=data["version"]) as raw, source.open("xb") as dest:
                    while not self.stopped and (block := raw.read(512 * 1024)):
                        dest.write(block)
                        if dest.tell() > data["size"]:
                            raise storage.StorageError("文件已变化，请重新扫描")
                if self.stopped:
                    return
                _readable(fs, data)
            if source.stat().st_size != data["size"]:
                raise storage.StorageError("文件读取中断，请重试")
            codecs = _codecs(_probe(source), force)
            self.message = "正在转换视频" if "libx264" in codecs else "正在转换音轨" if "aac" in codecs else "正在调整封装"
            command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
                       FORMATS, "-threads", "2", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
                       "-map_metadata", "-1", *codecs, "-movflags", "+faststart", str(output)]
            with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                deadline = time.monotonic() + 7200
                try:
                    while proc.poll() is None:
                        if self.stopped:
                            return
                        if time.monotonic() > deadline or shutil.disk_usage(root).free < 256 * 1024**2:
                            raise storage.StorageError("处理超时或空间不足，请换用较小的影片")
                        time.sleep(0.25)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                if proc.returncode or not output.stat().st_size:
                    raise storage.StorageError("这台设备无法转换此影片，请检查格式和可用空间")
            source.unlink()
            self.output = output
            self.status = "ready"
        except Exception as exc:
            self.message = str(exc) if isinstance(exc, storage.StorageError) else "转换失败，请检查设备性能和存储连接"
            self.status = "error"
        finally:
            if self.temp and (self.stopped or self.status != "ready"):
                self.temp.cleanup()


class Playback:
    def __init__(self):
        self.tickets = {}
        self.conversion = None

    def drop(self, token):
        item = self.tickets.pop(token, None)
        if item:
            item.stop()

    def close(self):
        for token in list(self.tickets):
            self.drop(token)

    async def cleanup(self):
        while True:
            await asyncio.sleep(30)
            for token, item in list(self.tickets.items()):
                if item.expires < time.monotonic():
                    self.drop(token)


def _lookup(request, key):
    record = next(request.app.state.library.media(key), None)
    if not record:
        raise HTTPException(404, "影片已移除或目录已暂停，请刷新片库")
    return record[1:]


def _ticket(request, token):
    item = request.app.state.local_playback.tickets.get(token)
    if not item or item.viewer != audience(request) or item.expires < time.monotonic():
        raise HTTPException(403, "播放已过期，请重新打开影片")
    item.expires = time.monotonic() + TTL
    return item, *_lookup(request, item.id)


@router.post("/play")
async def play(request: Request, body: Play):
    guard_action(request, "local")
    folder, data = _lookup(request, body.id)
    pool = request.app.state.local_playback
    if len(pool.tickets) >= 64:
        raise HTTPException(429, "同时播放的影片过多，请稍后重试")
    convert = body.convert or await asyncio.to_thread(_silent_track, folder, data)
    if convert:
        if not shutil.which("ffmpeg"):
            raise HTTPException(503, "这台部署机尚未安装视频转换组件，请更新影视墙")
        if pool.conversion and not pool.conversion.done():
            raise HTTPException(409, "另一部影片正在转换，请稍后重试")
    _lookup(request, body.id)
    token = uuid4().hex
    ticket = Ticket(body.id, audience(request), time.monotonic() + TTL)
    pool.tickets[token] = ticket
    if convert:
        ticket.status = "pending"
        ticket.message = "正在读取原文件"
        ticket.task = asyncio.create_task(asyncio.to_thread(ticket.convert, folder, data, False))
        pool.conversion = ticket.task
        ticket.task.add_done_callback(lambda _: ticket.stop() if ticket.stopped else None)
    return {"token": token, "status": ticket.status, "message": ticket.message, "converted": convert}


@router.post("/stop")
async def stop(request: Request, body: Stop):
    guard_action(request, "local")
    pool = request.app.state.local_playback
    ticket = pool.tickets.get(body.token)
    if ticket and ticket.viewer == audience(request):
        pool.drop(body.token)
    return {"stopped": True}


@router.get("/status/{token}")
async def status(request: Request, token: str):
    item, _, _ = _ticket(request, token)
    return {"status": item.status, "message": item.message}


@router.api_route("/video/{token}", methods=["GET", "HEAD"])
def serve(request: Request, token: str):
    item, folder, data = _ticket(request, token)
    if item.status != "ready":
        raise HTTPException(409, "影片还未准备好")
    resources = ExitStack()
    try:
        if item.output:
            file = resources.enter_context(item.output.open("rb"))
            mime = "video/mp4"
            size = os.fstat(file.fileno()).st_size
        else:
            fs = resources.enter_context(storage.connect(folder))
            _readable(fs, data)
            file = resources.enter_context(fs.open(data["path"], expected=data["version"]))
            mime = MIME.get(Path(data["path"]).suffix.lower(), "application/octet-stream")
            size = data["size"]
        requested = request.headers.get("range")
        start, end = _range(requested, size)
        file.seek(start)
        first = b"" if request.method == "HEAD" else file.read(min(end - start + 1, storage.BLOCK))
        if request.method != "HEAD" and not first:
            raise storage.StorageError("读取中断")
    except Exception as exc:
        resources.close()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(503, "文件已变更或设备离线，请重新扫描片库") from None

    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "private, no-store",
               "X-Content-Type-Options": "nosniff"}
    if requested:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    code = 206 if requested else 200
    if request.method == "HEAD":
        resources.close()
        return Response(status_code=code, headers=headers, media_type=mime)

    def chunks():
        with resources:
            yield first
            left = end - start + 1 - len(first)
            while left and not item.stopped:
                chunk = file.read(min(left, storage.BLOCK))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    class MediaStream(StreamingResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                await asyncio.to_thread(resources.close)

    return MediaStream(chunks(), status_code=code, media_type=mime, headers=headers)
