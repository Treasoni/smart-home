"""Administrator-only local library of static, metadata-free surface textures."""

import asyncio
import hashlib
import re
import sqlite3
import struct
from io import BytesIO
from threading import BoundedSemaphore
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import ValidationError

from .models import AssetName, authorize_upload, read_upload
from .security import authorized

router = APIRouter(prefix="/api/textures", tags=["surface textures"])
MAX_TEXTURE_BYTES = 8 * 1024 * 1024
MAX_TEXTURES = 64
MAX_LIBRARY_BYTES = 100 * 1024 * 1024
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
_NOT_FOUND = "贴图不存在或已删除"
_DUPLICATE_NAME = "该贴图名称已存在"
_INVALID_IMAGE = "请上传完整的静态 PNG、JPEG 或 WebP 图片"
_DIMENSIONS = "贴图宽高均不能超过 4096 像素"
_DECODE_LIMIT = BoundedSemaphore(2)
_METADATA = """
    SELECT t.id, t.name, t.width, t.height, length(t.data) AS size,
           (SELECT COALESCE(sum(uses), 0) FROM floor_texture_refs WHERE texture_id = t.id) AS uses
    FROM surface_textures t
"""


class Texture(AssetName):
    id: str
    width: int
    height: int
    size: int
    uses: int


def _texture(db: sqlite3.Connection, texture_id: str) -> Texture:
    row = db.execute(_METADATA + " WHERE t.id = ?", (texture_id,)).fetchone()
    if not row:
        raise HTTPException(404, _NOT_FOUND)
    return Texture(**row)


@router.get("")
def list_textures(request: Request) -> list[Texture]:
    with authorized(request, admin=True) as (db, _):
        return [Texture(**row) for row in db.execute(_METADATA + " ORDER BY t.rowid DESC")]


def _webp(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, "WEBP", quality=90)
    return output.getvalue()


def _check_webp(data: bytes) -> None:
    # libwebp can allocate its canvas on open, before Pillow returns dimensions.
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise HTTPException(422, _INVALID_IMAGE)
    kind = data[12:16]
    if kind == b"VP8X" and len(data) >= 30:
        if data[20] & 0x02:
            raise HTTPException(422, _INVALID_IMAGE)
        size = [int.from_bytes(data[i:i + 3], "little") + 1 for i in (24, 27)]
    elif kind == b"VP8L" and len(data) >= 25:
        bits = int.from_bytes(data[21:25], "little")
        size = [(bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1]
    elif kind == b"VP8 " and len(data) >= 30:
        size = [v & 0x3FFF for v in struct.unpack_from("<HH", data, 26)]
    else:
        raise HTTPException(422, _INVALID_IMAGE)
    if min(size) < 1 or max(size) > 4096:
        raise HTTPException(422, _DIMENSIONS)


def _normalize(data: bytes, expected: str) -> tuple[int, int, bytes, bytes]:
    if expected == "WEBP":
        _check_webp(data)
    try:
        with Image.open(BytesIO(data), formats=[expected]) as source:
            if (source.format != expected or source.get_format_mimetype() == "image/apng"
                    or getattr(source, "n_frames", 1) != 1):
                raise HTTPException(422, _INVALID_IMAGE)
            if max(source.size) > 4096:
                raise HTTPException(422, _DIMENSIONS)
            source.verify()
        # verify() and decoding exercise different checks. Never retain the
        # original bytes, profiles, EXIF, comments or source file names.
        with Image.open(BytesIO(data), formats=[expected]) as source:
            ImageOps.exif_transpose(source, in_place=True)
            image = source.convert("RGBA" if source.has_transparency_data else "RGB")
    except (Image.DecompressionBombError, OSError, ValueError, TypeError, SyntaxError, EOFError, struct.error):
        raise HTTPException(422, _INVALID_IMAGE) from None
    image.info.clear()
    image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    width, height = image.size
    full = _webp(image)
    image.thumbnail((256, 256), Image.Resampling.LANCZOS)
    return width, height, full, _webp(image)


def _store(request: Request, details: AssetName, data: bytes, expected: str) -> Texture:
    with _DECODE_LIMIT:
        width, height, full, thumbnail = _normalize(data, expected)
    digest = hashlib.sha256(full).digest()
    original = hashlib.sha256(data).digest()
    texture_id = str(uuid4())
    # Recheck the administrator after decoding, with quota checks and the
    # insert sharing one write transaction. Also catch reimports of downloads.
    with authorized(request, admin=True) as (db, _):
        if db.execute("SELECT 1 FROM surface_textures WHERE name_key = ?", (details.name_key,)).fetchone():
            raise HTTPException(409, _DUPLICATE_NAME)
        if db.execute("SELECT 1 FROM surface_textures WHERE digest IN (?, ?)", (digest, original)).fetchone():
            raise HTTPException(409, "该贴图已导入")
        count, used = db.execute("SELECT count(*), COALESCE(sum(length(data)), 0) FROM surface_textures").fetchone()
        if count >= MAX_TEXTURES or used + len(full) > MAX_LIBRARY_BYTES:
            raise HTTPException(409, "贴图库最多保存 64 张贴图，合计不超过 100 MiB")
        db.execute(
            """INSERT INTO surface_textures (id, name, name_key, width, height, digest, data, thumbnail)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (texture_id, details.name, details.name_key, width, height, digest, full, thumbnail),
        )
        return _texture(db, texture_id)


@router.post("", status_code=201)
async def upload(request: Request) -> Texture:
    await asyncio.to_thread(authorize_upload, request)
    names = request.headers.getlist("x-texture-name")
    if len(names) != 1 or re.search(r"%(?![0-9a-fA-F]{2})", names[0]):
        raise HTTPException(422, "请提供一个有效的贴图名称")
    try:
        details = AssetName(name=unquote(names[0], errors="strict"))
    except (UnicodeError, ValidationError):
        raise HTTPException(422, "贴图名称需要 1 至 40 个字符") from None
    expected = _FORMATS.get(request.headers.get("content-type", "").split(";")[0].strip().lower())
    if not expected:
        raise HTTPException(415, _INVALID_IMAGE)
    data = await read_upload(request, MAX_TEXTURE_BYTES, "单张贴图不能超过 8 MiB", "贴图文件传输不完整")
    return await asyncio.to_thread(_store, request, details, data, expected)


@router.patch("/{texture_id}")
def rename(request: Request, texture_id: str, details: AssetName) -> Texture:
    with authorized(request, admin=True) as (db, _):
        _texture(db, texture_id)
        if db.execute("SELECT 1 FROM surface_textures WHERE name_key = ? AND id != ?",
                      (details.name_key, texture_id)).fetchone():
            raise HTTPException(409, _DUPLICATE_NAME)
        db.execute("UPDATE surface_textures SET name = ?, name_key = ? WHERE id = ?",
                   (details.name, details.name_key, texture_id))
        return _texture(db, texture_id)


@router.get("/{texture_id}/file")
@router.get("/{texture_id}/thumbnail")
def download(request: Request, texture_id: str) -> Response:
    query = ("SELECT thumbnail FROM surface_textures WHERE id = ?" if request.url.path.endswith("/thumbnail")
             else "SELECT data FROM surface_textures WHERE id = ?")
    with authorized(request, admin=True) as (db, _):
        row = db.execute(query, (texture_id,)).fetchone()
        if not row:
            raise HTTPException(404, _NOT_FOUND)
    return Response(row[0], media_type="image/webp", headers={"X-Content-Type-Options": "nosniff"})


@router.delete("/{texture_id}", status_code=204)
def remove(request: Request, texture_id: str) -> None:
    with authorized(request, admin=True) as (db, _):
        if _texture(db, texture_id).uses:
            raise HTTPException(409, "贴图仍在户型中使用，请先移除并保存户型")
        db.execute("PRAGMA secure_delete = ON")
        db.execute("DELETE FROM surface_textures WHERE id = ?", (texture_id,))
