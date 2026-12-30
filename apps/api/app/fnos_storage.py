"""Scoped, blocking media storage. Keep one connection per worker, never per viewer URL.

All methods accept paths relative to the folder selected by the administrator.
Only copy(), write(), mkdir() and an explicit check(write=True) can write.
"""
import errno
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .transfer_types import name_key, root_names

BLOCK = 256 * 1024
MAX_ENTRIES = 50000
_LAN = tuple(ipaddress.ip_network(net) for net in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "fc00::/7"))


class StorageError(ValueError):
    """Safe to show to the administrator. Never include raw service errors or paths."""


class Missing(StorageError):
    pass


class Conflict(StorageError):
    pass


class Cancelled(StorageError):
    pass


def _active(cancelled):
    if cancelled and cancelled():
        raise Cancelled("整理已暂停，未发布未完成的文件。")


@dataclass(frozen=True)
class Entry:
    name: str
    is_dir: bool
    size: int
    mtime: float
    version: str


def version(*fields):
    return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode()).hexdigest()


def _part(name):
    # Check compatibility characters too, without renaming existing files on disk.
    normal = unicodedata.normalize("NFKC", name)
    return (root_names([normal]) and normal == normal.strip() and not normal.endswith(".")
            and not re.search(r'[:*?"<>|]|%[0-9a-f]{2}', normal, re.I)
            and len(name.encode("utf-8", "replace")) <= 255)


def parts(path: str) -> tuple[str, ...]:
    if path == "":
        return ()
    if not isinstance(path, str) or len(path) > 4096 or path.count("/") >= 64:
        raise StorageError("目录层级或路径长度超出限制。")
    result = tuple(path.split("/"))
    if not all(_part(n) for n in result):
        raise StorageError("请选择授权目录内的文件夹，路径中有不支持的字符。")
    return result


def _roots():
    mapping = {"library": os.getenv("FNOS_MEDIA_ROOT", "/media/library"),
               "downloads": os.getenv("FNOS_DOWNLOAD_ROOT", "/media/downloads")}
    try:
        extra = json.loads(os.getenv("FNOS_STORAGE_ROOTS") or "{}")
    except ValueError:
        extra = {}
    if isinstance(extra, dict):
        for key, value in extra.items():
            if _part(key) and key not in mapping:
                mapping[key] = value
    return {key: Path(value) for key, value in mapping.items()
            if isinstance(value, str) and value.startswith("/") and value.isprintable()
            and ".." not in Path(value).parts and Path(value).parent != Path(value)}


def local_roots() -> dict[str, str]:
    labels = {"library": "本机片库", "downloads": "本机下载"}
    return {key: labels.get(key, key) for key, directory in _roots().items()
            if directory.is_dir() and not directory.is_symlink()}


def _host_ip(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if not any(ip in net for net in _LAN):
        raise StorageError("请使用家庭局域网中的 NAS 地址。")
    return str(ip)


def _resolve(host):
    # Use only the address checked here for the lifetime of a connection.
    literal = _host_ip(host)
    if literal:
        return literal
    try:
        addresses = {_host_ip(row[4][0]) for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
        if addresses and None not in addresses:
            return min(addresses, key=lambda a: ipaddress.ip_address(a).version)
    except OSError:
        pass
    raise StorageError("找不到这台 NAS，请检查名称或改用局域网 IP。")


def validate(config: dict) -> dict:
    """Return only connection fields, not caller-supplied metadata or filesystem paths."""
    if not isinstance(config, dict):
        raise StorageError("请选择存储位置。")
    kind = config.get("kind")
    path = config.get("path", "")
    parts(path)
    if kind == "local":
        root = config.get("root", "library")
        if not isinstance(root, str) or root not in _roots():
            raise StorageError("本机目录未授权，请重新选择。")
        return dict(kind=kind, root=root, path=path)
    if kind not in ("smb", "webdav"):
        raise StorageError("请选择本机、SMB 或 WebDAV。")
    url, user, password = (config.get(k) for k in ("url", "user", "password"))
    if not all(isinstance(v, str) and 0 < len(v) <= 4096 and v.isprintable() for v in (url, user, password)):
        raise StorageError("请填写共享地址、账号和密码。")
    try:
        ref = urlsplit(url)
        host = ref.hostname
        if (not host or not user.strip() or ":" in user or url.strip() != url or ref.port == 0
                or "@" in ref.netloc or "%" in ref.netloc or re.search(r"[?#\\]|%(?:2f|5c|(?![0-9a-f]{2}))", url, re.I)
                or ref.scheme not in (("smb",) if kind == "smb" else ("http", "https"))):
            raise ValueError
        literal = _host_ip(host)
        if not literal:
            host = host.encode("idna").decode("ascii").lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]|[a-z0-9]", host) or ".." in host:
                raise ValueError
        base = parts(unquote(ref.path.removeprefix("/").removesuffix("/"), errors="strict"))
        if kind == "smb" and (not base or base[0].upper() in ("IPC$", "ADMIN$")):
            raise StorageError("请填写 SMB 共享名，例如 smb://192.168.1.10/影片。")
        authority = f"[{host}]" if ":" in host else host
        if ref.port:
            authority += f":{ref.port}"
        address = ref.scheme + "://" + authority + ("/" + quote("/".join(base)) if base else "")
        return dict(kind=kind, url=address, user=user, password=password, path=path)
    except StorageError:
        raise
    except (ValueError, UnicodeError):
        raise StorageError("请检查 NAS 地址、端口和共享名称，账号密码请分开填写。") from None


def _prefix(a, b):
    return a[:len(b)] == b or b[:len(a)] == a


def _local_path(config):
    return _roots()[config["root"]].joinpath(*parts(config["path"]))


def _mount_location(path):
    # Sibling bind mounts may expose an ancestor and a descendant under unrelated
    # container paths. Compare the backing filesystem and mount root on Linux.
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except (OSError, UnicodeError):
        return None
    matches = []
    for line in lines:
        fields = line.split()
        if len(fields) < 5:
            continue
        root, mount = (Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), f)) for f in fields[3:5])
        if path.is_relative_to(mount):
            matches.append((len(mount.parts), fields[2], (root / path.relative_to(mount)).parts))
    return max(matches) if matches else None


def overlap(config_a: dict, config_b: dict) -> bool:
    a, b = validate(config_a), validate(config_b)
    if (a["kind"] == "local") != (b["kind"] == "local"):
        return False
    if a["kind"] == "local":
        left, right = _local_path(a), _local_path(b)
        if _prefix(left.parts, right.parts):
            return True
        lmount, rmount = _mount_location(left), _mount_location(right)
        if lmount and rmount and lmount[1] == rmount[1] and _prefix(lmount[2], rmount[2]):
            return True
        try:
            return left.samefile(right)
        except OSError:
            return False
    x, y = urlsplit(a["url"]), urlsplit(b["url"])
    if x.hostname != y.hostname and _resolve(x.hostname) != _resolve(y.hostname):
        return False
    # A NAS can expose the same named share through SMB and WebDAV or different ports.
    def root(url, config):
        return tuple(map(name_key, parts(unquote(url.path[1:])) + parts(config["path"])))
    left, right = root(x, a), root(y, b)
    if a["kind"] != b["kind"] and not (left and right):
        return False
    return _prefix(left, right)


@contextmanager
def errors():
    try:
        yield
    except StorageError:
        raise
    except FileNotFoundError:
        raise Missing("文件或目录已不存在，请刷新。") from None
    except FileExistsError:
        raise Conflict("目标已存在，已保留原文件。") from None
    except PermissionError:
        raise StorageError("权限不足，请核对所选目录的访问权限。") from None
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise StorageError("目标目录可用空间不足，已停止整理。") from None
        raise StorageError("无法访问存储，请检查目录、连接和访问权限。") from None


class Reader(io.RawIOBase):
    """Adapt a bounded, random access reader to a seekable file object."""
    def __init__(self, entry, read_at, release):
        self.entry = entry
        self.size, self.read_at, self.release, self.pos = entry.size, read_at, release, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        if whence not in (0, 1, 2):
            raise ValueError("无效的读取范围。")
        pos = (0, self.pos, self.size)[whence] + offset
        if pos < 0:
            raise ValueError("无效的读取范围。")
        self.pos = pos
        return pos

    def tell(self):
        return self.pos

    def readinto(self, buffer):
        count = min(len(buffer), self.size - self.pos, BLOCK)
        if count <= 0:
            return 0
        with errors():
            chunk = self.read_at(self.pos, count)
        if not chunk or len(chunk) > count:
            raise StorageError("视频读取中断，请重新连接存储。")
        buffer[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)

    def close(self):
        if not self.closed:
            super().close()
            with errors():
                self.release()


class Storage:
    def __init__(self, config):
        self.base = parts(config["path"])

    def stat(self, path="") -> Entry:
        with errors():
            return self._stat(self.base + parts(path))

    def list(self, path="") -> list[Entry]:
        with errors():
            entries = []
            for count, entry in enumerate(self._list(self.base + parts(path)), 1):
                if _part(entry.name) and not entry.name.startswith("."):
                    entries.append(entry)
                if count > MAX_ENTRIES:
                    raise StorageError("单个目录文件过多，请选择较小的子目录。")
            return sorted(entries, key=lambda e: (not e.is_dir, name_key(e.name)))

    def open(self, path, expected: Entry | str | None = None):
        relative = parts(path)
        if not relative:
            raise Missing("请选择文件。")
        with errors():
            raw = self._reader(self.base + relative)
            required = expected.version if isinstance(expected, Entry) else expected
            if required is not None and raw.entry.version != required:
                raw.close()
                raise Conflict("文件已变化，请重新扫描片库。")
            return io.BufferedReader(raw, BLOCK)

    def mkdir(self, path):
        relative = parts(path)
        with errors():
            for index in range(1, len(relative) + 1):
                self._mkdir(self.base + relative[:index])

    def check(self, path="", write=False) -> int | None:
        folder = self.base + parts(path)
        with errors():
            if not self._stat(folder).is_dir:
                raise StorageError("请选择文件夹。")
            available = self._free(folder)
            if write:
                self._put(folder + (_temporary(),), [b"ok"], 2, probe=True)
            return available

    def _save(self, path, chunks, size, cancelled=None):
        relative = parts(path)
        if not relative:
            raise StorageError("缺少目标文件名。")
        self.mkdir("/".join(relative[:-1]))
        with errors():
            target = self.base + relative
            free = self._free(target[:-1])
            if free is not None and free < size:
                raise StorageError("目标目录可用空间不足，已停止整理。")
            try:
                self._stat(target)
            except (Missing, FileNotFoundError):
                pass
            else:
                raise Conflict("目标已存在，已保留原文件。")
            _active(cancelled)
            self._put(target, chunks, size, probe=False, cancelled=cancelled)
            saved = self._stat(target)
            if saved.is_dir or saved.size != size:
                raise StorageError("无法确认整理结果，请核对片库。")
            return saved

    def write(self, path, data: bytes) -> Entry:
        return self._save(path, [data], len(data))


def copy(src_fs: Storage, src_path: str, dst_fs: Storage, dst_path: str,
         expected: Entry | None = None, *, cancelled=None) -> Entry:
    _active(cancelled)
    before = src_fs.stat(src_path)
    if before.is_dir or (expected and expected.version != before.version):
        raise Conflict("源文件已变化，请重新扫描。")

    def stream():
        with src_fs.open(src_path, expected=before) as source:
            remaining = before.size
            while remaining:
                _active(cancelled)
                data = source.read(min(BLOCK, remaining))
                _active(cancelled)
                if not data:
                    raise StorageError("源文件读取中断。")
                remaining -= len(data)
                yield data
            if src_fs.stat(src_path).version != before.version:
                raise Conflict("复制期间源文件发生变化，已停止整理。")

    with closing(stream()) as chunks:
        return dst_fs._save(dst_path, chunks, before.size, cancelled)


def _temporary():
    return ".cinema-" + secrets.token_hex(16) + ".part"


class Local(Storage):
    def __init__(self, config):
        super().__init__(config)
        self.root = _roots()[config["root"]]

    @contextmanager
    def _directory(self, path):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            for name in path:
                nested = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = nested
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _entry(name, info):
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise StorageError("只接受普通文件和文件夹。")
        return Entry(name, directory, 0 if directory else info.st_size, info.st_mtime,
                     version(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))

    def _stat(self, path):
        with self._directory(path[:-1]) as fd:
            if path:
                return self._entry(path[-1], os.stat(path[-1], dir_fd=fd, follow_symlinks=False))
            return self._entry("", os.fstat(fd))

    def _list(self, path):
        with self._directory(path) as fd, os.scandir(fd) as listing:
            for item in listing:
                try:
                    yield self._entry(item.name, item.stat(follow_symlinks=False))
                except (FileNotFoundError, StorageError):
                    continue

    def _mkdir(self, path):
        with self._directory(path[:-1]) as fd:
            try:
                os.mkdir(path[-1], 0o755, dir_fd=fd)
            except FileExistsError:
                with self._directory(path):
                    pass

    def _free(self, path):
        with self._directory(path) as fd:
            info = os.fstatvfs(fd)
            return info.f_frsize * info.f_bavail

    def _reader(self, path):
        with self._directory(path[:-1]) as folder:
            fd = os.open(path[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        try:
            item = self._entry(path[-1], os.fstat(fd))
            if item.is_dir:
                raise Missing("请选择文件。")
            return Reader(item, lambda offset, size: os.pread(fd, size, offset), lambda: os.close(fd))
        except BaseException:
            os.close(fd)
            raise

    def _put(self, path, chunks, size, *, probe, cancelled=None):
        temporary = _temporary()
        with self._directory(path[:-1]) as fd:
            handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644, dir_fd=fd)
            identity = os.fstat(handle)
            linked = False
            try:
                with os.fdopen(handle, "wb") as output:
                    for chunk in chunks:
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                    if output.tell() != size:
                        raise StorageError("复制未完成，请检查目标空间。")
                with self._directory(path[:-1]) as current:
                    if not os.path.samestat(os.fstat(fd), os.fstat(current)):
                        raise Conflict("目标目录已变化，请重新扫描。")
                if not os.path.samestat(identity, os.stat(temporary, dir_fd=fd, follow_symlinks=False)):
                    raise Conflict("临时文件已变化，请重新扫描。")
                _active(cancelled)
                os.link(temporary, path[-1], src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                linked = True
            finally:
                for name in (temporary, path[-1]) if linked and probe else (temporary,):
                    try:
                        if os.path.samestat(identity, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                            os.unlink(name, dir_fd=fd)
                    except FileNotFoundError:
                        pass


@contextmanager
def connect(config: dict):
    settings = validate(config)
    if settings["kind"] == "local":
        yield Local(settings)
        return
    address = _resolve(urlsplit(settings["url"]).hostname)
    if settings["kind"] == "webdav":
        from .fnos_storage_dav import WebDAV
        backend = WebDAV
    else:
        from .fnos_storage_smb import SMB
        backend = SMB
    with backend(settings, address) as fs:
        yield fs
