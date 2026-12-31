"""Private installation credentials and the verified public address."""

import base64
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


PREFIX = re.compile(r"[a-z0-9][a-z0-9-]{1,30}[a-z0-9]")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOSTNAME = re.compile(rf"{LABEL}(?:\.{LABEL})+")
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
SSH_USER = re.compile(r"[a-z_][a-z0-9_-]{0,30}")
ACCESS_LIMIT = 4096


def read_json(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(ACCESS_LIMIT + 1)
    if len(raw) > ACCESS_LIMIT:
        raise ValueError("配置文件过大")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("配置文件必须为 JSON 对象")
    return value


def replace_file(path: Path, contents: str, mode: int = 0o600) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True, repr=False)
class RemoteConfig:
    control_url: str
    control_token: str
    gateway_token: str
    ssh_host: str
    ssh_port: int
    ssh_user: str
    ssh_host_public_key: str
    tunnel_port: int

    @property
    def domain(self) -> str:
        return self.control_url.removeprefix("https://connect.")

    @classmethod
    def validate(cls, source: dict):
        try:
            cfg = cls(**source)
            domain = cfg.domain
            url = urlsplit(cfg.control_url)
            if (cfg.control_url != f"https://connect.{domain}"
                    or url.netloc != f"connect.{domain}" or not HOSTNAME.fullmatch(domain)
                    or len(domain) > 220 or domain.endswith((".local", ".localhost"))):
                raise ValueError
            if (not SECRET.fullmatch(cfg.control_token) or not SECRET.fullmatch(cfg.gateway_token)
                    or not HOSTNAME.fullmatch(cfg.ssh_host) or len(cfg.ssh_host) > 253
                    or not SSH_USER.fullmatch(cfg.ssh_user)
                    or type(cfg.ssh_port) is not int or not 1 <= cfg.ssh_port <= 65535
                    or type(cfg.tunnel_port) is not int or not 1024 <= cfg.tunnel_port <= 65535):
                raise ValueError
            key_type, encoded = cfg.ssh_host_public_key.split(" ")
            key = base64.b64decode(encoded, validate=True)
            # OpenSSH public-key wire format for an Ed25519 host key.
            if key_type != "ssh-ed25519" or len(key) != 51 or not key.startswith(
                    b"\0\0\0\x0bssh-ed25519\0\0\0\x20"):
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise ValueError("公网访问配置无效") from None
        return cfg

    @classmethod
    def load(cls, directory: Path):
        return cls.validate(read_json(directory / "access.json"))

    def bound_prefix(self, directory: Path) -> str | None:
        try:
            record = read_json(directory / "binding.json")
        except FileNotFoundError:
            return None
        prefix = record.get("prefix")
        if (isinstance(prefix, str) and PREFIX.fullmatch(prefix)
                and record.get("host") == f"{prefix}.{self.domain}"):
            return prefix
        if record == {"prefix": None, "host": None}:
            return None
        raise ValueError("已保存的公网域名无效")

    def save_binding(self, directory: Path, prefix: str | None) -> None:
        try:
            if prefix == self.bound_prefix(directory):
                return
        except ValueError:
            # Replace damaged cached state only with a fresh control-plane result.
            pass
        host = f"{prefix}.{self.domain}" if prefix else None
        replace_file(directory / "binding.json", json.dumps({"prefix": prefix, "host": host}) + "\n")

    def ssh_command(self, directory: Path) -> list[str]:
        return [
            "/usr/bin/ssh", "-F", "/dev/null", "-N", "-T", "-n", "-p", str(self.ssh_port),
            "-i", str(directory / "id_ed25519"), "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "PreferredAuthentications=publickey", "-o", "ConnectionAttempts=1",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-o", "ExitOnForwardFailure=yes", "-o", "StrictHostKeyChecking=yes", "-o", "CheckHostIP=no",
            "-o", "UpdateHostKeys=no", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", f"UserKnownHostsFile={directory / 'known_hosts'}", "-o", "HostKeyAlgorithms=ssh-ed25519",
            "-R", f"127.0.0.1:{self.tunnel_port}:127.0.0.1:8081", "-l", self.ssh_user, self.ssh_host,
        ]
