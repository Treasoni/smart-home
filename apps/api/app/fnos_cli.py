"""A single, isolated fnOS CLI profile. Only the OAuth and Baidu read commands exist here."""
import asyncio
import base64
import ipaddress
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2

from . import fnos_live, providers
from .lan_authority import PRIVATE_IPV4

ROOT = Path("/dev/shm/fnos-cli" if os.getenv("FNOS_CONTROL_FD") else "/run/fnos-cli")
PROFILE = "wall"
PAGE = 80
_MAX = 512 * 1024


class CliError(Exception):
    """Never include command arguments, stderr, returned identifiers or secrets."""


class ConnectionIssue(CliError):
    """Only fixed, local messages may cross the administrator API."""


_PROTOCOL = "协议与端口不匹配。请核对飞牛桌面地址。若该端口提供 HTTP，请在可信局域网填写 http:// 加内网 IP 和端口。"
_CERTIFICATE = "影视墙无法验证飞牛的 HTTPS 证书。请使用证书匹配的地址，或在可信局域网填写飞牛的 HTTP 地址。"
_TIMEOUT = "影视墙连接飞牛超时。请检查部署机能否访问 NAS 和所填端口。"
_NETWORK = "影视墙无法连接到飞牛。请核对 NAS 地址、端口和部署机的网络。"
_DNS = "影视墙无法解析飞牛域名。请检查部署机的 DNS 或使用局域网地址。"
_RESPONSE = "该地址没有返回预期的飞牛授权响应。请填写飞牛系统的入口，检查端口和反向代理。"


def _diagnosis(message: bytes, fallback: str):
    # CLI diagnostics can contain private addresses or the entire server reply.
    text = message.lower()
    if b"certificate" in text or b"unknownissuer" in text:
        return _CERTIFICATE
    if any(x in text for x in (b"wrong_version_number", b"invalidcontenttype", b"wrong version number")):
        return _PROTOCOL
    if any(x in text for x in (b"dns error", b"lookup address", b"name or service not known",
                               b"nodename nor servname", b"failure in name resolution")):
        return _DNS
    if b"timeout" in text or b"timed out" in text:
        return _TIMEOUT
    if b"connection refused" in text or b"network is unreachable" in text:
        return _NETWORK
    if b"non-json response" in text or b"returned http 404" in text:
        return _RESPONSE
    if b"invalid_grant" in text or b"returned http 400" in text or b"returned http 401" in text:
        return "飞牛拒绝了本次授权请求。请重新获取一次性授权码，在原页面确认，勿重复使用旧码。"
    return fallback


async def preflight(target):
    """The CLI constructs its login URL offline. Check the container's route before asking for a code."""
    try:
        async with asyncio.timeout(6), httpx2.AsyncClient(trust_env=False, follow_redirects=False) as client:
            async with client.stream("GET", target + "/signin") as response:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location or response.url.join(location).copy_with(path="/", query=None, fragment=None) != httpx2.URL(target + "/"):
                        raise ConnectionIssue("该地址会跳转到其他入口。请核对飞牛桌面最终使用的协议、地址和端口。")
                elif response.status_code == 404 or response.status_code >= 500:
                    raise ConnectionIssue(_RESPONSE)
    except (TimeoutError, httpx2.TimeoutException):
        raise ConnectionIssue(_TIMEOUT) from None
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError) as exc:
        raise ConnectionIssue(_diagnosis(str(exc).encode("utf-8", "replace"), _NETWORK)) from None


def available():
    binary = os.getenv("FNOS_CLI_BIN", "")
    if not binary or not Path(binary).is_absolute() or not Path(binary).is_file() or not os.access(binary, os.X_OK):
        return False
    # File-backed CLI sessions may only exist in a private, memory-backed mount.
    try:
        info = ROOT.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return False
        with open("/proc/self/mountinfo") as mounts:
            mount = ROOT.parent if ROOT == Path("/dev/shm/fnos-cli") else ROOT
            return (ROOT.resolve(strict=True) == ROOT and ROOT.stat().st_dev == mount.stat().st_dev
                    and any(line.split()[4] == str(mount) and " - tmpfs " in line for line in mounts))
    except OSError:
        return False


def origin(value):
    raw = value.strip()
    address = providers._link(raw)
    if address and address.scheme == "http":
        # Plaintext is restricted to a literal home address, never a DNS name that could rebind.
        ip = ipaddress.IPv4Address(address.hostname)
        if (not any(ip in network for network in PRIVATE_IPV4)
                or address.path not in ("", "/", "/v", "/v/") or "?" in raw or "#" in raw
                or address.netloc != str(ip) + (f":{address.port}" if address.port else "")):
            raise ValueError
        return f"http://{ip}" + (f":{address.port}" if address.port not in (None, 80) else "")
    root = fnos_live._origin(raw)
    link = urlsplit(root)
    if link.hostname.rstrip(".") in ("localhost", "localhost.localdomain"):
        raise ValueError
    try:
        ip = ipaddress.ip_address(link.hostname)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", link.hostname):
            raise ValueError from None
    else:
        if ip.is_loopback or (getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback):
            raise ValueError
    return root


def authorization(reply, target):
    value = reply.get("authorization_url")
    if (reply.get("authorization_pending") is not True or not isinstance(value, str) or len(value) > 4096
            or not value.isascii() or re.search(r"[\x00-\x20\\#\x7f]", value)):
        raise CliError
    try:
        link = urlsplit(value)
        if origin(f"{link.scheme}://{link.netloc}") != target or link.path != "/signin":
            raise CliError
        params = parse_qs(link.query, strict_parsing=True, keep_blank_values=True)
        if (set(params) - {"client_id", "code_challenge", "code_challenge_method", "scope",
                           "device_name", "device_id", "device_model"}
                or any(len(values) != 1 for values in params.values())
                or not params["client_id"][0] or params["code_challenge_method"] != ["S256"]
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", params["code_challenge"][0])
                or "trim.baidu_netdisk.all" not in params["scope"][0].split()):
            raise CliError
    except (ValueError, KeyError):
        raise CliError from None
    return value


def _relative(name):
    # The archive comes from authenticated encrypted storage, never a client.
    if not re.fullmatch(r"(?:profiles/)?[A-Za-z0-9_.-]{1,180}", name) or name.split("/")[-1] in (".", ".."):
        raise CliError
    return name


def capture(directory, *, pending=True):
    """Treat the CLI's device ID and files as opaque. Do not parse access/refresh tokens."""
    files = {}
    size = 0
    for path in directory.rglob("*"):
        rel = _relative(path.relative_to(directory).as_posix())
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and rel == "profiles":
            continue
        size += info.st_size
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or len(files) >= 24 or size > _MAX):
            raise CliError
        if rel.endswith(".lock") or (not pending and rel.endswith(".oauth-pending.json")):
            continue
        files[rel] = base64.b64encode(path.read_bytes()).decode("ascii")
    if not files:
        raise CliError
    return files


def restore(directory, files):
    for name, encoded in files.items():
        path = directory / _relative(name)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as f:
            f.write(base64.b64decode(encoded, validate=True))


def folder_path(path):
    if path == "/":
        return path
    if (not path.startswith("/") or len(path) > 1024 or re.search(r"[\x00-\x1f\x7f\\\ud800-\udfff]", path)
            or any(part in ("", ".", "..") for part in path[1:].split("/"))):
        raise ValueError
    return path


def _args(target, action, *, code="", path="/", page=1):
    link = urlsplit(origin(target))
    plain = link.scheme == "http"
    args = [os.environ["FNOS_CLI_BIN"], "--profile", PROFILE, "--host", link.hostname,
            "--port", str(link.port or (80 if plain else 443)), "--scheme", link.scheme]
    if plain:
        args.append("--allow-insecure-http")
    if action == "start":
        return [*args, "login", "--authorize-only", "--device-name", "smart-home-cinema"]
    if action == "finish":
        if not re.fullmatch(r"[!-~]{1,2048}", code) or code.startswith("-") or "://" in code:
            raise CliError
        return [*args, "login", "--code", code]
    if action in ("status", "quota"):
        return [*args, "baidu-netdisk", action]
    if action == "folders" and type(page) is int and 1 <= page <= 10000:
        return [*args, "baidu-netdisk", "ls", folder_path(path), "--order", "name", "--ascending",
                "--page", str(page), "--limit", str(PAGE)]
    raise CliError


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CliError
    return obj


def _invalid_number(_):
    raise CliError


def payload(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number)
    if not isinstance(obj, dict):
        raise CliError
    data = obj.get("data", obj)
    for row in (obj, data):
        if (not isinstance(row, dict) or row.get("result", "succ") != "succ"
                or row.get("ok", True) is not True or row.get("success", True) is not True
                or row.get("error") or row.get("errmsg")):
            raise CliError
        for field in ("code", "errno"):
            if field in row and (type(row[field]) is not int or row[field] != 0):
                raise CliError
        if "status" in row and row["status"] not in (0, 200, "ok", "success"):
            raise CliError
    return data


async def _output(stream, limit):
    data = bytearray()
    while chunk := await stream.read(32768):
        if len(data) <= limit:
            data.extend(chunk[:limit + 1 - len(data)])
    return data


async def run(directory, origin, action, **kwargs):
    if not available():
        raise CliError
    # Never inherit the host's CLI profile, HTTP proxy, TLS overrides or secrets.
    env = {"HOME": str(directory), "FNOS_CLI_CONFIG_DIR": str(directory),
           "FNOS_CLI_SESSION_STORAGE": "file", "TRIM_CLI_DISTRIBUTION": "fnos"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *_args(origin, action, **kwargs), cwd=directory, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(18):
                limit = 2 * 1024 * 1024
                raw, diagnostic = await asyncio.gather(_output(proc.stdout, limit), _output(proc.stderr, 8192))
                if await proc.wait() != 0:
                    if action == "finish":
                        raise ConnectionIssue(_diagnosis(diagnostic, "飞牛未完成授权码兑换。请检查授权有效期和飞牛系统的授权服务，再重新连接。"))
                    raise CliError
                if len(raw) > limit:
                    raise CliError
                return payload(raw)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.communicate()
    except TimeoutError:
        raise ConnectionIssue(_TIMEOUT) from None
    except (OSError, ValueError, RecursionError):
        raise CliError from None
