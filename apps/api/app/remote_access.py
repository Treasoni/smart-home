"""Administrator access to the installation's public domain binding."""

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Literal

import httpx2
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import remote_activation
from .connect import qr_image
from .remote_config import ACCESS_LIMIT, PREFIX, AccessConfig, FrpConfig, RemoteConfig, replace_file
from .security import authorized


router = APIRouter(prefix="/api/account/remote-access", tags=["remote-access"])
binding_lock = threading.Lock()


class DomainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix: str


class ActivationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str


class FactoryConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: bool


class RemoteStatus(BaseModel):
    status: Literal["disabled", "unbound", "online", "offline", "revoked", "activation_required",
                    "activation_failed", "factory_ready", "factory_failed", "activating", "activation_waiting", "activation_config_error"]
    base_domain: str | None = None
    prefix: str | None = None
    url: str | None = None
    qr: str | None = None


class ControlUnavailable(Exception):
    pass


class ControlRevoked(Exception):
    pass


def request_binding(client, cfg: AccessConfig, method: str, prefix: str | None) -> str | None:
    payload = {"json": {"prefix": prefix}} if method == "PUT" else {}
    try:
        with client.stream(method, cfg.control_url + "/v1/binding",
                           headers={"Authorization": f"Bearer {cfg.control_token}"}, **payload) as response:
            if response.status_code == 409:
                raise HTTPException(409, "这个域名前缀已被占用，请换一个试试")
            if response.status_code == 422:
                raise HTTPException(422, "这个域名前缀不可用，请换一个试试")
            if response.status_code == 429:
                raise HTTPException(429, "申请过于频繁，请稍后再试")
            if response.status_code == 401:
                raise ControlRevoked
            if response.status_code != 200:
                raise ControlUnavailable
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > ACCESS_LIMIT:
                    raise ControlUnavailable
            value = json.loads(body)
            if not isinstance(value, dict) or value.get("domain") != cfg.domain or "prefix" not in value:
                raise ControlUnavailable
            bound = value["prefix"]
            if bound is not None and (not isinstance(bound, str) or not PREFIX.fullmatch(bound)):
                raise ControlUnavailable
            expected_url = f"https://{bound}.{cfg.domain}/" if bound else None
            if value.get("url") != expected_url or (method in {"PUT", "DELETE"} and bound != prefix):
                raise ControlUnavailable
            return bound
    except (httpx2.HTTPError, ValueError) as exc:
        raise ControlUnavailable from exc


def is_online(client, url: str) -> bool:
    try:
        with client.stream("GET", url + "_remote/health") as response:
            return response.status_code == 204
    except httpx2.HTTPError:
        return False


def remote_status(request: Request, prefix: str | None = None) -> RemoteStatus:
    with authorized(request, admin=True):
        if not request.app.state.auto_lan or os.getenv("SMART_HOME_REMOTE_CAPABLE") != "1":
            return RemoteStatus(status="disabled")
    method = request.method
    directory = Path(request.app.state.db_path).parent / "remote"
    try:
        cfg = RemoteConfig.load(directory)
    except FileNotFoundError:
        if method == "GET":
            try:
                return RemoteStatus(status=remote_activation.state(directory))
            except (OSError, ValueError, KeyError):
                return RemoteStatus(status="activation_config_error")
        raise HTTPException(409, "这台中枢尚未开通公网连接") from None
    except (OSError, ValueError):
        raise HTTPException(503, "公网访问配置无效，请联系安装人员") from None

    with httpx2.Client(timeout=3.0, follow_redirects=False, trust_env=False) as client:
        with binding_lock:
            try:
                bound = request_binding(client, cfg, method, prefix)
                cfg.save_binding(directory, bound)
                reachable = True
            except ControlRevoked:
                cfg.save_binding(directory, None)
                if method == "GET":
                    return RemoteStatus(status="revoked")
                raise HTTPException(409, "设备已停用公网连接，请联系安装人员") from None
            except ControlUnavailable:
                if method != "GET":
                    raise HTTPException(503, "暂时无法确认域名变更，请刷新连接状态后再试") from None
                try:
                    bound = cfg.bound_prefix(directory)
                except (ValueError, OSError):
                    bound = None
                reachable = False
            except OSError:
                raise HTTPException(503, "暂时无法保存公网域名，请刷新连接状态后再试") from None
        url = f"https://{bound}.{cfg.domain}/" if bound else None
        if bound:
            status = "online" if is_online(client, url) else "offline"
        else:
            status = "unbound" if reachable else "offline"
        return RemoteStatus(status=status, base_domain=cfg.domain, prefix=bound, url=url,
                            qr=qr_image(url) if url else None)


def sync_binding(directory: Path) -> None:
    with binding_lock:
        try:
            cfg = RemoteConfig.load(directory)
            with httpx2.Client(timeout=3.0, follow_redirects=False, trust_env=False) as client:
                try:
                    bound = request_binding(client, cfg, "GET", None)
                except ControlRevoked:
                    bound = None
                cfg.save_binding(directory, bound)
        except (OSError, ValueError, ControlUnavailable, HTTPException):
            pass


async def follow_binding(data: Path) -> None:
    while True:
        directory = data / "remote"
        delay = await asyncio.to_thread(remote_activation.tick, directory)
        if (directory / "access.json").exists():
            await asyncio.to_thread(sync_binding, directory)
        await asyncio.sleep(delay)


def start_activation(request: Request, code: str | None = None) -> RemoteStatus:
    with authorized(request, admin=True):
        if (request.state.remote or not request.state.lan or not request.app.state.auto_lan
                or os.getenv("SMART_HOME_REMOTE_CAPABLE") != "1" or not remote_activation.endpoint()):
            raise HTTPException(403, "请从已配置开通服务的中枢家庭入口激活")
        directory = request.app.state.db_path.parent / "remote"
        try:
            if code is None:
                remote_activation.consent(directory)
            else:
                remote_activation.stage(directory, code, factory=False)
        except (BlockingIOError, FileExistsError):
            raise HTTPException(409, "开通记录已变化，请刷新状态") from None
        except (ValueError, KeyError):
            if code is None:
                raise HTTPException(503, "请检查设备的预装配置") from None
            raise HTTPException(422, "请检查自装激活码的格式") from None
        except OSError:
            raise HTTPException(503, "无法保存开通信息，请检查设备存储") from None
    return RemoteStatus(status="activating")


@router.post("/activate", status_code=202)
def activate(payload: ActivationRequest, request: Request) -> RemoteStatus:
    return start_activation(request, payload.code)


@router.post("/activate-factory", status_code=202)
def activate_factory(payload: FactoryConsent, request: Request) -> RemoteStatus:
    if not payload.confirm:
        raise HTTPException(422, "请确认是否向平台登记本机")
    return start_activation(request)


@router.get("")
def get_remote_access(request: Request) -> RemoteStatus:
    return remote_status(request)


@router.put("")
def bind_remote_access(payload: DomainRequest, request: Request) -> RemoteStatus:
    if not PREFIX.fullmatch(payload.prefix):
        raise HTTPException(422, "请输入 3 至 32 个小写字母、数字或连字符，首尾不能是连字符")
    return remote_status(request, payload.prefix)


@router.delete("")
def unbind_remote_access(request: Request) -> RemoteStatus:
    return remote_status(request)


def provision(action: str) -> None:
    directory = Path(os.environ.get("SMART_HOME_DB", "/data/smart-home.sqlite3")).parent / "remote"
    directory.mkdir(mode=0o700, exist_ok=True)
    identity = directory / "id_ed25519"
    if action == "public-key":
        if not identity.exists():
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "smart-home",
                            "-f", str(identity)], check=True, stdin=subprocess.DEVNULL, timeout=10)
        # Extract the public half from the actual private key, including after a restore.
        subprocess.run(["/usr/bin/ssh-keygen", "-y", "-f", str(identity)], check=True,
                       stdin=subprocess.DEVNULL, timeout=10)
        return
    raw = sys.stdin.buffer.read(ACCESS_LIMIT + 1)
    if len(raw) > ACCESS_LIMIT:
        raise ValueError("配置文件过大")
    if action == "factory":
        remote_activation.stage(directory, raw.decode("ascii"), factory=True)
        print("出厂凭据已写入，等待家庭管理员选择是否登记。")
        return
    with remote_activation.exclusive(directory):
        if (directory / "activation.json").exists():
            raise ValueError("已有激活记录")
        import_config(directory, identity, raw)


def import_config(directory, identity, raw):
    config = json.loads(raw)
    cfg = RemoteConfig.validate(config)
    if (directory / "access.json").exists():
        old = RemoteConfig.load(directory)
        changed = (type(cfg) is not type(old) or cfg.domain != old.domain
                   or (isinstance(cfg, FrpConfig) and cfg.device_id != old.device_id))
        if changed and old.bound_prefix(directory):
            raise ValueError("请先从管理员页面取消原公网域名绑定")
    if isinstance(cfg, RemoteConfig):
        if not identity.is_file():
            raise ValueError("请先生成这套安装的 SSH 公钥")
        host = cfg.ssh_host if cfg.ssh_port == 22 else f"[{cfg.ssh_host}]:{cfg.ssh_port}"
        replace_file(directory / "known_hosts", f"{host} {cfg.ssh_host_public_key}\n")
    replace_file(directory / "access.json", json.dumps(config) + "\n")
    print("已导入公网访问配置。请在中枢的「手机连接」绑定域名。")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"public-key", "provision", "factory"} or os.geteuid() == 0:
        raise SystemExit("用法（以中枢服务用户运行）：python -m app.remote_access {public-key|provision|factory}")
    try:
        provision(sys.argv[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("无法完成公网访问配置，请检查中枢数据卷和安装配置。") from None
