"""The wall owns consent. The isolated controller owns only its PanSou process."""
import asyncio
import os
import socket
import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_catalog, fnos_discovery as discovery, fnos_picks, fnos_sources, providers, setup

router = APIRouter(prefix="/fnos/companion")
_CONTROL = "http://pansou:8889/"
_START_SECONDS = 10
_CHANNEL = threading.Lock()


class Revision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)


class Impact(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    pending: int
    follows: int
    receiving: bool
    external: bool
    websites: bool


class Enable(Revision):
    confirm: Impact | None = None


class Probe(Revision):
    film: str = Field(max_length=32)


def managed():
    return os.getenv("FNOS_COMPANION") == "1" and discovery.bundled_available()


def active(store):
    return (store.values.get("FNOS_SEARCH_MODE") == "pansou"
            and store.values.get("FNOS_PANSOU_BUNDLED") == "1" and not discovery.paused(store))


def _embedded(action):
    if action not in ("status", "start", "stop"):
        raise ValueError
    # A single request at a time. Match the response after a timeout or an
    # interrupted UI operation, so a stale reply can never confirm a switch.
    with _CHANNEL, socket.fromfd(int(os.environ["FNOS_CONTROL_FD"]), socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        client.settimeout(3.7)
        ident = os.urandom(16)
        client.send(ident + action.encode("ascii"))
        for _ in range(8):
            data = client.recv(64)
            if data[:16] == ident:
                if data[16:] in (b"1", b"0"):
                    return data[16:] == b"1"
                break
        raise ValueError


async def _control(action):
    if os.getenv("FNOS_CONTROL_FD"):
        try:
            return await asyncio.to_thread(_embedded, action)
        except (OSError, ValueError, OverflowError):
            raise HTTPException(503, "内置找片暂时不可用，请重试。其他功能仍可使用。") from None
    # Fixed endpoint and empty body. Never forward a session, secret, or user-supplied URL.
    try:
        async with asyncio.timeout(4), providers._client() as client:
            data = await providers._json(client, "POST", _CONTROL + action, headers={"X-Cinema-Control": "1"})
        if type(data.get("running")) is bool:
            return data["running"]
    except providers._FAILURES:
        pass
    raise HTTPException(503, "联系不上自动找片组件。请稍后重试，其他功能仍可使用。")


async def _healthy():
    try:
        async with asyncio.timeout(2), providers._client() as client:
            data = await providers._json(client, "GET", discovery.BUNDLED_URL + "/api/health")
        return data.get("status") == "ok" and data.get("auth_enabled") is False
    except providers._FAILURES:
        return False


async def _stop():
    try:
        return not await _control("stop")
    except HTTPException:
        return False


async def run_jobs(jobs):
    # On restart, reconciliation launches the worker asynchronously. Avoid
    # spending a due job's first attempt before the worker opens its listener.
    # This only delays the queue, never the web server or local playback.
    if managed() and active(jobs.store):
        try:
            async with asyncio.timeout(_START_SECONDS):
                while active(jobs.store) and not await _healthy():
                    await asyncio.sleep(0.25)
        except TimeoutError:
            pass
    await jobs.run()


async def reconcile(store):
    """Restore a previous explicit choice after either container restarts. Never create jobs."""
    while managed():
        try:
            running = await _control("status")
            desired = active(store)
            if running != desired:
                # Recheck after acquiring the lock. A click may have raced the status read.
                async with store.lock:
                    if running != active(store):
                        await _control("start" if active(store) else "stop")
        except HTTPException:
            pass  # Isolation is intentional. A missing controller must not block cinema.
        await asyncio.sleep(15)


def _impact(jobs):
    store = jobs.store
    pending, follows = jobs.search_counts()
    return Impact(pending=pending, follows=follows, receiving=bool(discovery.receiving_drives(store)),
                  external=bool(store.values.get("FNOS_PANSOU_URL")) and store.values.get("FNOS_PANSOU_BUNDLED") != "1",
                  websites=jobs.mode == "sites")


async def status(jobs):
    if not managed():
        return None
    try:
        async with asyncio.timeout(2):
            running = await _control("status")
            ready = running and await _healthy()
    except (TimeoutError, HTTPException):
        running, ready = None, False
    return {"enabled": active(jobs.store), "paused": discovery.paused(jobs.store),
            "running": running, "ready": ready, "impact": _impact(jobs),
            "films": [{"id": item.id, "title": item.title} for item in fnos_picks.SELECTION.items]}


def _current(request, edit):
    if not managed():
        raise HTTPException(409, "请先升级原安装，或继续使用已有的找片服务。")
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if request.app.state.setup.revision != edit.revision:
        raise HTTPException(409, "设置已变化，请刷新后重新核对。")


def _confirm(jobs, edit):
    impact = _impact(jobs)
    if (impact.pending or impact.follows or impact.external or impact.websites) and edit.confirm != impact:
        raise HTTPException(409, "现有找片来源或待办已变化，请核对后再开启。")


@router.post("/enable")
async def enable(request: Request, edit: Enable):
    store, jobs = request.app.state.setup, request.app.state.jobs
    async with store.lock:
        _current(request, edit)
        was_active = active(store)
        if not was_active:
            _confirm(jobs, edit)
        try:
            if not was_active or not await _healthy():
                if not await _control("start"):
                    raise HTTPException(503, "自动找片未能启动，请重试。")
                async with asyncio.timeout(_START_SECONDS):
                    while not await _healthy():
                        await asyncio.sleep(0.35)
            _current(request, edit)
            if not was_active:
                # Never silently include a new subscription created while PanSou was starting.
                _confirm(jobs, edit)
                store.save({"FNOS_SEARCH_MODE": "pansou", "FNOS_PANSOU_BUNDLED": "1",
                            "FNOS_PANSOU_PAUSED": "", "FNOS_PANSOU_URL": discovery.BUNDLED_URL,
                            "FNOS_PANSOU_TOKEN": "",
                            **discovery.plugin_reset(store, discovery.BUNDLED_URL, bundled=True)})
                jobs.preferences_changed("已启用自动找片，正在寻找资源")
            return {"revision": store.revision}
        except TimeoutError:
            raise HTTPException(503, "自动找片还未就绪，请重试。原设置已保留。") from None
        finally:
            if not active(store):
                await _stop()


@router.post("/pause")
async def pause(request: Request, edit: Revision):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        if active(store):
            # Invalidate in-flight searches before the stop call. A missing controller
            # cannot leave the scheduler authorized to send more household titles.
            store.save({"FNOS_PANSOU_PAUSED": "1"})
            request.app.state.jobs.pause_companion()
        return {"revision": store.revision, "stopped": await _stop()}


@router.post("/probe")
async def probe(request: Request, edit: Probe):
    _current(request, edit)
    if not active(request.app.state.setup):
        raise HTTPException(409, "请先启用自动找片。")
    film = next((item for item in fnos_picks.SELECTION.items if item.id == edit.film), None)
    if not film:
        raise HTTPException(422, "请从片单选择一部有权访问的影片。")
    card = fnos_catalog.Card(id=film.id, kind=film.kind, title=film.title, year=film.year)
    try:
        # A direct, read-only probe. No subscriptions, fallback websites, model, or drive calls.
        results = await fnos_sources.search(card, discovery.BUNDLED_URL, "")
    except (ValueError, OSError, RecursionError) as error:
        _current(request, edit)
        if isinstance(error, TimeoutError):
            detail = "试搜超时，来源响应较慢。请稍后重试，已订阅的影片会继续查找。"
        elif isinstance(error, (fnos_sources.SearchUnavailable, OSError)):
            detail = "暂时连不上内置 PanSou。请稍后重试，若仍失败可暂停后重新启用。"
        else:
            detail = "内置 PanSou 返回异常，暂时无法读取搜索结果。请稍后重试。"
        raise HTTPException(503, detail) from None
    _current(request, edit)
    return {"count": sum(item.verdict != "invalid" for item in results)}
