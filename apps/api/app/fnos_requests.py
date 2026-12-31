"""HTTP surface for shared requests and the separate administrator review queue."""
import asyncio
import json
import time
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fnos_acquire as acquire, fnos_catalog as catalog, fnos_live, fnos_sources, providers, setup
from . import fnos_model
from . import fnos_companion as companion, fnos_discovery as discovery, fnos_quality, fnos_resources, fnos_review, settings
from .transfer_types import Drive
from .fnos_follows import Numbering, Preview, Rule

admin = APIRouter(prefix="/fnos")
family = APIRouter(prefix="/api/cinema/requests")


class Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class SourceConfig(Body):
    revision: int = Field(ge=0)
    mode: Literal["demo", "pansou", "manual", "sites"]
    url: str = Field(default="", max_length=1024)
    token: str = Field(default="", max_length=4096)
    clear_token: bool = False
    bundled: bool = False


class Manual(Body):
    url: str = Field(min_length=1, max_length=4096)
    label: str = Field(min_length=1, max_length=256)
    files: list[str] = Field(default_factory=list, max_length=100)
    code: str = Field(default="", max_length=16)


class Revision(Body):
    revision: int = Field(ge=0)


class ReceiveExisting(Revision):
    generation: int = Field(ge=0)
    drive: Drive
    confirmed: bool


class LowerQuality(Body):
    quality: fnos_quality.Quality


class ChangeQuality(Body):
    # Explicit null means unrestricted. Omitting expected retains the original
    # "accept a currently available lower offer" contract.
    expected: fnos_quality.Quality | None
    quality: fnos_quality.Quality | None


class Probe(Revision):
    title: str = Field(min_length=1, max_length=80)
    name: str = Field(default="", max_length=40)
    kind: Literal["auto", "json", "html", "plugin"] = "auto"
    url: str = Field(default="", max_length=1024)
    parameter: str = Field(default="", max_length=32)
    plugin: str = Field(default="", max_length=48)


class Enable(Revision):
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$")


class Change(Revision):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    action: Literal["disable", "remove"]


class AISettings(Revision):
    enabled: bool
    url: str = Field(default="", max_length=1024)
    model: str = Field(default="", max_length=80)
    key: str = Field(default="", max_length=4096, repr=False)


class Suggestions(Revision):
    title: str = Field(default="", max_length=80)
    catalog: str = Field(default="", max_length=1024)
    ai: bool = False
    auto_test: bool = False


class Discovery(Revision):
    url: str = Field(min_length=1, max_length=1024)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256, repr=False)
    token: str = Field(default="", max_length=4096, repr=False)


class Connection(Revision):
    enabled: bool
    url: str = Field(default="", max_length=1024)
    token: str = Field(default="", max_length=4096, repr=False)
    ticket: str = Field(default="", max_length=32)
    library: str = Field(default="", max_length=128)


class Mount(Revision):
    drive: Drive
    enabled: bool


class Destination(Mount):
    credential: str = Field(default="", max_length=16384, repr=False)
    destination: str = Field(default="", max_length=512)
    staging: str | None = Field(default=None, max_length=512)


class Sample(Revision):
    drive: Drive


class Inspection(Revision):
    bundle: bool = False


class Save(Inspection):
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$")
    authorized: bool


def _session(request):
    return request.cookies.get(setup._cookie(request), "")


def _current(request, edit):
    store = request.app.state.setup
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if store.revision != edit.revision:
        raise HTTPException(409, "设置已发生变化，请刷新后重新核对")


class ReviewEdit(Body):
    action: Literal["list", "identify", "probe", "save", "dismiss"]
    ticket: str = Field(default="", pattern=r"^[0-9a-f]{32}$", repr=False)
    confirmed: bool = False
    duplicate: bool = False
    alias: str = Field(default="", max_length=64, repr=False)


class VideoSample(Body):
    action: Literal["sample"] = "sample"
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$", repr=False)
    size: int = Field(gt=0, le=2**53 - 1)
    header: str = Field(max_length=8388608, repr=False)
    tail: str = Field(max_length=2796204, repr=False)


@admin.post("/requests/{job}/review")
async def review_file(job: str, edit: ReviewEdit, request: Request):
    if ((edit.action != "save" and (edit.duplicate or edit.alias))
            or (edit.action == "list") == bool(edit.ticket)
            or edit.confirmed and edit.action in ("list", "probe")):
        raise HTTPException(422, "请重新选择要核对的文件。")
    return await fnos_review.process(request, job, edit, _session(request))


@admin.post("/requests/{job}/sample")
async def sample_file(job: str, request: Request):
    # Bound the body before parsing even when the API runs without Nginx.
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > 11 * 1024 * 1024:
            raise HTTPException(413, "视频样本过大。")
        data.extend(block)
    try:
        edit = VideoSample.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, "视频样本格式有误。") from None
    del data
    await setup._guard(request)
    return await fnos_review.process(request, job, edit, _session(request))


@admin.post("/requests/{job}/receive")
async def receive_existing(job: str, edit: ReceiveExisting, request: Request):
    _current(request, edit)
    if not edit.confirmed:
        raise HTTPException(422, "请确认有权转存这条订阅。")
    return fnos_resources.enable(request.app.state.jobs, job, edit)


@admin.get("/search")
async def search_settings(request: Request):
    store, jobs = request.app.state.setup, request.app.state.jobs
    controller = await companion.status(jobs)
    bundled = store.values.get("FNOS_PANSOU_BUNDLED") == "1"
    return {**acquire.settings(store), "revision": store.revision, "follows": jobs.follows.listing(admin=True),
            "player_drives": discovery.preferred_drives(store),
            "discovery": discovery.settings(store),
            "bundles": jobs.bundles.listing(),
            "bundled_pansou": discovery.bundled_available(), "using_bundled": bundled, "companion": controller,
            "search_configured": "FNOS_SEARCH_MODE" in store.values,
            "wall_only": jobs.wall_only,
            "mode": jobs.mode, "url": "" if bundled else store.values.get("FNOS_PANSOU_URL", ""),
            "has_token": bool(store.values.get("FNOS_PANSOU_TOKEN")), "items": jobs.listing(admin=True)}


async def check_bundled():
    if companion.managed():
        raise HTTPException(409, "请在影视墙设置中启用自动找片。")
    if not discovery.bundled_available():
        raise HTTPException(409, "请更新原安装后重试，或接入已有找片服务。")
    try:
        async with asyncio.timeout(6), providers._client() as client:
            body = await providers._json(client, "GET", discovery.BUNDLED_URL + "/api/health")
        if body.get("status") != "ok" or body.get("auth_enabled") is not False:
            raise ValueError
    except providers._FAILURES:
        raise HTTPException(422, "暂时连不上配套找片服务，请稍后重试。") from None


@admin.post("/search")
async def configure(request: Request, edit: SourceConfig):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    if edit.mode == "demo" and (jobs.wall_only or acquire.live(store)):
        raise HTTPException(409, "请先切回模拟片库再使用离线演示")
    if edit.mode == "sites" and not any(r["enabled"] and r["kind"] != "plugin" for r in discovery.entries(store)):
        raise HTTPException(409, "请先试搜并启用至少一个网站")
    url = token = ""
    if edit.bundled:
        if edit.mode != "pansou" or edit.url or edit.token or edit.clear_token:
            raise HTTPException(422, "使用配套 PanSou 时无需填写外部地址或令牌")
        await check_bundled()
        url = discovery.BUNDLED_URL
    elif edit.mode == "pansou":
        url = edit.url.strip().rstrip("/")
        if discovery.conflicts_with_bundle(url):
            raise HTTPException(422, "请直接选择配套 PanSou，或为外接服务使用不同的主机名")
        token = "" if edit.clear_token else edit.token.strip()
        if not token and not edit.clear_token and url == store.values.get("FNOS_PANSOU_URL"):
            token = store.values.get("FNOS_PANSOU_TOKEN", "")
        if not url or (token and token in url):
            raise HTTPException(422, "请填写独立的 PanSou 地址和可选令牌")
        try:
            # Use a fixed synthetic query, not a family member's search history.
            with settings.using(store.values):
                await fnos_sources.search(catalog.Card(id="sample-tide", kind="movie", title="连接测试", year="2026"),
                                          url, token)
        except (TimeoutError, ValueError, OSError):
            raise HTTPException(422, "PanSou 检查失败，请核对服务地址、令牌和网络") from None
    async with store.lock:
        _current(request, edit)
        stop = companion.managed() and companion.active(store)
        store.save({"FNOS_SEARCH_MODE": edit.mode, "FNOS_PANSOU_URL": url, "FNOS_PANSOU_TOKEN": token,
                    "FNOS_PANSOU_PAUSED": "",
                    "FNOS_PANSOU_BUNDLED": "1" if edit.bundled else "",
                    **discovery.plugin_reset(store, url, bundled=edit.bundled)})
        jobs.changed(source=True)
        if stop:
            await companion._stop()
        return await search_settings(request)


@admin.post("/sources/test")
async def probe_source(request: Request, edit: Probe):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    try:
        with settings.using(store.values):
            async with asyncio.timeout(18):
                entry, results = await discovery.test(store, edit)
    except LookupError:
        raise HTTPException(422, "没有找到可核对的分享，请更换试搜片名或检查网站格式") from None
    except TimeoutError:
        raise HTTPException(422, "试搜超时，请稍后重试") from None
    except (ValueError, OSError, RecursionError):
        raise HTTPException(422, "试搜失败，请检查公开搜索页、接口参数或 PanSou 插件") from None
    _current(request, edit)
    ticket = jobs.tickets.issue((_session(request), edit.revision, "source"), entry)
    return {"ticket": ticket, "source": entry, "count": len(results),
            "examples": [f"{c.provider} · {c.label}" for c in results[:3]]}


@admin.post("/sources/discover")
async def suggestions(request: Request, edit: Suggestions):
    _current(request, edit)
    config = discovery.personal(request.app.state.setup) if edit.ai else None
    if edit.ai and not config:
        raise HTTPException(409, "请先保存个人 AI 设置")
    if edit.auto_test and not edit.title.strip():
        raise HTTPException(422, "请填写试搜片名")
    try:
        with settings.using(request.app.state.setup.values):
            async with asyncio.timeout(18):
                rows = await discovery.advisor.discover(config, edit.catalog.strip(), edit.title)
    except discovery.advisor.DiscoveryError as exc:
        raise HTTPException(422, str(exc)) from None
    except (ValueError, OSError, TimeoutError, RecursionError):
        raise HTTPException(422, "未能获取推荐，请检查目录格式或个人 AI 连接") from None
    _current(request, edit)
    if edit.auto_test:
        async def preview(row):
            try:
                probe = Probe(revision=edit.revision, title=edit.title,
                              **{k: row[k] for k in ("name", "kind", "url", "parameter", "plugin")})
                row["preview"] = await probe_source(request, probe)
            except ValidationError:
                row["error"] = "来源格式不受支持"
            except HTTPException as exc:
                if exc.status_code != 422:
                    raise
                row["error"] = exc.detail

        await asyncio.gather(*(preview(row) for row in rows[:3]))
        _current(request, edit)
    return {"suggestions": rows}


@admin.post("/sources/enable")
async def enable_source(request: Request, edit: Enable):
    store, jobs = request.app.state.setup, request.app.state.jobs
    async with store.lock:
        _current(request, edit)
        row = jobs.tickets.take(edit.ticket, (_session(request), edit.revision, "source"))
        others = [r for r in discovery.entries(store) if r["id"] != row["id"]]
        if len(others) >= discovery.MAX_SOURCES:
            raise HTTPException(409, "最多保留 6 个来源，请先移除不再使用的来源")
        if any(r["name"] == row["name"] for r in others):
            raise HTTPException(409, "来源名称已使用，请换一个名称重新试搜")
        others.append(dict(row, enabled=True, status="已通过试搜"))
        store.save({discovery.SITES: json.dumps(others)})
        jobs.changed(source=True)
        return await search_settings(request)


@admin.post("/sources/change")
async def change_source(request: Request, edit: Change):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        rows = discovery.entries(store)
        match = next((row for row in rows if row["id"] == edit.id), None)
        if not match:
            raise HTTPException(404, "找不到该来源")
        if edit.action == "remove":
            rows.remove(match)
        else:
            match.update(enabled=False, status="已停用，请重新试搜")
        store.save({discovery.SITES: json.dumps(rows)})
        request.app.state.jobs.changed(source=True)
        return await search_settings(request)


def _ai_config(store, edit: AISettings, *, listing=False):
    try:
        return discovery.credentials(store, edit, listing=listing)
    except ValueError:
        raise HTTPException(422, "请核对公网 HTTPS 地址和密钥。更换地址需重新输入密钥，测试或保存还需模型 ID。") from None


@admin.post("/sources/ai/models")
async def available_models(request: Request, edit: AISettings):
    _current(request, edit)
    store = request.app.state.setup
    config = _ai_config(store, edit, listing=True)
    if not config:
        raise HTTPException(422, "请先填写模型服务地址和密钥。")
    try:
        with settings.using(store.values):
            models = await fnos_model.models(json.loads(config))
    except (ValueError, OSError, RecursionError) as exc:
        raise HTTPException(422, fnos_model.diagnostic(exc, listing=True)) from None
    finally:
        _current(request, edit)
    return {"models": models}


@admin.post("/sources/ai/test")
async def test_ai_connection(request: Request, edit: AISettings):
    _current(request, edit)
    store = request.app.state.setup
    config = _ai_config(store, edit)
    if not config:
        raise HTTPException(422, "请先填写要测试的模型设置")
    try:
        with settings.using(store.values):
            await discovery.advisor.check_connection(json.loads(config))
    except discovery.advisor.DiscoveryError as exc:
        raise HTTPException(422, str(exc)) from None
    except (ValueError, OSError, RecursionError) as exc:
        raise HTTPException(422, fnos_model.diagnostic(exc, listing=False)) from None
    finally:
        _current(request, edit)
    return {"ok": True}


@admin.post("/sources/ai")
async def ai_settings(request: Request, edit: AISettings):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        from . import fnos_skill_worker as native
        model = _ai_config(store, edit)
        changes = {discovery.AI: model,
                   discovery.APPROVED_ROUTE: fnos_model.endpoint(json.loads(model)["url"]) if model else ""}
        # Approval to send file names belongs to one model configuration only.
        if model != store.values.get(discovery.AI):
            for drive in native.DRIVES:
                profile = native.profile(store, drive)
                if profile.get("auto"):
                    changes[native.key(drive)] = json.dumps(dict(profile, auto=""))
        store.save(changes)
        return await search_settings(request)


@admin.post("/libraries")
async def libraries(edit: Discovery, request: Request):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    current = acquire.live(store)
    url = edit.url.strip()
    try:
        if edit.username or edit.password:
            token = await fnos_live.authorize(url, edit.username, edit.password)
        else:
            token = edit.token.strip() or (current.token if current and current.url == url else "")
        if not token:
            raise ValueError
        rows = await fnos_live.libraries(url, token)
    except ValueError:
        raise HTTPException(422, "无法获取片库，请核对 HTTPS 地址、证书、影视账号及兼容服务") from None
    _current(request, edit)
    ticket = jobs.tickets.issue((_session(request), edit.revision, "login", url),
                                (token, {row["id"] for row in rows}))
    return {"ticket": ticket, "libraries": rows}


async def verify_connection(request: Request, edit: Connection, current=None):
    _current(request, edit)
    jobs = request.app.state.jobs
    url = edit.url.strip()
    token = edit.token.strip()
    if edit.ticket:
        token, ids = jobs.tickets.take(edit.ticket, (_session(request), edit.revision, "login", url))
        if edit.library not in ids:
            raise HTTPException(409, "请重新选择共享片库")
    elif not token and current and (url, edit.library) == (current.url, current.library_id):
        token = current.token
    try:
        config = fnos_live.Config(url=url, library_id=edit.library, token=token)
        await fnos_live.probe(config)
    except ValueError:
        raise HTTPException(422, "无法核对指定片库，请检查地址、兼容服务和授权范围后重新连接") from None
    _current(request, edit)
    return config


@admin.post("/live")
async def connection(edit: Connection, request: Request):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    current, config = acquire.live(store), None
    if edit.enabled:
        if not store.values.get("FNOS_TOKEN") or jobs.mode == "demo":
            raise HTTPException(409, "请先设置 TMDB 和非演示找片来源")
        config = await verify_connection(request, edit, current)
    async with store.lock:
        _current(request, edit)
        changes = {"FNOS_LIVE": config.model_dump_json() if config else ""}
        if not config or not current or acquire.scope(current) != acquire.scope(config):
            changes.update({acquire.key(provider): "" for provider in acquire.DRIVES})
            changes[acquire.MOUNTS] = ""
        store.save(changes)
        jobs.changed()
        return await search_settings(request)


@admin.post("/mounts")
async def configure_mount(edit: Mount, request: Request):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        changes = acquire.mount_change(store, edit)
        if changes:
            store.save(changes)
        return await search_settings(request)


@admin.post("/candidates/{candidate}/watch")
async def watch(candidate: str, edit: Revision, request: Request):
    async with request.app.state.setup.lock:
        _current(request, edit)
        request.app.state.jobs.watch(candidate)
        return await search_settings(request)


@admin.post("/requests/{job}/unwatch")
async def unwatch(job: str, edit: Revision, request: Request):
    async with request.app.state.setup.lock:
        _current(request, edit)
        request.app.state.jobs.unwatch(job)
        return await search_settings(request)


@admin.post("/drives")
async def configure_drive(edit: Destination, request: Request):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        changes = acquire.drive_change(store, edit)
        if changes:
            store.save(changes)
            request.app.state.jobs.changed(source=False)
        return await search_settings(request)


@admin.post("/candidates/{candidate}/inspect")
async def inspect(candidate: str, edit: Inspection, request: Request):
    _current(request, edit)
    result = await request.app.state.jobs.inspect(candidate, edit.revision, _session(request), bundle=edit.bundle)
    _current(request, edit)
    return result


@admin.post("/candidates/{candidate}/save", status_code=202)
async def save(candidate: str, edit: Save, request: Request):
    _current(request, edit)
    if not edit.authorized:
        raise HTTPException(422, "请先核对文件和接收目录并确认授权")
    request.app.state.jobs.enqueue(candidate, edit, _session(request))
    return {"ok": True}


@admin.post("/requests/{job}/sample-bundle")
async def sample_bundle(job: str, edit: Sample, request: Request):
    _current(request, edit)
    if request.app.state.jobs.wall_only:
        raise HTTPException(409, "选片模式不支持模拟转存")
    request.app.state.jobs.bundles.sample(job, edit.drive)
    return {"ok": True}


@admin.post("/bundles/{bundle}/retry")
async def retry_bundle(bundle: str, edit: Revision, request: Request):
    _current(request, edit)
    request.app.state.jobs.bundles.retry(bundle)
    return {"ok": True}


@admin.post("/requests/{job}/manual")
async def manual(job: str, body: Manual, request: Request):
    request.app.state.jobs.manual(job, body)
    return {"ok": True}


@admin.post("/requests/{job}/retry")
async def retry(job: str, body: Body, request: Request):
    request.app.state.jobs.retry(job)
    return {"ok": True}


@admin.post("/follows/{follow}/numbering")
async def numbering(follow: str, edit: Numbering, request: Request):
    return request.app.state.jobs.follows.numbering(follow, edit, _session(request))


@admin.post("/follows/{follow}/release")
async def release(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.refresh(follow, release=True)
    return {"ok": True}


@admin.post("/candidates/{candidate}/confirm")
async def confirm(candidate: str, body: Body, request: Request):
    request.app.state.jobs.confirm(candidate)
    return {"ok": True}


async def _write(request: Request):
    guard_action(request, "request")


def guard_origin(request: Request, action: str):
    headers = request.headers
    host = headers.get("host", "").lower()
    origin = ("https://" if setup._https(request) else "http://") + host
    if (not host or headers.get("origin", "").lower() != origin
            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or headers.get("x-cinema-action") != action
            or headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
        raise HTTPException(403, "请从当前影视墙操作")


def guard_action(request: Request, action: str):
    guard_origin(request, action)
    # One household, one budget. Never trust a user-provided device or forwarding header.
    recent: deque = request.app.state.request_times
    now = time.monotonic()
    while recent and recent[0] <= now - 60:
        recent.popleft()
    if len(recent) >= 60:
        raise HTTPException(429, "操作频繁，请稍后再试")
    recent.append(now)


@family.get("")
async def subscriptions(request: Request):
    jobs = request.app.state.jobs
    return {"items": jobs.listing(), "follows": jobs.follows.listing(), "wall_only": jobs.wall_only,
            "player": jobs.store.values.get("FNOS_PLAYER", request.app.state.default_player),
            "live": not jobs.wall_only and bool(acquire.live(jobs.store))}


@family.post("/episodes", dependencies=[Depends(_write)])
async def episodes(body: Preview, request: Request):
    return await request.app.state.jobs.follows.preview(body.target)


@family.post("/follows", dependencies=[Depends(_write)])
async def follow(body: Rule, request: Request, response: Response):
    result, created = await request.app.state.jobs.follows.create(body)
    response.status_code = 201 if created else 200
    return result


@family.post("/follows/{follow}/refresh", dependencies=[Depends(_write)])
async def refresh_follow(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.refresh(follow)
    return {"ok": True}


@family.post("/follows/{follow}/cancel", dependencies=[Depends(_write)])
async def cancel_follow(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.cancel(follow)
    return {"ok": True}


@family.get("/{job}")
async def subscription(job: str, request: Request):
    return request.app.state.jobs.get(job)


@family.post("", dependencies=[Depends(_write)])
async def subscribe(card: catalog.Card, request: Request, response: Response):
    result, created = request.app.state.jobs.subscribe(card)
    response.status_code = 202 if created else 200
    return result


@family.post("/{job}/resources", dependencies=[Depends(_write)])
async def resources(job: str, body: Body, request: Request):
    from .fnos_main import _audience

    admin = not getattr(request.state, "viewer_entry", False) and setup._signed_in(request)
    result = await fnos_resources.inspect(request.app.state.jobs, request.app.state.skills, job,
                                          session=_session(request) if admin else "",
                                          admin=admin, authorized=lambda: not admin or setup._signed_in(request))
    await _audience(request)  # Access may have been revoked during a slow provider check.
    return result


@family.post("/{job}/cancel", dependencies=[Depends(_write)])
async def cancel(job: str, body: Body, request: Request):
    return request.app.state.jobs.cancel(job)


@family.post("/{job}/quality", dependencies=[Depends(_write)])
async def accept_quality(job: str, body: LowerQuality | ChangeQuality, request: Request):
    jobs = request.app.state.jobs
    if isinstance(body, ChangeQuality):
        return jobs.change_quality(job, body.expected, body.quality)
    return jobs.accept_quality(job, body.quality)
