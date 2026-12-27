"""Admin-only organization of a dedicated inbox on a single cloud drive."""
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import fnos_acquire, fnos_advisor, fnos_cloud_files as files, fnos_discovery, fnos_organize
from . import fnos_quality as quality, settings
from .database import connect
from .fnos_acquire import Tickets
from .fnos_drive import File
from .fnos_requests import Revision, _current, _session
from .transfer_types import Drive

router = APIRouter(prefix="/fnos/cloud")
SKILL = Path(__file__).parent / "skills/cloud-media-review/SKILL.md"


class Selection(Revision):
    drive: Drive


class Connection(Selection):
    enabled: bool
    url: str = Field(default="", max_length=1024)
    user: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=1024, repr=False)


class Preview(Selection):
    use_ai: bool = False


class Confirm(Selection):
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$", repr=False)


@dataclass(frozen=True, repr=False)
class Plan:
    job: str
    source: files.Remote
    target: tuple[str, ...]
    grade: quality.Quality | None


def _profile(store, drive):
    return json.loads(store.values.get("FNOS_CLOUD_" + drive) or "{}")


def _connection(store, drive):
    profile = _profile(store, drive)
    if not profile:
        raise HTTPException(409, "请先保存这个网盘的连接设置")
    return profile


def _public(store):
    drives = []
    for drive in fnos_acquire.DRIVES:
        profile = _profile(store, drive)
        drives.append({"drive": drive, "configured": bool(profile),
                       "url": profile.get("url", ""), "user": profile.get("user", "")})
    return {"revision": store.revision, "drives": drives, "ai_enabled": bool(fnos_discovery.personal(store))}


@router.get("")
async def configuration(request: Request):
    return _public(request.app.state.setup)


@router.post("")
async def configure(request: Request, edit: Connection):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        value = ""
        if edit.enabled:
            url, user = edit.url.strip(), edit.user.strip()
            old = _profile(store, edit.drive)
            password = edit.password
            if url == old.get("url") and user == old.get("user") and not password:
                password = old["password"]
            profile = {"url": url, "user": user, "password": password}
            try:
                files.validate(profile)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            value = json.dumps(profile)
        store.save({"FNOS_CLOUD_" + edit.drive: value})
        return _public(store)


def _plans(jobs, entries):
    # Resolve every file locally before a model is allowed to see any features.
    with connect(jobs.store.database) as db:
        cards = fnos_organize._cards(db, jobs.scope)
    result = []
    for entry in entries:
        ids = re.findall(r"(?i)tmdb(?:id)?\W*(\d+)", entry.name)
        video = File("", entry.name, entry.size)
        matches = [(job, card) for job, card in cards.items()
                   if card.year in entry.name and all(i == str(card.number) for i in ids)
                   and fnos_acquire.match(card, video)]
        if len(matches) != 1:
            continue
        job, card = matches[0]
        grade = quality.resolution(entry.name.replace(card.title, ""))
        if not quality.accepts(card.quality, grade):
            continue
        folder, base, _ = fnos_organize._layout(card)
        suffix = PurePosixPath(entry.name).suffix.lower()
        result.append(Plan(job, entry, (folder / (base + suffix)).parts, grade))
    return sorted(result, key=lambda plan: quality.rank(plan.grade))


async def _rank(config, plans):
    groups, features = {}, []
    for index, plan in enumerate(plans):
        features.append({"index": index, "group": groups.setdefault(plan.job, len(groups)),
                         "quality": plan.grade or "unknown", "format": PurePosixPath(plan.target[-1]).suffix})
    try:
        data = await fnos_advisor._chat(config, SKILL.read_text(encoding="utf-8"), features)
        order = data.get("order")
        if (set(data) == {"order"} and isinstance(order, list) and len(order) == len(plans)
                and all(type(i) is int for i in order) and sorted(order) == list(range(len(plans)))):
            return [plans[i] for i in order]
    except (ValueError, OSError, RecursionError):
        pass
    raise HTTPException(422, "模型未返回有效的候选顺序。可以关闭模型后按本地规则预览。")


def _binding(request, edit):
    return _session(request), edit.revision, edit.drive, request.app.state.jobs.scope


@router.post("/preview")
async def preview(request: Request, edit: Preview):
    state = request.app.state
    _current(request, edit)
    model = fnos_discovery.personal(state.setup) if edit.use_ai else None
    if edit.use_ai and not model:
        raise HTTPException(422, "请先在 AI 模型 API 中保存自己的模型")
    try:
        entries = await files.listing(_connection(state.setup, edit.drive))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    _current(request, edit)
    plans = _plans(state.jobs, entries)
    if model and plans:
        with settings.using(state.setup.values):
            plans = await _rank(model, plans)
        _current(request, edit)
    shown = {}
    for plan in plans:
        if plan.job in shown:
            continue
        ticket = state.cloud_plans.issue(_binding(request, edit), plan)
        shown[plan.job] = {"source": "待整理/" + plan.source.name, "target": "影视库/" + "/".join(plan.target),
                           "ticket": ticket, "ai": bool(model)}
    return {"plans": list(shown.values()), "skipped": len(entries) - len(shown)}


@router.post("/copy")
async def copy(request: Request, edit: Confirm):
    state = request.app.state
    # Consume before I/O. An uncertain outcome always requires a fresh preview.
    async with state.setup.lock:
        _current(request, edit)
        plan = state.cloud_plans.take(edit.ticket, _binding(request, edit))
        if _plans(state.jobs, [plan.source]) != [plan]:
            raise HTTPException(409, "想看记录或画质要求已变化，请重新预览")
        try:
            await files.copy(_connection(state.setup, edit.drive), plan.source, plan.target)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    return {"message": "已复制到网盘影视库，原文件保留。请在播放器中刷新目录。"}
