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

from . import fnos_live

ROOT = Path("/dev/shm/fnos-cli" if os.getenv("FNOS_CONTROL_FD") else "/run/fnos-cli")
PROFILE = "wall"
PAGE = 80
_MAX = 512 * 1024


class CliError(Exception):
    """Never include command arguments, stderr, returned identifiers or secrets."""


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
    root = fnos_live._origin(value.strip())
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
    link = urlsplit(target)
    args = [os.environ["FNOS_CLI_BIN"], "--profile", PROFILE, "--host", link.hostname,
            "--port", str(link.port or 443), "--scheme", "https"]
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


async def run(directory, origin, action, **kwargs):
    if not available():
        raise CliError
    # Never inherit the host's CLI profile, HTTP proxy, TLS overrides or secrets.
    env = {"HOME": str(directory), "FNOS_CLI_CONFIG_DIR": str(directory),
           "FNOS_CLI_SESSION_STORAGE": "file", "TRIM_CLI_DISTRIBUTION": "fnos"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *_args(origin, action, **kwargs), cwd=directory, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(18):
                raw = bytearray()
                while chunk := await proc.stdout.read(32768):
                    raw.extend(chunk)
                    if len(raw) > 2 * 1024 * 1024:
                        raise CliError
                if await proc.wait() != 0:
                    raise CliError
                return payload(raw)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.communicate()
    except (OSError, ValueError, RecursionError):
        raise CliError from None
