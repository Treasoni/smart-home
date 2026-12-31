"""Model endpoint conventions. Only recognized base paths are expanded."""
import json
import re
from urllib.parse import unquote, urlsplit

from . import fnos_sites as sites

_CHAT = "/chat/completions"
DEEPSEEK = "api.deepseek.com"
MODEL_ID = re.compile(r"[a-zA-Z0-9_.:/-]{1,80}")


class ModelListError(ValueError):
    """Local fixed messages only. Never display a provider response verbatim."""


def endpoint(value: str) -> str:
    # Resolve at use time as well as during validation. Existing configurations
    # keep their original address, credential binding and file-name consent.
    url = sites.public_url(value)
    parts = urlsplit(url)
    path = parts.path
    if any(part in {".", ".."} for part in unquote(path).split("/")):
        raise ValueError
    if path in {"", "/"}:
        stem = "" if parts.hostname == DEEPSEEK else "/v1"
        return sites.public_url(f"https://{parts.netloc}{stem}{_CHAT}")
    if path.removesuffix("/").endswith("/v1"):
        return sites.public_url(url.removesuffix("/") + _CHAT)
    return url


def models_url(value: str) -> str:
    chat = endpoint(value).removesuffix("/")
    if not urlsplit(chat).path.endswith(_CHAT):
        raise ModelListError("无法由此地址确定模型列表接口，请直接填写模型 ID。")
    return sites.public_url(chat.removesuffix(_CHAT) + "/models")


async def models(config: dict) -> list[str]:
    raw = await sites.fetch(models_url(config["url"]), token=config["key"], model_listing=True)
    try:
        data = json.loads(raw)["data"]
        if not isinstance(data, list):
            raise ValueError
    except (KeyError, ValueError, TypeError, RecursionError):
        raise ModelListError("服务已响应，模型列表格式不兼容。可直接填写模型 ID。") from None
    # Never return vendor metadata, links, invalid IDs or a reflected credential.
    ids = {row["id"] for row in data if isinstance(row, dict) and isinstance(row.get("id"), str)
           and MODEL_ID.fullmatch(row["id"]) and "://" not in row["id"]
           and config["key"].casefold() not in row["id"].casefold()}
    if not ids:
        raise ModelListError("未获取到可选模型，请检查账号权限或直接填写模型 ID。")
    return sorted(ids, key=lambda item: (item.casefold(), item))[:1000]


def diagnostic(error, *, listing: bool) -> str:
    """Surface the stage of failure without returning a host, key, URL or raw error."""
    if isinstance(error, ModelListError):
        return str(error)
    if isinstance(error, TimeoutError):
        return "读取模型列表超时，可直接填写模型 ID。" if listing else "模型响应超时，未自动重试。请稍后再试。"
    if isinstance(error, sites.VirtualHost):
        return "域名解析到了代理虚拟地址。请将模型域名加入真实 IP 解析名单，再重试。"
    if isinstance(error, sites.NonPublicHost):
        return "模型域名解析到非公网地址，已停止连接。请使用可信的公网 HTTPS 接口。"
    if not isinstance(error, sites.ModelTransportError):
        return "无法连接或服务拒绝请求，请检查网络和接口地址。"
    if error.status is None:
        return {
            "dns": "无法解析模型域名，请检查地址和部署机器的 DNS。",
            "tls": "无法验证模型服务的 HTTPS 证书，请核对域名、证书及部署机器的时间。",
            "connection": "无法连接模型服务，请检查部署机器的网络和代理设置。",
            "encoding": "服务已连接，但响应编码不兼容，请检查网关压缩设置。",
            "size": "服务已连接，但响应过大，请检查网关或模型输出设置。",
        }[error.kind]
    code = error.status
    if 300 <= code < 400:
        detail = "接口发生跳转，已停止请求。请直接填写最终 HTTPS 接口地址。"
    elif code == 404:
        detail = ("没有找到模型列表接口，可直接填写模型 ID。" if listing else
                  "未找到对话接口或模型。请核对实际请求地址，或获取模型列表重新选择。")
    elif code in (400, 422):
        detail = ("模型列表请求被拒绝，可直接填写模型 ID。" if listing else
                  "服务不接受当前模型或请求格式，请确认模型支持 Chat Completions。")
    else:
        detail = {
            401: "密钥认证失败，请检查服务商和 API 密钥。",
            402: "账号可用余额不足，请检查服务商的计费设置。",
            403: "访问被拒绝，请检查密钥权限、模型授权及 IP 白名单。",
            405: "接口不支持此请求方式，请核对实际请求地址。",
            429: "已达请求频率或配额上限，请检查额度并稍后重试。",
        }.get(code, "上游服务异常，请稍后再试。" if code >= 500 else "服务拒绝请求，请核对接口地址。")
    return f"已连接服务（HTTP {code}）。{detail}"
