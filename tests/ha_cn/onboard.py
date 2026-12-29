"""Onboard only the disposable HA in the isolated, single-writer CN lab."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode


BASE = "http://ha:8123"
CLIENT = BASE + "/"
REDIRECT = {"client_id": CLIENT, "redirect_uri": CLIENT + "?auth_callback=1"}
STEPS = ("user", "core_config", "analytics", "integration")


class OnboardingError(RuntimeError):
    """Safe to report without exposing a password or token."""


def _request(path, data=None, *, bearer=None):
    # Fixed host and HTTPConnection avoid system proxies and redirects.
    headers = {}
    body = None
    if data is not None:
        if path == "/auth/token":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(data).encode()
        else:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    with closing(HTTPConnection("ha:8123", timeout=20)) as conn:
        conn.request("GET" if data is None else "POST", path, body, headers)
        response = conn.getresponse()
        # HA unregisters the onboarding views on the next successful boot.
        if response.status == 404 and path == "/api/onboarding":
            return None
        if response.status != 200:
            raise OnboardingError(f"HA 初始化请求失败，HTTP {response.status}")
        return json.loads(response.read(65536))


def _steps():
    rows = _request("/api/onboarding")
    if rows is None:
        return None
    if isinstance(rows, list) and len(rows) == len(STEPS):
        result = {row["step"]: row.get("done") for row in rows
                  if isinstance(row, dict) and row.get("step") in STEPS}
        if len(result) == len(STEPS) and all(isinstance(done, bool) for done in result.values()):
            return result
    raise OnboardingError("无法确认 HA 初始化步骤")


def _field(data, key):
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value or not value.isascii() or not value.isprintable():
        raise OnboardingError("HA 初始化凭据缺失或无效")
    return value


def _save(state, record):
    # Persist the random owner before the first POST. Once a refresh token
    # exists it replaces the temporary login, even across a later restart.
    with NamedTemporaryFile(dir=state.parent, mode="w", delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(record, out)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, state)
        finally:
            tmp.unlink(missing_ok=True)


def _load(state):
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.parent.is_symlink() or state.parent.stat().st_mode & 0o077:
        raise OnboardingError("需要私有的 HA 测试状态目录")
    try:
        info = state.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise OnboardingError("需要私有的 HA 测试状态文件")
    record = json.loads(state.read_bytes())
    if not isinstance(record, dict) or set(record) not in ({"username", "password"}, {"refresh_token"}):
        raise OnboardingError("无法识别 HA 测试状态文件")
    return {key: _field(record, key) for key in record}


def _resume_login(owner):
    # Only for a lost response between owner creation and token persistence.
    flow = _request("/auth/login_flow", {**REDIRECT, "handler": ["homeassistant", None]})
    flow_id = _field(flow, "flow_id")
    if (flow.get("type") != "form" or flow.get("step_id") != "init"
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", flow_id)):
        raise OnboardingError("无法继续测试家庭的登录流程")
    result = _request(f"/auth/login_flow/{flow_id}", {"client_id": CLIENT, **owner})
    if _field(result, "type") != "create_entry":
        raise OnboardingError("无法确认测试家庭管理员身份")
    return _field(result, "result")


def _attempt(state):
    saved = _load(state)
    steps = _steps()
    if saved is None:
        if not steps or any(steps.values()):
            raise OnboardingError("拒绝接管已有或状态未知的 HA")
        saved = {"username": "lab_" + secrets.token_hex(8), "password": secrets.token_urlsafe(32)}
        _save(state, saved)

    if "refresh_token" in saved:
        if steps and not steps["user"]:
            raise OnboardingError("HA 与已保存的测试家庭不符")
        tokens = _request("/auth/token", {"grant_type": "refresh_token", "client_id": CLIENT, **saved})
    else:
        if not steps or any(steps[step] for step in STEPS[1:]):
            raise OnboardingError("拒绝接管其他 HA 或已完成的家庭")
        if steps["user"]:
            code = _resume_login(saved)
        else:
            created = _request("/api/onboarding/users", {
                **saved, "name": "CN Lab", "language": "zh-Hans", "client_id": CLIENT,
            })
            code = _field(created, "auth_code")
        tokens = _request("/auth/token", {
            "grant_type": "authorization_code", "client_id": CLIENT, "code": code,
        })
        _save(state, {"refresh_token": _field(tokens, "refresh_token")})

    access = _field(tokens, "access_token")
    if steps and not all(steps.values()):
        for step in STEPS[1:]:
            if not steps[step]:
                data = REDIRECT if step == "integration" else {}
                _request(f"/api/onboarding/{step}", data, bearer=access)
        final = _steps()
        if not final or not all(final.values()):
            raise OnboardingError("HA 初始化尚未完成")
    return access


def bootstrap(base: str, state: Path, *, claimed: bool) -> str:
    """Return a short-lived bearer. Call again to resume or refresh this lab."""
    if base != BASE or claimed is not True:
        raise OnboardingError("只允许已认领的隔离测试家庭")
    for retry in (False, True):
        try:
            return _attempt(state)
        except (OSError, HTTPException):
            # Re-read HA's step list and local journal instead of replaying a POST.
            if retry:
                raise OnboardingError("HA 初始化中断，请检查服务和状态文件后重试") from None
        except ValueError:
            raise OnboardingError("HA 初始化响应或状态文件格式错误") from None
