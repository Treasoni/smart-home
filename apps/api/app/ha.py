"""Admin-only HA snapshot API and periodic refresh."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from . import ha_client, ha_onboarding, ha_store
from .database import connect
from .ha_client import HAError, Snapshot
from .ha_store import HAState
from .security import authorized

router = APIRouter(prefix="/api/ha", tags=["home assistant"])
SYNC_SECONDS = 60
_CHANGED = "连接已变更，请刷新后重试"
_BINDINGS_CHANGED = "房间绑定已变更，请关闭设置并重新核对要解除的绑定"


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=1024)
    token: SecretStr = Field(min_length=1, max_length=4096)

    @field_validator("token")
    @classmethod
    def valid_token(cls, token: SecretStr) -> SecretStr:
        value = token.get_secret_value()
        if not value.isascii() or not value.isprintable() or " " in value:
            raise ValueError("请填写有效的令牌")
        return token


class ConfigureInput(ConnectionInput):
    # Omitted for first setup and credential renewal. An explicit list, even
    # an empty one, confirms that this is a different Home Assistant instance.
    replace_binding_ids: list[str] | None = None


class DisconnectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding_ids: list[str]


class ProbeResult(BaseModel):
    version: str
    device_count: int
    entity_count: int


@contextmanager
def _access(path: Path, request: Request | None, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    # Only the lifespan task runs without an HTTP request.
    if request is not None:
        with authorized(request, admin=True) as (db, _):
            yield db
    else:
        with connect(path) as db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db


def _require_version(current: sqlite3.Row, expected: int) -> None:
    if current["config_version"] != expected:
        raise HTTPException(409, _CHANGED)


def _config(path: Path, request: Request | None, config_version: int | None = None) -> sqlite3.Row:
    with _access(path, request) as db:
        current = ha_store.config(db)
        if config_version is not None:
            _require_version(current, config_version)
        return current


def _finish(
    path: Path, request: Request | None, original: sqlite3.Row,
    result: Snapshot | HAError, candidate: ConfigureInput | None = None,
) -> HAState | Literal[False] | None:
    # Recheck both session and revision under the same write lock. No network I/O here.
    with _access(path, request, write=True) as db:
        current = ha_store.config(db)
        # Refreshing a snapshot must not invalidate an open configuration form.
        # At version zero, compare revisions so DELETE still cancels a first PUT.
        if candidate is not None and original["config_version"] > 0:
            _require_version(current, original["config_version"])
        elif current["revision"] != original["revision"]:
            if request is None:
                return False  # A concurrent write won. The event listener can re-read.
            raise HTTPException(409, _CHANGED)
        if isinstance(result, HAError):
            ha_store.failed(db, result)
        elif candidate is not None:
            url = ha_client.normalize_url(candidate.url)
            # A move changes the binding ID but not the configuration version.
            # Compare the entire list under the same lock as the update.
            if candidate.replace_binding_ids is not None:
                if not ha_store.clear_confirmed_bindings(db, candidate.replace_binding_ids):
                    raise HTTPException(409, _BINDINGS_CHANGED)
            try:
                encrypted = ha_store.encrypt(path, url, candidate.token.get_secret_value())
            except HAError as error:
                raise HTTPException(503, error.message) from None
            ha_store.save(db, url, encrypted, result, new_config=True)
        else:
            ha_store.save(db, original["url"], original["encrypted_token"], result)
        return ha_store.read(db) if request is not None else None


async def _probe(
    request: Request, data: ConnectionInput, config_version: int | None = None,
) -> tuple[sqlite3.Row, Snapshot]:
    path = request.app.state.db_path
    current = await asyncio.to_thread(_config, path, request, config_version)
    try:
        url = ha_client.normalize_url(data.url)
        if (isinstance(data, ConfigureInput) and current["url"] not in (None, url)
                and data.replace_binding_ids is None):
            raise HTTPException(409, "地址已改变，请选择更换实例并确认受影响的房间绑定")
        result = await ha_client.fetch_snapshot(url, data.token.get_secret_value())
    except HAError as error:
        await asyncio.to_thread(_config, path, request, config_version)
        raise HTTPException(422 if error.code == "invalid_url" else 502, error.message) from None
    return current, result


async def _refresh(path: Path, request: Request | None = None) -> HAState | Literal[False] | None:
    current = await asyncio.to_thread(_config, path, request)
    if current["url"] is None:
        if request is None:
            return None
        raise HTTPException(409, "请先配置 Home Assistant 连接")
    if request is None and current["status"] == "auth_failed":
        return None
    try:
        token = await asyncio.to_thread(ha_store.decrypt, path, current["url"], current["encrypted_token"])
        result = await ha_client.fetch_snapshot(current["url"], token)
    except HAError as error:
        result = error
    return await asyncio.to_thread(_finish, path, request, current, result)


async def refresh_loop(path: Path, notify: Callable[[], None] | None = None) -> None:
    while True:
        try:
            await _refresh(path)
            if notify:
                notify()
        except Exception:
            # Do not log upstream details, or let a failed refresh stop future attempts.
            logging.getLogger(__name__).warning("Home Assistant 后台同步未完成，将稍后重试。")
        await asyncio.sleep(SYNC_SECONDS)


@router.get("")
def state(request: Request) -> HAState:
    with authorized(request, admin=True) as (db, _):
        return ha_store.read(db)


@router.post("/test")
async def probe(request: Request, data: ConnectionInput) -> ProbeResult:
    _, snapshot = await _probe(request, data)
    await asyncio.to_thread(_config, request.app.state.db_path, request)
    return ProbeResult(
        version=snapshot.version, device_count=len(snapshot.devices), entity_count=len(snapshot.entities),
    )


@router.put("")
async def configure(request: Request, data: ConfigureInput, config_version: int = 0) -> HAState:
    current, snapshot = await _probe(request, data, config_version)
    state = await asyncio.to_thread(_finish, request.app.state.db_path, request, current, snapshot, data)
    await request.app.state.light_channel.retire(config_version)
    return state


class OnboardingResult(BaseModel):
    state: HAState
    guidance: ha_onboarding.Guidance | None


@router.post("/onboarding")
async def onboarding(request: Request, config_version: int) -> OnboardingResult:
    path = request.app.state.db_path
    # Reconnection also triggers a background inventory refresh. Retry a lost
    # read once, but only after re-authorizing the exact same HA configuration.
    for attempt in range(2):
        current = await asyncio.to_thread(_config, path, request, config_version)
        if not current["url"]:
            raise HTTPException(409, "请先配置 Home Assistant 连接")
        try:
            token = await asyncio.to_thread(ha_store.decrypt, path, current["url"], current["encrypted_token"])
            snapshot, guidance = await ha_onboarding.inspect(current["url"], token)
        except HAError as error:
            snapshot, guidance = error, None
        try:
            state = await asyncio.to_thread(_finish, path, request, current, snapshot)
        except HTTPException as conflict:
            if conflict.status_code != 409 or attempt:
                raise
            continue
        return OnboardingResult(state=state, guidance=guidance)
    raise HTTPException(409, _CHANGED)


@router.post("/sync")
async def sync(request: Request) -> HAState:
    return await _refresh(request.app.state.db_path, request)


def _disconnect(request: Request, config_version: int, binding_ids: list[str]):
    with authorized(request, admin=True) as (db, _):
        _require_version(ha_store.config(db), config_version)
        if not ha_store.clear(db, binding_ids):
            raise HTTPException(409, _BINDINGS_CHANGED)


@router.post("/disconnect", status_code=204)
async def disconnect(request: Request, config_version: int, data: DisconnectInput):
    await asyncio.to_thread(_disconnect, request, config_version, data.binding_ids)
    await request.app.state.light_channel.retire(config_version)


@router.delete("", status_code=204)
async def disconnect_unbound(request: Request, config_version: int = 0):
    # Older clients never acknowledged bindings. They can only remove an empty connection.
    await disconnect(request, config_version, DisconnectInput(binding_ids=[]))
