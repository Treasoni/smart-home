"""Administrator bridge to the combined installation's local update service."""

import os
from typing import Literal

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .security import authorized

router = APIRouter(prefix="/api/updates")
_NUMBER = r"(?:0|[1-9][0-9]{0,8})"


class Upgrade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(pattern=rf"^v{_NUMBER}\.{_NUMBER}\.{_NUMBER}$")


class Status(BaseModel):
    model_config = ConfigDict(strict=True)

    enabled: Literal[True]
    current: str
    latest: str | None
    notes: str
    changes: list[Literal["hub", "cinema"]]
    checkedAt: str | None
    phase: Literal["idle", "checking", "downloading", "backup", "installing", "verifying",
                   "rollback", "success", "restored", "failed", "attention"]
    message: str
    taskId: str | None
    available: bool


def _enabled(request: Request) -> bool:
    # Recheck the session for every operation. Release the SQLite lock before
    # contacting a service that may itself stop the hub and back up this DB.
    with authorized(request, admin=True):
        enabled = request.state.combined and os.getenv("SMART_HOME_UPDATES") == "1"
        if not enabled and request.method != "GET":
            raise HTTPException(404, "此设备未启用系统更新")
        return enabled


async def _call(path: Literal["/status", "/check", "/apply"], upgrade: Upgrade | None = None) -> Status:
    # Never pass on the browser's path, query, credentials or arbitrary JSON.
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.AsyncHTTPTransport(uds="/run/updater/service.sock", trust_env=False),
            base_url="http://updater", trust_env=False, follow_redirects=False, timeout=5,
        ) as client:
            result = await client.request(
                "GET" if path == "/status" else "POST", path, json=upgrade.model_dump() if upgrade else None,
            )
        if result.status_code in (400, 409, 422, 429):
            error = result.json()
            if isinstance(error, dict) and isinstance(error.get("detail"), str):
                raise HTTPException(result.status_code, error["detail"])
        if not result.is_success:
            raise HTTPException(503, "系统更新服务暂时不可用")
        return Status.model_validate_json(result.content)
    except (httpx2.HTTPError, OSError):
        raise HTTPException(503, "暂时无法连接系统更新服务") from None
    except ValueError:
        raise HTTPException(502, "系统更新服务返回的状态无效") from None


@router.get("")
async def status(enabled: bool = Depends(_enabled)) -> Status | dict[str, bool]:
    return await _call("/status") if enabled else {"enabled": False}


@router.post("/check", dependencies=[Depends(_enabled)])
async def check() -> Status:
    return await _call("/check")


@router.post("/apply", dependencies=[Depends(_enabled)])
async def apply(upgrade: Upgrade) -> Status:
    return await _call("/apply", upgrade)
