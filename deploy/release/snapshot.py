"""Offline snapshots of stopped Compose services, using the cached API image."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile

ROOTS = {"room_data", "fnos_data", "fnos_tls", "setup", "certs", "lan"}


def _parts(name, roots):
    parts = name.split("/")
    if parts[0] not in roots or any(p in ("", ".", "..") or "\\" in p for p in parts):
        raise ValueError("备份中的文件路径无效")
    return parts


def _entries(path, name):
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        yield path, name, 0
        for child in sorted(path.iterdir()):
            yield from _entries(child, name + "/" + child.name)
    elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        yield path, name, info.st_size
    else:
        raise ValueError("备份目录内只允许普通文件和目录，不能包含链接或设备")


def _check_key(path, table, query, key):
    # The lock-aware read must see the same database as the running application.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            return
        record = db.execute(query).fetchone()
    if record is None:
        return
    # Only used in the API image, which already ships cryptography.
    from cryptography.fernet import Fernet, InvalidToken
    try:
        if key.stat().st_mode & 0o077:
            raise ValueError
        with key.open("rb") as f:
            Fernet(f.read(64)).decrypt(record[0])
    except (OSError, ValueError, TypeError, InvalidToken):
        raise ValueError(f"{key.name} 密钥缺失、权限过宽或与数据库不匹配") from None


def _probe(roots, required):
    missing = set(required)
    size = 0
    for key, root in roots.items():
        for _, name, length in _entries(root, key):
            _parts(name, roots)
            if length:
                missing.discard(name)
            size += length
    if missing:
        raise ValueError("缺少必需文件或内容为空：" + ", ".join(sorted(missing)))
    if "room_data/smart-home.sqlite3" in required:
        _check_key(roots["room_data"] / "smart-home.sqlite3", "ha_connection",
                   "SELECT encrypted_token FROM ha_connection WHERE encrypted_token IS NOT NULL",
                   roots["room_data"] / "smart-home.sqlite3.ha.key")
    if "fnos_data/fnos.sqlite3" in required and "setup/settings.key" in required:
        _check_key(roots["fnos_data"] / "fnos.sqlite3", "cinema_admin",
                   "SELECT preferences FROM cinema_admin WHERE id=1", roots["setup"] / "settings.key")
    return size


def _capture(roots, stream):
    with tarfile.open(fileobj=stream, mode="w|") as archive:
        for key, root in roots.items():
            for path, name, _ in _entries(root, key):
                _parts(name, roots)
                member = archive.gettarinfo(str(path), name)
                if member.isdir():
                    archive.addfile(member)
                elif member.isreg():
                    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src:
                        archive.addfile(member, src)
                else:
                    raise ValueError("备份期间文件类型发生变化")


def _metadata(path, member):
    os.chown(path, member.uid, member.gid, follow_symlinks=False)
    os.chmod(path, member.mode & 0o777)
    os.utime(path, (member.mtime, member.mtime), follow_symlinks=False)


def _restore(roots, stream):
    # Never extract archive-provided links, never replace any existing files.
    if any(any(root.iterdir()) for root in roots.values()):
        raise ValueError("只能恢复到全新空卷和空目录")
    dirs = {}
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            key, *tail = _parts(member.name, roots)
            path = roots[key].joinpath(*tail)
            if path in dirs or (tail and path.parent not in dirs):
                raise ValueError("备份目录重复或上级目录缺失")
            if member.isdir():
                if tail:
                    path.mkdir(mode=0o700)
                dirs[path] = member
            elif member.type == tarfile.REGTYPE and tail:
                with archive.extractfile(member) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                _metadata(path, member)
            else:
                raise ValueError("备份包含不支持的文件")
    if not all(root in dirs for root in roots.values()):
        raise ValueError("备份与目标卷不匹配")
    # Restrictive directories and their owners must be applied last.
    for path in reversed(dirs):
        _metadata(path, dirs[path])


def _worker(action, keys, required):
    os.umask(0o077)
    roots = {key: Path("/snapshot") / key for key in keys}
    if action == "probe":
        print(_probe(roots, required))
    elif action == "capture":
        _capture(roots, sys.stdout.buffer)
    elif action == "restore":
        _restore(roots, sys.stdin.buffer)
    else:
        raise ValueError("未知的备份操作")


def _run(image, locations, action, required=(), *, stdin=None, stdout=subprocess.PIPE):
    if not locations or not set(locations) <= ROOTS:
        raise ValueError("未知的备份目录")
    args = ["docker", "run", "--rm", "--pull=never", "--network=none", "--user=0:0",
            "--read-only", "--log-driver=none", "--security-opt=no-new-privileges", "--cap-drop=ALL",
            "--cap-add=DAC_OVERRIDE", "--entrypoint=python"]
    if not image or image.startswith("-"):
        raise ValueError("无效的 API 镜像")
    if action == "restore":
        args.extend(["-i", "--cap-add=CHOWN", "--cap-add=FOWNER"])
    mounted = set()
    for key, location in locations.items():
        if os.path.isabs(location):
            path = Path(location)
            if not path.is_dir() or path != path.resolve(strict=True) or path == Path("/"):
                raise ValueError("请使用独立的现有数据目录")
            source = str(path)
            if any(char in source for char in ',\r\n"'):
                raise ValueError("挂载目录包含不支持的字符")
            spec = f"type=bind,source={source},bind-recursive=disabled"
        else:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]+", location):
                raise ValueError("无效的 Docker 卷名")
            # Docker run would otherwise silently create an empty volume.
            subprocess.run(["docker", "volume", "inspect", location], stdout=subprocess.DEVNULL, check=True)
            source = location
            spec = f"type=volume,source={source},volume-nocopy"
        if source in mounted:
            raise ValueError("请为各项数据使用独立挂载")
        mounted.add(source)
        spec += f",target=/snapshot/{key}"
        args.extend(["--mount", spec if action == "restore" else spec + ",readonly"])
    # Use the image's interpreter and stream the archive across Docker stdio.
    # The container never sees a Docker socket or any host backup directory.
    args.extend([image, "-I", "-c", Path(__file__).read_text(encoding="utf-8"),
                 action, json.dumps(list(locations)), json.dumps(required)])
    result = subprocess.run(args, stdin=stdin, stdout=stdout)
    if result.returncode:
        raise ValueError(f"离线备份操作 {action} 失败，请检查上方错误")
    return result.stdout


def probe(image: str, sources: dict[str, str], required: list[str]) -> int:
    """Validate expected non-empty files and return total uncompressed file bytes."""
    return int(_run(image, sources, "probe", required))


def _header(stream):
    # First tar member stores the digest of all following bytes, including
    # metadata and tar padding. This detects corruption, not authenticity.
    stream.seek(1024)
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    member = tarfile.TarInfo("snapshot.sha256")
    member.size = 65
    return member.tobuf() + (digest.hexdigest().encode() + b"\n").ljust(512, b"\0")


def capture(image: str, sources: dict[str, str], archive: Path) -> None:
    """Publish a private, complete tar only after the container exits successfully."""
    if any(os.path.isabs(v) and archive.resolve().is_relative_to(Path(v).resolve())
           for v in sources.values()):
        raise ValueError("备份不能写入原数据目录")
    with tempfile.NamedTemporaryFile(dir=archive.parent) as tmp:
        tmp.seek(1024)
        _run(image, sources, "capture", stdout=tmp)
        if tmp.tell() <= 1024:
            raise ValueError("未收到备份数据")
        header = _header(tmp)
        tmp.seek(0)
        tmp.write(header)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, archive)


def restore(image: str, archive: Path, targets: dict[str, str]) -> None:
    """Restore to pre-created empty volumes/directories, retaining original data."""
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("请指定完整的备份文件")
    with os.fdopen(os.open(archive, os.O_RDONLY | os.O_NOFOLLOW), "rb", buffering=0) as src:
        if src.read(1024) != _header(src):
            raise ValueError("备份校验失败，未开始恢复")
        src.seek(1024)
        _run(image, targets, "restore", stdin=src)


if __name__ == "__main__":
    if sys.argv[0] != "-c":
        raise SystemExit("请通过 manage.py 管理备份。")
    try:
        _worker(sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3]))
    except (OSError, ValueError, sqlite3.Error, tarfile.TarError) as exc:
        raise SystemExit(f"备份或恢复失败：{exc}") from None
