"""Validate a single service draft without mutating the running configuration."""
import asyncio
import ipaddress
import re
from contextlib import contextmanager
from urllib.parse import urlsplit

from fastapi import HTTPException

from . import cinema, lan, providers, setup_jellyfin, transfers
from .media_types import Selection
from .settings import PRIVATE, SERVICES, using
from .webdav import PATHS, WebDAV


def draft(service: str, changes: dict[str, str], old: dict[str, str], disable: bool) -> dict[str, str]:
    fields = SERVICES.get(service)
    if not fields or changes.keys() - set(fields):
        raise HTTPException(422, "此服务不支持这些设置")
    if disable:
        values = dict.fromkeys(fields, "")
    else:
        values = {k: changes.get(k, old.get(k, "")) for k in fields}
        for key in set(fields) - PRIVATE:
            values[key] = values[key].strip()
        for key, value in values.items():
            if len(value) > 16384 or (not value.isprintable() and key != "TVBOX_API_URL"):
                raise HTTPException(422, "设置内容过长或含有无效字符")
        # Never reuse a stored credential when changing its destination.
        endpoints = {"jellyfin": "JELLYFIN_URL", "webdav": "CINEMA_DAV_URL", "pansou": "PANSOU_URL"}
        url = endpoints.get(service)
        if url:
            if values[url] != old.get(url) or (
                service == "webdav" and values["CINEMA_DAV_USER"] != old.get("CINEMA_DAV_USER")
            ):
                for key in PRIVATE.intersection(fields):
                    if old.get(key) and key not in changes:
                        raise HTTPException(422, "地址或账号已改变，请重新填写凭据")
            _address(values[url])
        if service in ("pan115", "quark", "baidu"):
            cookie, _, profile = fields
            if values[profile] != old.get(profile) and old.get(cookie) and not changes.get(cookie):
                raise HTTPException(422, "切换网盘账号时，请重新填写授权信息")
    if service == "jellyfin":
        # An external server is always read-only for library creation.
        values["JELLYFIN_CREATE_LIBRARIES"] = "false"
    return values


def _address(value: str, *, query=False):
    try:
        address = urlsplit(value)
        if (not address.hostname or address.scheme not in ("https", "http") or address.port == 0
                or "@" in address.netloc or address.fragment or (not query and address.query)
                or "\\" in value or "%" in address.netloc or any(c.isspace() for c in value)):
            raise ValueError()
        try:
            host = ipaddress.ip_address(address.hostname)
        except ValueError:
            return
        if host.is_link_local or host.is_unspecified or host.is_multicast:
            raise ValueError()
    except ValueError:
        raise HTTPException(422, "请填写服务的完整 HTTP 或 HTTPS 地址，不要在地址中填写账号或密码") from None


async def _webdav(values: dict[str, str]) -> str:
    dav = WebDAV()
    try:
        if not dav.paths or any(values[name] and drive not in dav.paths for drive, name in PATHS.items()):
            raise HTTPException(422, "请检查 WebDAV 地址、账号和密码，并填写至少一个以 / 开头的网盘目录")
        if len(set(dav.paths.values())) != len(dav.paths):
            raise HTTPException(422, "不同网盘需要选择不同的读取目录")
        for drive in dav.paths:
            await dav.top_names(drive)
        return f"可读取 {len(dav.paths)} 个网盘目录，未写入文件"
    finally:
        await dav.close()


async def verify(service: str, values: dict[str, str]) -> str:
    with using(values), _errors(service):
        async with asyncio.timeout(18):
            if service == "jellyfin":
                return await setup_jellyfin.check_jellyfin(values)
            if service == "tmdb":
                if not values["TMDB_READ_TOKEN"].strip():
                    raise HTTPException(422, "请填写 TMDB 的 API Read Access Token")
                if not await asyncio.to_thread(cinema._fetch, "movie", values["TMDB_READ_TOKEN"].strip()):
                    raise ValueError()
                return "已获取 TMDB 中文周榜"
            if service == "tvbox":
                urls = [u.strip() for u in re.split(r"[,\n]", values["TVBOX_API_URL"]) if u.strip()]
                if not 1 <= len(urls) <= providers.MAX_CMS:
                    raise HTTPException(422, "请提供 1 至 4 个在线片源")
                async with providers._client() as client:
                    for url in urls:
                        _address(url, query=True)
                        await providers._cms_rows(client, providers._endpoint(url), ac="list", pg=1)
                return f"已连接 {len(urls)} 个在线片源"
            if service == "pansou":
                test = Selection(kind="movie", tmdb_id=1, title="连接测试")
                if (await providers.search_drives(test)).status not in {"empty", "found"}:
                    raise ValueError()
                return "已连接 PanSou 搜索服务"
            if service == "webdav":
                return await _webdav(values)
            if service == "lan":
                if not lan.enabled() or len(values["CINEMA_LAN_PASSWORD"]) > 128:
                    raise HTTPException(422, "观影密码请使用 12 至 128 位可打印英文字符、数字或符号")
                if values["CINEMA_LAN_IP"]:
                    try:
                        ip = ipaddress.IPv4Address(values["CINEMA_LAN_IP"])
                        if not ip.is_private or ip.is_loopback or ip.is_unspecified or ip.is_link_local:
                            raise ValueError()
                    except ValueError:
                        raise HTTPException(422, "请填写家庭影院所在设备的局域网 IPv4 地址") from None
                return "格式正确，请在另一台设备打开家庭影院验证"
            drive = "115" if service == "pan115" else service
            if drive not in transfers._accounts():
                raise HTTPException(422, "请核对账号授权信息和接收文件夹")
            if service == "baidu" and not re.search(r"(?:^|;\s*)BDUSS=[^; ]+", values["BAIDU_COOKIE"]):
                raise HTTPException(422, "百度网盘授权信息不完整")
            return "格式正确，未验证账号或发起转存"


@contextmanager
def _errors(service: str):
    try:
        yield
    except HTTPException:
        raise
    except TimeoutError:
        raise HTTPException(504, "连接超时，请检查网络与服务地址后重试") from None
    except Exception as exc:
        # Only this local adapter deliberately emits end-user messages.
        if service in ("jellyfin", "builtin") and isinstance(exc, setup_jellyfin._Problem):
            raise HTTPException(422, str(exc)) from None
        message = {
            "tmdb": "无法获取周榜，请核对 TMDB 令牌及服务器网络",
            "webdav": "读取失败，请检查 WebDAV 账号、目录和读取权限",
            "tvbox": "无法读取片源，请检查是否为有效的苹果 CMS 接口",
            "pansou": "搜索测试失败，请核对 PanSou 地址和访问令牌",
        }.get(service, "检查失败，请核对服务地址和授权信息")
        raise HTTPException(422, message) from None
