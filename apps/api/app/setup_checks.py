"""Validate a single service draft without mutating the running configuration."""
import asyncio
import http.client
import ipaddress
import re
import socket
import ssl
from contextlib import contextmanager
from urllib.parse import urlsplit

from fastapi import HTTPException

from . import cinema, fnos_proxy, lan, providers, setup_jellyfin, transfers
from .media_types import Selection
from .settings import PRIVATE, SERVICES, using
from .webdav import PATHS, WebDAV


def tmdb_token(raw: str) -> str:
    """Normalize common copies of the two TMDB application credentials before saving."""
    value = raw.strip()
    if not value:
        raise HTTPException(422, "请填写 TMDB API Key 或 API Read Access Token，任选一个即可。")
    if re.match(r"(?i)^api_key\s*=", value):
        match = re.fullmatch(r"(?i)api_key[ \t]*=[ \t]*([0-9a-f]{32})", value)
        if not match:
            raise HTTPException(422, "请从 TMDB 的 API 设置页重新复制完整的 API Key。")
        return match[1]
    value = re.sub(r"(?i)^(?:authorization:[ \t]*)?bearer[ \t]+", "", value)
    if (value.lower() == "bearer" or len(value) > 4096
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value)):
        raise HTTPException(422, "TMDB 凭据格式不正确。请只复制 API Key 或读取令牌，避免复制整行网址或说明。")
    return value


def _tmdb_error(exc: Exception) -> str:
    # Use only exception classes and numeric status, never the upstream reason or URL.
    if isinstance(exc, cinema.TMDBStatus):
        if exc.status == 401:
            return "TMDB 未接受该凭据（401）。请确认已获 API 权限，重新复制完整的 API Key 或读取令牌。"
        if exc.status == 403:
            return "TMDB 拒绝访问（403）。请检查账号 API 权限及服务器网络是否受限。"
        if exc.status == 429:
            return "TMDB 请求过于频繁（429），请稍后重试，无需更换凭据。"
        if exc.status == 407:
            return "代理要求身份验证（407），请检查网络代理设置。"
        if 500 <= exc.status < 600:
            return f"TMDB 服务暂时不可用（{exc.status}），请稍后重试。"
        if 300 <= exc.status < 400:
            return "连接 TMDB 时遇到重定向，已停止请求。请检查服务器网络或代理。"
        return "TMDB 未能处理请求，请检查 API 权限和服务器网络。"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "TMDB 证书验证失败，请检查服务器日期、根证书和代理设置。"
    if isinstance(exc, ssl.SSLError):
        return "与 TMDB 建立安全连接失败，请检查服务器 TLS 和代理设置。"
    if isinstance(exc, socket.gaierror):
        return "服务器无法解析 api.themoviedb.org，请检查 NAS 或 Docker 的 DNS 设置。"
    if isinstance(exc, (OSError, http.client.HTTPException)):
        problem = "连接超时" if isinstance(exc, TimeoutError) else "连接失败"
        if fnos_proxy.proxy():
            return f"通过代理访问 TMDB 时{problem}。请检查代理地址、端口及是否允许 NAS 或 Docker 访问。"
        return f"服务器访问 api.themoviedb.org 时{problem}。请检查 NAS 或 Docker 网络，必要时配置网络代理。"
    return "TMDB 未返回可识别的周榜数据，请检查服务器网络或代理后重试。"


def draft(service: str, changes: dict[str, str], old: dict[str, str], disable: bool) -> dict[str, str]:
    fields = SERVICES.get(service)
    if not fields or changes.keys() - set(fields):
        raise HTTPException(422, "此服务不支持这些设置")
    if disable:
        values = dict.fromkeys(fields, "")
    else:
        values = {k: changes.get(k, old.get(k, "")) for k in fields}
        if service == "tmdb":
            values["TMDB_READ_TOKEN"] = tmdb_token(values["TMDB_READ_TOKEN"])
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
                token = tmdb_token(values["TMDB_READ_TOKEN"])
                if not await asyncio.to_thread(cinema._fetch, "movie", token):
                    return "已连接 TMDB，当前电影周榜没有可展示的影片"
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
    except Exception as exc:
        if service == "tmdb":
            raise HTTPException(504 if isinstance(exc, TimeoutError) else 422, _tmdb_error(exc)) from None
        if isinstance(exc, TimeoutError):
            raise HTTPException(504, "连接超时，请检查网络与服务地址后重试") from None
        # Only this local adapter deliberately emits end-user messages.
        if service in ("jellyfin", "builtin") and isinstance(exc, setup_jellyfin._Problem):
            raise HTTPException(422, str(exc)) from None
        message = {
            "webdav": "读取失败，请检查 WebDAV 账号、目录和读取权限",
            "tvbox": "无法读取片源，请检查是否为有效的苹果 CMS 接口",
            "pansou": "搜索测试失败，请核对 PanSou 地址和访问令牌",
        }.get(service, "检查失败，请核对服务地址和授权信息")
        raise HTTPException(422, message) from None
