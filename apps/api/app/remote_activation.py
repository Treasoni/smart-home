"""Durable enrollment after the local administrator opts in. No domain is requested during activation."""

import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

import httpx2

from .remote_config import ACCESS_LIMIT, HOSTNAME, SECRET, FrpConfig, RemoteConfig, read_json, replace_file


def endpoint():
    url = os.getenv("SMART_HOME_PROVISION_URL", "")
    parent = url.removeprefix("https://provision.")
    if (url == "https://provision." + parent and HOSTNAME.fullmatch(parent) and len(parent) <= 220
            and not parent.endswith((".local", ".localhost")) and not parent.split(".")[-1].isdigit()):
        return url
    return None


@contextmanager
def exclusive(directory: Path):
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / ".activation.lock").open("a") as handle:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def persist(path, value):
    replace_file(path, json.dumps(value) + "\n")
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def state(directory):
    if not endpoint():
        return "disabled"
    try:
        pending = read_json(directory / "activation.json")
    except FileNotFoundError:
        return "activation_required"
    return _status(pending)


def _status(pending):
    if pending.get("rejected"):
        return "factory_failed" if pending["factory"] else "activation_failed"
    factory = pending.get("factory")
    code = pending.get("code")
    if (pending.get("endpoint") != endpoint() or type(factory) is not bool or not isinstance(code, str)
            or not re.fullmatch(("F" if factory else "S") + "[A-Z2-7]{26}", code)):
        return "activation_config_error"
    # Old factory records (including retries) do not imply the owner's consent.
    # A self-install code is submitted by the authenticated local administrator.
    if factory and pending.get("consent") is not True:
        return "factory_ready"
    return "activation_waiting" if pending.get("attempt") else "activating"


def consent(directory: Path):
    with exclusive(directory):
        if ((directory / "access.json").exists() or (directory / "binding.json").exists()
                or state(directory) != "factory_ready"):
            raise FileExistsError
        path = directory / "activation.json"
        pending = read_json(path)
        persist(path, {**pending, "consent": True})


def stage(directory, raw, *, factory):
    code = raw.replace("-", "").replace(" ", "").strip()
    if not code.isascii() or not re.fullmatch(("F" if factory else "S") + "[A-Z2-7]{26}", code.upper()):
        raise ValueError("激活码格式不正确")
    with exclusive(directory):
        if ((directory / "access.json").exists() or (directory / "binding.json").exists()
                or state(directory) not in {"activation_required", "activation_failed"}):
            raise FileExistsError
        persist(directory / "activation.json", dict(code=code.upper(), factory=factory, endpoint=endpoint()))


def exchange(pending):
    proof = {key: pending[key] for key in ("control_token", "tunnel_token")}
    if not all(SECRET.fullmatch(value) for value in proof.values()):
        raise ValueError
    with httpx2.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
        with client.stream("POST", pending["endpoint"] + "/v1/devices/activate", json=proof,
                           headers={"Authorization": "Bearer " + pending["code"]}) as response:
            if response.status_code == 401:
                return None
            if response.status_code != 200:
                raise ValueError
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > ACCESS_LIMIT:
                    raise ValueError
    config = json.loads(body)
    if not isinstance(config, dict) or config.keys() & proof.keys():
        raise ValueError
    config.update(proof)
    cfg = RemoteConfig.validate(config)
    if (not isinstance(cfg, FrpConfig) or cfg.control_url != pending["endpoint"]
            or len(json.dumps(config)) + 1 > ACCESS_LIMIT):
        raise ValueError
    return config


def tick(directory: Path):
    """Return seconds until the next check. Only a definitive rejection consumes local pending state."""
    path = directory / "activation.json"
    access = directory / "access.json"
    if not endpoint() or not path.exists():
        return 30 if access.exists() or not endpoint() else 2
    try:
        with exclusive(directory):
            pending = read_json(path)
            if access.exists():
                saved = RemoteConfig.load(directory)
                if (isinstance(saved, FrpConfig) and saved.control_token == pending.get("control_token")
                        and saved.tunnel_token == pending.get("tunnel_token")):
                    path.unlink()
                return 30
            if _status(pending) not in {"activating", "activation_waiting"}:
                return 2
            if pending.get("next", 0) > time.time():
                return min(300, pending["next"] - time.time())
            # Generate on the box, before the first request. A retry reuses this exact pair.
            if "control_token" not in pending:
                pending.update(control_token=secrets.token_urlsafe(32), tunnel_token=secrets.token_urlsafe(32))
                persist(path, pending)
            try:
                config = exchange(pending)
            except (httpx2.HTTPError, ValueError, OSError):
                attempt = min(8, pending.get("attempt", 0) + 1)
                delay = min(300, 2 ** attempt + secrets.randbelow(1 + 2 ** (attempt - 1)))
                pending.update(attempt=attempt, next=time.time() + delay)
                persist(path, pending)
                return delay
            if config is None:
                persist(path, dict(rejected=True, factory=pending["factory"]))
                return 2
            persist(access, config)
            path.unlink()
            return 30
    except (OSError, ValueError, KeyError, TypeError):
        return 5
