"""Administrator-only local library of validated, self-contained furniture models."""

import asyncio
import hashlib
import sqlite3
from io import BytesIO
from typing import Annotated, Literal
from unicodedata import normalize
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .model_validation import MAX_MODEL_BYTES, validate_glb
from .security import authorized

router = APIRouter(prefix="/api/models", tags=["furniture models"])
MAX_MODELS = 100
MAX_LIBRARY_BYTES = 200 * 1024 * 1024
_TOO_LARGE = "单个模型不能超过 20 MiB"
_NOT_FOUND = "模型不存在或已删除"
_DUPLICATE_NAME = "该模型名称已存在"
_METADATA = """
    SELECT m.id, m.name, m.category, m.width, m.depth, m.height, m.format, length(m.data) AS size,
           (SELECT count(*) FROM floor_items WHERE model_id = m.id) AS uses
    FROM furniture_models m
"""


class AssetName(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[^\x00-\x1f\x7f]+$",
    )]

    @property
    def name_key(self) -> str:
        return normalize("NFKC", self.name).casefold()


class Details(AssetName):
    category: Literal["座椅", "桌几", "床具", "收纳", "灯具", "其他"]
    width: int = Field(ge=10, le=2000)
    depth: int = Field(ge=10, le=2000)
    height: int = Field(ge=10, le=450)


class Upload(Details):
    format: Literal["glb", "gltf"]


class Model(Upload):
    id: str
    size: int
    uses: int


def _model(db: sqlite3.Connection, model_id: str) -> Model:
    row = db.execute(_METADATA + " WHERE m.id = ?", (model_id,)).fetchone()
    if not row:
        raise HTTPException(404, _NOT_FOUND)
    return Model(**row)


@router.get("")
def list_models(request: Request) -> list[Model]:
    with authorized(request, admin=True) as (db, _):
        return [Model(**row) for row in db.execute(_METADATA + " ORDER BY m.rowid DESC")]


def authorize_upload(request: Request) -> None:
    # Refuse unauthorized bodies before reading them. Never keep a transaction
    # open while a client streams or the validator inspects an asset.
    with authorized(request, admin=True):
        pass


def _metadata(request: Request) -> Upload:
    values = request.headers.getlist("x-model-meta")
    if len(values) != 1:
        raise HTTPException(422, "请提供一份模型信息")
    try:
        return Upload.model_validate_json(unquote(values[0], errors="strict"))
    except (UnicodeError, ValidationError):
        raise HTTPException(422, "请检查模型名称、分类、尺寸和格式") from None


async def read_upload(request: Request, limit: int, too_large: str, incomplete: str) -> bytes:
    lengths = request.headers.getlist("content-length")
    if lengths:
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
            raise HTTPException(400, "文件长度无效")
        if len(lengths[0]) > 20 or int(lengths[0]) > limit:
            raise HTTPException(413, too_large)
    data = BytesIO()
    async for chunk in request.stream():
        if data.tell() + len(chunk) > limit:
            raise HTTPException(413, too_large)
        data.write(chunk)
    if lengths and data.tell() != int(lengths[0]):
        raise HTTPException(400, incomplete)
    return data.getvalue()


def _store(request: Request, meta: Upload, data: bytes) -> Model:
    validate_glb(data)
    digest = hashlib.sha256(data).digest()
    model_id = str(uuid4())
    # Recheck the session after validation. Quotas and uniqueness decisions
    # share the write transaction with the insert, including concurrent uploads.
    with authorized(request, admin=True) as (db, _):
        if db.execute("SELECT 1 FROM furniture_models WHERE name_key = ?", (meta.name_key,)).fetchone():
            raise HTTPException(409, _DUPLICATE_NAME)
        if db.execute("SELECT 1 FROM furniture_models WHERE digest = ?", (digest,)).fetchone():
            raise HTTPException(409, "该模型文件已导入")
        count, used = db.execute("SELECT count(*), COALESCE(sum(length(data)), 0) FROM furniture_models").fetchone()
        if count >= MAX_MODELS or used + len(data) > MAX_LIBRARY_BYTES:
            raise HTTPException(409, "模型库最多保存 100 个模型，合计不超过 200 MiB")
        db.execute(
            """INSERT INTO furniture_models
               (id, name, name_key, category, width, depth, height, format, digest, data)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (model_id, meta.name, meta.name_key, meta.category, meta.width, meta.depth, meta.height,
             meta.format, digest, data),
        )
        return _model(db, model_id)


@router.post("", status_code=201)
async def upload(request: Request) -> Model:
    await asyncio.to_thread(authorize_upload, request)
    meta = _metadata(request)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(415, "请上传二进制模型文件")
    data = await read_upload(request, MAX_MODEL_BYTES, _TOO_LARGE, "模型文件传输不完整")
    return await asyncio.to_thread(_store, request, meta, data)


@router.patch("/{model_id}")
def edit(request: Request, model_id: str, details: Details) -> Model:
    with authorized(request, admin=True) as (db, _):
        _model(db, model_id)
        if db.execute("SELECT 1 FROM furniture_models WHERE name_key = ? AND id != ?",
                      (details.name_key, model_id)).fetchone():
            raise HTTPException(409, _DUPLICATE_NAME)
        db.execute(
            """UPDATE furniture_models SET name = ?, name_key = ?, category = ?, width = ?, depth = ?, height = ?
               WHERE id = ?""",
            (details.name, details.name_key, details.category, details.width, details.depth, details.height, model_id),
        )
        return _model(db, model_id)


@router.get("/{model_id}/file")
def download(request: Request, model_id: str) -> Response:
    with authorized(request, admin=True) as (db, _):
        row = db.execute("SELECT data FROM furniture_models WHERE id = ?", (model_id,)).fetchone()
        if not row:
            raise HTTPException(404, _NOT_FOUND)
    # Even a source .gltf is packed into a self-contained GLB before upload.
    return Response(row["data"], media_type="model/gltf-binary", headers={
        "X-Content-Type-Options": "nosniff", "Content-Disposition": 'attachment; filename="model.glb"',
    })


@router.delete("/{model_id}", status_code=204)
def remove(request: Request, model_id: str) -> None:
    with authorized(request, admin=True) as (db, _):
        if _model(db, model_id).uses:
            raise HTTPException(409, "模型仍在户型中使用，请先移除并保存户型")
        db.execute("PRAGMA secure_delete = ON")
        db.execute("DELETE FROM furniture_models WHERE id = ?", (model_id,))
