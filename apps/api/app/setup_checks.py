"""Validate a single service draft without mutating the running configuration."""
import asyncio
import http.client
import re
import socket
import ssl

from fastapi import HTTPException

from . import cinema, fnos_proxy, lan
from .settings import using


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


async def verify(service: str, values: dict[str, str]) -> str:
    with using(values):
        if service == "lan":
            if not lan.enabled() or len(values["CINEMA_LAN_PASSWORD"]) > 128:
                raise HTTPException(422, "观影密码请使用 12 至 128 位可打印英文字符、数字或符号")
            return "格式正确，请在另一台设备打开影视墙验证"
        if service != "tmdb":
            raise HTTPException(422, "此服务不支持这些设置")
        token = tmdb_token(values["TMDB_READ_TOKEN"])
        try:
            async with asyncio.timeout(18):
                if not await asyncio.to_thread(cinema._fetch, "movie", token):
                    return "已连接 TMDB，当前电影周榜没有可展示的影片"
                return "已获取 TMDB 中文周榜"
        except Exception as exc:
            raise HTTPException(504 if isinstance(exc, TimeoutError) else 422, _tmdb_error(exc)) from None
