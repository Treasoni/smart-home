"""Provision the bundled Jellyfin, or check an existing library without modifying it."""
import asyncio
import json
import re
from contextlib import asynccontextmanager, suppress

import httpx2

from .jellyfin import GUID

_BUNDLED = "http://jellyfin:8096"
_ADMIN = "cinema-admin"
_APP = "Smart Home Cinema"
_FOLDER = "本地电影"
_PATH = "/media/local"
_TOKEN = re.compile(r"[a-zA-Z0-9._~-]{1,512}")
_SETUP = asyncio.Lock()
_INVALID = "Jellyfin 返回的数据不完整，请检查服务地址和版本。"
_NETWORK = "无法连接 Jellyfin，请检查服务是否启动、地址和网络设置。"
_PASSWORD = "无法登录内置片库，请使用首次设置的 Jellyfin 管理员密码。"


class _Problem(ValueError):
    """Only fixed messages created here can reach the setup screen."""


def _authorization(token: str = "") -> str:
    client = 'MediaBrowser Client="Smart Home", Device="Server", DeviceId="smart-home-setup", Version="1.0"'
    if not token:
        return client
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise _Problem("Jellyfin 密钥格式错误，请检查后重试。")
    return f'{client}, Token="{token}"'


@asynccontextmanager
async def _server(base: str, key: str = ""):
    try:
        async with asyncio.timeout(12 if key else 30), httpx2.AsyncClient(
            base_url=base, timeout=5, trust_env=False, follow_redirects=False,
            headers={"Accept-Encoding": "identity", "Authorization": _authorization(key)},
        ) as client:
            yield client
    except _Problem:
        raise
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError):
        raise _Problem(_NETWORK) from None
    except (ValueError, RecursionError, OverflowError):
        raise _Problem(_INVALID) from None


async def _request(client: httpx2.AsyncClient, path: str, *, method: str = "GET", status: int = 200,
                   failure: str = _INVALID, **kwargs):
    async with client.stream(method, path, **kwargs) as response:
        if response.status_code in (401, 403):
            if path == "Users/AuthenticateByName":
                raise _Problem(_PASSWORD)
            raise _Problem("Jellyfin 拒绝访问，请核对密钥和账号权限。")
        if response.status_code != status:
            raise _Problem(failure)
        if status == 204:
            return
        if response.headers.get("Content-Encoding", "identity") != "identity":
            raise _Problem(_INVALID)
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > 2 * 1024 * 1024:
                raise _Problem(_INVALID)
            body.extend(chunk)
    data = json.loads(body)
    if not isinstance(data, list if path == "Library/VirtualFolders" else dict):
        raise _Problem(_INVALID)
    return data


async def _write(client: httpx2.AsyncClient, path: str, **kwargs):
    await _request(client, path, method="POST", status=204, **kwargs)


async def _initialize(client: httpx2.AsyncClient, password: str) -> bool:
    info = await _request(client, "System/Info/Public", failure=_NETWORK)
    if info.get("ProductName") != "Jellyfin Server" or type(info.get("StartupWizardCompleted")) is not bool:
        raise _Problem(_INVALID)
    if info["StartupWizardCompleted"]:
        return False

    user = await _request(client, "Startup/User")
    # A previous setup may have stopped after the password was set. Never reset it on retry.
    if user.get("Name") == _ADMIN:
        return True
    if user.get("Name") not in ("root", "jellyfin"):
        raise _Problem("内置片库已有其他管理员，请先完成原有设置，再连接已有片库。")
    await _write(client, "Startup/Configuration", json={
        "UICulture": "zh-CN", "MetadataCountryCode": "CN", "PreferredMetadataLanguage": "zh",
    })
    await _write(client, "Startup/RemoteAccess", json={
        "EnableRemoteAccess": False, "EnableAutomaticPortMapping": False,
    })
    await _write(client, "Startup/User", json={"Name": _ADMIN, "Password": password})
    return True


async def _key(client: httpx2.AsyncClient) -> str:
    # Read before creating, including when a previous POST succeeded but its response was lost.
    for attempt in range(2):
        result = await _request(client, "Auth/Keys")
        rows = result.get("Items")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise _Problem(_INVALID)
        matching = [row.get("AccessToken") for row in rows if row.get("AppName") == _APP]
        if len(matching) == 1 and isinstance(matching[0], str) and _TOKEN.fullmatch(matching[0]):
            return matching[0]
        if matching or attempt:
            break
        await _write(client, "Auth/Keys", params={"app": _APP})
    raise _Problem("无法确认内置片库的专用密钥，请检查 Jellyfin 的密钥设置。")


async def _library(client: httpx2.AsyncClient):
    folders = await _request(client, "Library/VirtualFolders")
    found = False
    for folder in folders:
        if (not isinstance(folder, dict) or not isinstance(folder.get("Locations"), list)
                or not all(isinstance(path, str) for path in folder["Locations"])):
            raise _Problem(_INVALID)
        if any(path.rstrip("/") == _PATH for path in folder["Locations"]):
            if folder.get("CollectionType") != "movies":
                raise _Problem("本地影片目录已用于其他类型的片库，请检查 Jellyfin 设置。")
            found = True
        elif folder.get("Name") == _FOLDER:
            raise _Problem("已有同名片库使用其他目录，请检查 Jellyfin 设置。")
    if not found:
        await _write(client, "Library/VirtualFolders", params={
            "name": _FOLDER, "collectionType": "movies", "paths": _PATH, "refreshLibrary": False,
        }, json={"LibraryOptions": {"EnableInternetProviders": False, "EnableRealtimeMonitor": True}},
            failure="无法创建本地电影库，请确认 Jellyfin 能读取安装时选择的影片目录。")
    await _write(client, "Library/Refresh", failure="无法启动片库扫描，请稍后再试。")


async def setup_bundled(password: str) -> dict[str, str]:
    """Only the bundled service may receive setup writes, even when an external URL is configured."""
    if not isinstance(password, str) or not 10 <= len(password) <= 128 or not password.strip():
        raise _Problem("请为内置片库设置 10 至 128 位专用密码。")
    async with _SETUP, _server(_BUNDLED) as client:
        unfinished = await _initialize(client, password)
        session = await _request(client, "Users/AuthenticateByName", method="POST",
                                 json={"Username": _ADMIN, "Pw": password}, failure=_PASSWORD)
        token = session.get("AccessToken")
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise _Problem(_PASSWORD)
        client.headers["Authorization"] = _authorization(token)
        try:
            user = session.get("User")
            if (not isinstance(user, dict) or user.get("Name") != _ADMIN or not isinstance(user.get("Policy"), dict)
                    or user["Policy"].get("IsAdministrator") is not True):
                raise _Problem(_PASSWORD)
            if unfinished:
                await _write(client, "Startup/Complete", json={})
            key = await _key(client)
        finally:
            with suppress(httpx2.HTTPError, OSError, _Problem):
                await _write(client, "Sessions/Logout")
        client.headers["Authorization"] = _authorization(key)
        await _library(client)
        return {"JELLYFIN_URL": _BUNDLED, "JELLYFIN_API_KEY": key, "JELLYFIN_CREATE_LIBRARIES": "true"}


async def check_jellyfin(values: dict[str, str]) -> str:
    """Validate a key and the selected user's view. No setup, scan or playback requests."""
    if not isinstance(values, dict) or not all(isinstance(values.get(field, ""), str) for field in (
            "JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_USER_ID")):
        raise _Problem("请检查 Jellyfin 地址、密钥和用户 ID。")
    base = values.get("JELLYFIN_URL", "").strip()
    key = values.get("JELLYFIN_API_KEY", "").strip()
    user = values.get("JELLYFIN_USER_ID", "").strip()
    if not base or not key:
        raise _Problem("请输入 Jellyfin 服务地址和专用密钥。")
    if user and not GUID.fullmatch(user):
        raise _Problem("请填写有效的 Jellyfin 用户 ID。")
    try:
        url = httpx2.URL(base)
        if (url.scheme not in ("http", "https") or not url.host or url.userinfo
                or any(c in base for c in ("?", "#", "\\")) or not base.isprintable()):
            raise ValueError
    except (httpx2.InvalidURL, ValueError):
        raise _Problem("请输入有效的 Jellyfin 地址，不要包含登录信息、参数或片段。") from None

    params = {"limit": 1, "recursive": True, "includeItemTypes": "Movie,Series",
              "enableImages": False, "enableUserData": False, "collapseBoxSetItems": False}
    async with _server(base, key) as client:
        if user:
            account = await _request(client, f"Users/{user}", failure="找不到该 Jellyfin 用户，请核对用户 ID。")
            policy = account.get("Policy")
            identity = account.get("Id")
            if (not isinstance(identity, str) or not GUID.fullmatch(identity)
                    or identity.replace("-", "").lower() != user.replace("-", "").lower()
                    or not isinstance(policy, dict) or policy.get("IsDisabled") is not False
                    or policy.get("EnableMediaPlayback") is not True):
                raise _Problem("请确认 Jellyfin 用户 ID 正确、账号已启用且拥有播放权限。")
            params.update(userId=user, fields="PlayAccess")
        page = await _request(client, "Items", params=params)
        items, total = page.get("Items"), page.get("TotalRecordCount")
        if (type(total) is not int or total < 0 or not isinstance(items, list)
                or len(items) != min(total, 1) or (items and not isinstance(items[0], dict))):
            raise _Problem(_INVALID)
        if not items:
            return "已连接 Jellyfin，暂未找到电影或剧集。请确认目录权限或等待片库扫描完成。"
        if user and items[0].get("PlayAccess") != "Full":
            raise _Problem("当前家庭用户没有播放权限，请检查 Jellyfin 用户设置。")
        return f"已连接 Jellyfin，当前可见 {total} 部电影和剧集。"
