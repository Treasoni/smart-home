"""Validate and back up one existing combined installation before the GUI upgrades it.

The host needs only Docker and the Python standard library. Database checks run
inside the local cinema image using read-only volumes, with no host paths or network.
"""
from contextlib import closing, contextmanager, nullcontext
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
import time

_MOUNTS = {
    "hub": {"/data": ("hub_data", True), "/tls": ("hub_tls", True), "/run/bridge": ("hub_bridge", True)},
    "cinema": {"/data": ("cinema_data", True), "/setup-data": ("cinema_setup", True),
               "/certs": ("hub_tls", False), "/run/bridge": ("hub_bridge", False)},
}
_DATA = ("hub_data", "hub_tls", "cinema_data", "cinema_setup")
_LIBRETV_AUTH = "libretv_auth"
_LIBRETV_OWNER = (10001, 10001)
_LIBRETV_PASSWORD = "password.json"
_LIBRETV_MAX_BYTES = 4096
_REQUIRED = {"hub_data/smart-home.sqlite3", "hub_tls/server.crt", "hub_tls/server.key",
             "cinema_data/fnos.sqlite3", "cinema_setup/settings.key"}
_COMPOSE = "com.docker.compose."


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _docker(*args, output=None, timeout=30, source=None):
    try:
        result = subprocess.run(["docker", *args], stdin=source or subprocess.DEVNULL, timeout=timeout,
                                stdout=output or subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("无法确认本机 Docker 操作结果，请检查服务状态和可用空间。") from None
    if args[0] == "run" and result.returncode == 42:
        raise RuntimeError("原管理员、数据库、密钥或证书校验失败，请核对原安装和备份。")
    _require(not result.returncode, "Docker 检查或备份未完成，请核对原项目、镜像和可用空间。")
    return result.stdout


def _identify(project):
    ids = _docker("ps", "--all", "--no-trunc", "--filter", "label=" + _COMPOSE + "project=" + project,
                  "--format", "{{.ID}}").decode().split()
    _require(len(ids) in (2, 3) and all(re.fullmatch("[0-9a-f]{64}", x) for x in ids),
             "请确认选择的是原来的中枢与影视墙合装项目。")
    records = json.loads(_docker("container", "inspect", *ids))
    containers, volumes = {}, {}
    for row in records:
        labels = row["Config"]["Labels"]
        name = labels[_COMPOSE + "service"]
        _require(labels.get(_COMPOSE + "project") == project and row["Id"] in ids and name not in containers
                 and str(labels.get(_COMPOSE + "oneoff", "False")).lower() == "false",
                 "项目中的服务标识不唯一或不匹配。")
        if name == "pansou":
            continue  # Optional stateless controller. Never include it in stop/start.
        _require(name in _MOUNTS and row["State"]["Status"] == "running"
                 and row["State"].get("Health", {}).get("Status") == "healthy",
                 "中枢或影视墙没有正常运行，请先恢复原服务。")
        env = dict(v.split("=", 1) for v in row["Config"]["Env"] if "=" in v)
        required = dict(SMART_HOME_BOX="1", SMART_HOME_COMBINED="1", SMART_HOME_AUTO_LAN="1")
        if name == "hub":
            required.update(EXPECTED_PRODUCT="home", SMART_HOME_DB="/data/smart-home.sqlite3")
        else:
            required.update(EXPECTED_PRODUCT="wall", SMART_HOME_DB="/data/fnos.sqlite3",
                            CINEMA_SETUP="1", CINEMA_SETUP_DIR="/setup-data")
        _require(all(env.get(k) == v for k, v in required.items()), "当前安装与首页合装配置不匹配。")
        mounts = {m["Destination"]: m for m in row["Mounts"]}
        other = set(mounts) - _MOUNTS[name].keys()
        _require(len(mounts) == len(row["Mounts"]) and all(
            name == "cinema" and (
                path in {"/media/library", "/media/downloads"} and mounts[path]["Type"] == "bind"
                or path == "/run/fnos-cli" and mounts[path]["Type"] == "tmpfs")
            for path in other), "原项目包含无法自动接管的挂载。")
        for target, (key, writable) in _MOUNTS[name].items():
            mount = mounts.get(target, {})
            _require(mount.get("Type") == "volume" and mount.get("Name") == project + "_" + key
                     and mount.get("RW") is writable, "原数据卷或通信卷的位置、名称或读写权限不匹配。")
            volumes[key] = mount["Name"]
        containers[name] = row["Id"]
    _require(containers.keys() == _MOUNTS.keys(), "未找到完整的中枢与影视墙服务。")
    return {"containers": containers, "volumes": volumes}


def _check_volumes(project, volumes):
    records = json.loads(_docker("volume", "inspect", *volumes.values()))
    actual = {item["Name"]: item for item in records}
    _require(set(actual) == set(volumes.values()), "原卷缺失，已停止升级。")
    for key, name in volumes.items():
        row = actual[name]
        labels = row.get("Labels") or {}
        _require(row["Driver"] == "local" and not row.get("Options")
                 and labels.get(_COMPOSE + "project") == project and labels.get(_COMPOSE + "volume") == key,
                 "原卷不属于所选合装项目，已停止升级。")


def _check_alias(key, path, target):
    _require(key in {"hub_tls", "cinema_setup"} and (
        path == ".active" and target in {".cert-a", ".cert-b"} or
        path in {"server.crt", "server.key", "source", "tls.sha256"} and target == ".active/" + path
    ), "卷内包含意外链接。")


def _entries(root, key):
    """Only the managed certificate aliases can be symlinks. Never follow other links."""
    folders = [root]
    while folders:
        for file in folders.pop().iterdir():
            info = file.lstat()
            if stat.S_ISLNK(info.st_mode):
                _check_alias(key, file.relative_to(root).as_posix(), os.readlink(file))
            elif stat.S_ISDIR(info.st_mode):
                folders.append(file)
            else:
                _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "卷内包含意外文件。")
            yield file


def _libretv_permissions(uid, gid, mode, expected):
    _require((uid, gid) == _LIBRETV_OWNER and mode == expected, "LibreTV 密码卷权限异常。")


def _libretv_contents(stream):
    content = stream.read(_LIBRETV_MAX_BYTES + 1)
    _require(0 < len(content) <= _LIBRETV_MAX_BYTES, "LibreTV 密码文件无效。")
    try:
        data = json.loads(content.decode("utf-8"))
    except (ValueError, RecursionError):
        raise RuntimeError("LibreTV 密码文件无效。") from None
    password = data.get("password") if isinstance(data, dict) and set(data) == {"password"} else None
    _require(isinstance(password, str) and 12 <= len(password) <= 128
             and password.isprintable() and bool(password.strip()), "LibreTV 密码文件无效。")
    return content


def _libretv_password(root, *, empty=False):
    info = root.lstat()
    _require(stat.S_ISDIR(info.st_mode), "LibreTV 密码卷路径无效。")
    _libretv_permissions(info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), 0o750)
    files = {path.name for path in root.iterdir()}
    _require(not files if empty else files <= {_LIBRETV_PASSWORD}, "LibreTV 密码卷包含意外文件。")
    if not files:
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(root / _LIBRETV_PASSWORD, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "LibreTV 密码文件无效。")
        _libretv_permissions(info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), 0o640)
        return _libretv_contents(stream)


@contextmanager
def _database(file):
    # A clean, checkpointed WAL database without sidecars needs immutable mode
    # on a read-only mount. Never use it if it could hide committed WAL rows.
    wal = file.with_name(file.name + "-wal")
    journal = file.with_name(file.name + "-journal")
    immutable = not wal.exists() and not journal.exists()
    scratch_needed = wal.exists() and not file.with_name(file.name + "-shm").exists()
    with (tempfile.TemporaryDirectory() if scratch_needed else nullcontext()) as scratch:
        if scratch:
            # SQLite must reconstruct a missing WAL index in private tmpfs.
            shutil.copyfile(wal, Path(scratch) / wal.name)
            file = Path(shutil.copyfile(file, Path(scratch) / file.name))
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro" + ("&immutable=1" if immutable else ""),
                                     uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("BEGIN")
            _require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)] and
                     db.execute("PRAGMA foreign_key_check").fetchone() is None, "数据库校验未通过。")
            yield db


def _hash_rows(digest, db, queries):
    """Only stable fields, in stable order. Ignore session expiry and sync timestamps."""
    for query in queries:
        digest.update(query.encode())
        for row in db.execute("SELECT " + query):
            digest.update(b"\x00")
            for value in row:
                binary = isinstance(value, bytes)
                data = value if binary else json.dumps(value, ensure_ascii=False).encode()
                digest.update(b"b" if binary else b"j")
                digest.update(len(data).to_bytes(8, "big"))
                digest.update(data)


def _validate(roots, *, claimed=True, inventory=False, empty_libretv=False):
    # These imports run only inside the pinned application image.
    from cryptography import x509
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes, serialization

    digest = hashlib.sha256()

    def cipher(key):
        _require(not key.stat().st_mode & 0o077 and key.stat().st_size == 44, "密钥权限或内容异常。")
        material = key.read_bytes()
        digest.update(material)
        return Fernet(material)

    hub, tls, wall, setup = (roots[k] for k in _DATA)
    with _database(hub / "smart-home.sqlite3") as db:
        _require(db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1 AND length(password_hash)>0")
                 .fetchone(), "未找到中枢管理员。")
        url, token = db.execute("SELECT url, encrypted_token FROM ha_connection WHERE id=1").fetchone()
        ha_key = hub / "smart-home.sqlite3.ha.key"
        if url is not None or token is not None:
            source, _, secret = cipher(ha_key).decrypt(token).decode().partition("\n")
            _require(source == url and secret, "中枢密钥与连接不匹配。")
        elif inventory and ha_key.exists():
            cipher(ha_key)
        if inventory:
            _hash_rows(digest, db, (
                "id,username,username_key,password_hash,role,enabled FROM users ORDER BY id",
                "position,id,name,kind,area FROM rooms ORDER BY id",
                "user_id,room_id,access FROM room_permissions ORDER BY user_id,room_id",
                "user_id FROM user_cinema_access ORDER BY user_id",
                "url,encrypted_token FROM ha_connection WHERE id=1",
                "id,kind,target_id,name,room_id FROM room_bindings ORDER BY id",
                "id,name,elevation FROM floor_levels ORDER BY id",
                "room_id,position,layout,level_id FROM floor_rooms ORDER BY room_id",
                "owner_id,position,neighbor_id FROM floor_neighbors ORDER BY owner_id,position,neighbor_id",
                "id,position,lower_room_id,upper_room_id,kind,x,y,width,depth,direction FROM floor_structures ORDER BY id",
                "room_id,position,kind,x,y,rotation,binding_id,width,depth,height,material,color,model_id "
                "FROM floor_items ORDER BY room_id,position",
                "room_id,texture_id,uses FROM floor_texture_refs ORDER BY room_id,texture_id",
                "id,name,digest,data FROM surface_textures ORDER BY id",
                "id,name,digest,data FROM furniture_models ORDER BY id",
            ))
    with _database(wall / "fnos.sqlite3") as db:
        record = db.execute("SELECT salt,verifier,preferences FROM cinema_admin WHERE id=1").fetchone()
        _require(record or (not claimed and not (wall / ".cinema-claimed").exists()), "未找到影视墙管理员。")
        saved = cipher(setup / "settings.key")
        if record:
            _require(record[0] and record[1] and isinstance(json.loads(saved.decrypt(record[2])), dict),
                     "无法读取原影视设置。")
        else:
            _require(db.execute("SELECT 1 FROM cinema_admin LIMIT 1").fetchone() is None, "影视墙管理员异常。")
        for profile, in db.execute("SELECT profile FROM fn_official WHERE profile IS NOT NULL"):
            _require(record and isinstance(json.loads(saved.decrypt(profile)), dict), "无法读取原飞牛授权。")
        if inventory:
            _hash_rows(digest, db, (
                "id,salt,verifier,preferences FROM cinema_admin ORDER BY id",
                "id,profile FROM fn_official ORDER BY id",
                "id,library,film,season,episode FROM fn_jobs ORDER BY id",
                "job,receipt FROM fn_operations ORDER BY job",
                "id,source,info,job FROM fn_local_media ORDER BY id",
                "slot,payload FROM fn_native ORDER BY slot",
            ))
    cert = x509.load_pem_x509_certificate((tls / "server.crt").read_bytes())
    key = serialization.load_pem_private_key((tls / "server.key").read_bytes(), password=None)
    thumbprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
    _require(key.public_key() == cert.public_key() and
             all((folder / "tls.sha256").read_text().strip() == thumbprint for folder in (tls, setup)),
             "两项服务的证书不匹配。")
    if any(os.path.lexists(setup / name) for name in ("server.crt", "server.key", ".active")):
        copy = x509.load_pem_x509_certificate((setup / "server.crt").read_bytes())
        pem = serialization.load_pem_private_key((setup / "server.key").read_bytes(), password=None)
        _require(copy == cert and pem.public_key() == cert.public_key(), "影视墙证书与中枢不匹配。")
    digest.update(thumbprint.encode())
    if _LIBRETV_AUTH in roots:
        password = _libretv_password(roots[_LIBRETV_AUTH], empty=empty_libretv)
        if inventory and not empty_libretv:
            digest.update(b"\x00libretv_auth\x00")
            digest.update(password or b"")
    return {"claimed": bool(record), "fingerprint": digest.hexdigest()}


def _archive(roots, stream, *, claimed=None):
    files = {key: sorted(_entries(roots[key], key)) for key in _DATA}
    # The original maintenance command always requires a configured cinema.
    state = _validate(roots, claimed=claimed is not False, inventory=claimed is not None)
    if _LIBRETV_AUTH in roots:
        credential = roots[_LIBRETV_AUTH] / _LIBRETV_PASSWORD
        files[_LIBRETV_AUTH] = [credential] if credential.exists() else []
    headers = {"smart-home.snapshot": json.dumps(state)} if claimed is not None else {}
    with tarfile.open(fileobj=stream, mode="w|", dereference=False, pax_headers=headers) as archive:
        for key, entries in files.items():
            root = roots[key]
            archive.add(root, arcname=key, recursive=False)
            for file in entries:
                archive.add(file, arcname=key + "/" + file.relative_to(root).as_posix(), recursive=False)


def _restore(roots, stream):
    """Only write to empty, separate volumes. Never extract through a link."""
    _require(all(not any(root.iterdir()) for root in roots.values()), "只能恢复到新建的空卷。")
    directories = {}

    def metadata(path, member):
        os.chown(path, member.uid, member.gid, follow_symlinks=False)
        if not member.issym():
            os.chmod(path, member.mode & 0o777)
            os.utime(path, (member.mtime, member.mtime))

    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            key, *tail = member.name.split("/")
            _require(key in roots and not any(part in ("", ".", "..") or "\\" in part for part in tail),
                     "备份路径无效。")
            path = roots[key].joinpath(*tail)
            _require(path not in directories and (path.parent in directories if tail else member.isdir()),
                     "备份目录结构错误。")
            if key == _LIBRETV_AUTH:
                _require(not tail or (tail == [_LIBRETV_PASSWORD] and member.type == tarfile.REGTYPE
                                      and 0 < member.size <= _LIBRETV_MAX_BYTES), "LibreTV 备份条目无效。")
                _libretv_permissions(member.uid, member.gid, member.mode, 0o640 if tail else 0o750)
            if member.isdir():
                if tail:
                    path.mkdir(mode=0o700)
                directories[path] = member
            elif member.type == tarfile.REGTYPE:
                with archive.extractfile(member) as src:
                    password = _libretv_contents(src) if key == _LIBRETV_AUTH else None
                    with path.open("xb") as dst:
                        if password is None:
                            shutil.copyfileobj(src, dst)
                        else:
                            dst.write(password)
                        dst.flush()
                        os.fsync(dst.fileno())
                metadata(path, member)
            elif member.issym():
                _check_alias(key, "/".join(tail), member.linkname)
                path.symlink_to(member.linkname)
                metadata(path, member)
            else:
                raise ValueError("备份文件类型无效。")
    _require(all(root in directories for root in roots.values()), "备份缺少数据卷。")
    for path, member in reversed(directories.items()):
        metadata(path, member)


def _worker_args(image_id, volumes, action, claimed=None):
    _require(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id), "需要已核验的本地影视镜像。")
    _require(action in {"snapshot", "verify", "verify-legacy", "restore"}, "备份操作无效。")
    libretv = _LIBRETV_AUTH in volumes
    _require(action != "verify-legacy" or libretv, "缺少待验证的 LibreTV 密码卷。")
    args = ["run", "--rm", "--pull=never", "--network=none", "--user=0:0", "--read-only",
            "--log-driver=none", "--security-opt=no-new-privileges", "--cap-drop=ALL",
            "--cap-add=DAC_OVERRIDE", "--tmpfs=/tmp:rw,nosuid,nodev,noexec,mode=0700", "--entrypoint=python"]
    if action == "restore":
        args.extend(["-i", "--cap-add=CHOWN", "--cap-add=FOWNER"])
    names = set()
    for key in (*_DATA, _LIBRETV_AUTH) if libretv else _DATA:
        name = volumes.get(key)
        _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]+", name)
                 and name not in names, "无效或重复的数据卷。")
        names.add(name)
        mount = f"type=volume,source={name},target=/snapshot/{key},volume-nocopy"
        args.extend(["--mount", mount if action == "restore" else mount + ",readonly"])
    args.extend([image_id, "-IB", "-c", Path(__file__).read_text(encoding="utf-8"), action])
    if claimed is not None:
        _require(type(claimed) is bool, "影视墙状态无效。")
        args.append("1" if claimed else "0")
    if libretv:
        args.append("--libretv-auth")
    return args


def _capture(image_id, volumes, destination, *, claimed=None):
    args = _worker_args(image_id, volumes, "snapshot", claimed)
    with tempfile.NamedTemporaryFile(dir=destination) as stream:
        _docker(*args, output=stream, timeout=1800)
        stream.flush()
        os.fsync(stream.fileno())
        size = stream.seek(0, os.SEEK_END)
        _require(size >= 1024 and size % 512 == 0, "备份长度无效。")
        stream.seek(-1024, os.SEEK_END)
        _require(stream.read(1024) == bytes(1024), "备份未完整写入。")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            names = set(archive.getnames())
            _require(_REQUIRED.issubset(names) and (_LIBRETV_AUTH in names) == (_LIBRETV_AUTH in volumes),
                     "未收到完整备份。")
            if claimed is not None:
                state = json.loads(archive.pax_headers["smart-home.snapshot"])
                _require(isinstance(state, dict) and set(state) == {"claimed", "fingerprint"}
                         and type(state["claimed"]) is bool and isinstance(state["fingerprint"], str)
                         and re.fullmatch(r"[0-9a-f]{64}", state["fingerprint"]), "备份状态无效。")
        stream.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        os.link(stream.name, destination / "volumes.tar")
    if claimed is not None:
        return {"schema": 2 if _LIBRETV_AUTH in volumes else 1, "sha256": digest.hexdigest(), "size": size, **state}
    return digest.hexdigest()


def _resume(ids):
    failed = []
    for name in ("hub", "cinema"):
        if name not in ids:
            continue
        try:
            _docker("start", ids[name], timeout=60)
            for _ in range(60):
                status = json.loads(_docker("container", "inspect", ids[name]))[0]["State"]
                if status.get("Health", {}).get("Status") == "healthy" and status["Status"] == "running":
                    break
                time.sleep(1)
            else:
                failed.append(name)
        except Exception:
            failed.append(name)
    _require(not failed, "无法确认原服务已恢复，请检查原容器 " + "、".join(failed) + "。")


def backup(project: str, destination: Path, image: str):
    """Return verified IDs with both services stopped. Any failure after stop attempts restart."""
    _require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project), "合装项目名无效。")
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@-]{0,254}", image), "影视镜像名无效。")
    destination = Path(destination)
    _require(not destination.is_symlink(), "请选择独立的空备份目录。")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(not any(destination.iterdir()), "请选择空备份目录，原文件未覆盖。")
    info = _identify(project)
    volumes = info["volumes"]
    _check_volumes(project, volumes)
    image_id = _docker("image", "inspect", "--format", "{{.Id}}", image).decode().strip()
    _require(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id), "本机缺少配套影视镜像。")
    attempted = {}
    try:
        for name in ("cinema", "hub"):
            ident = attempted[name] = info["containers"][name]
            _docker("stop", "--time", "40", ident, timeout=60)
            state = json.loads(_docker("container", "inspect", ident))[0]["State"]
            _require(state["Status"] == "exited", "原服务尚未停止。")
        _check_volumes(project, volumes)
        for volume in volumes.values():
            _require(not _docker("ps", "--quiet", "--filter", "volume=" + volume).strip(), "原数据卷仍在使用。")
        checksum = _capture(image_id, volumes, destination)
        with os.fdopen(os.open(destination / "manifest.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            json.dump({**info, "sha256": checksum}, f)
            f.flush()
            os.fsync(f.fileno())
        return info
    except BaseException as exc:
        _resume(attempted)
        raise RuntimeError(f"备份未完成，已重新启动原服务。{exc if isinstance(exc, RuntimeError) else ''}") from None


if __name__ == "__main__" and sys.argv[0] == "-c":
    try:
        os.umask(0o077)
        _require(Path("/opt/product/product").read_text().strip() == "wall", "镜像类型不匹配。")
        options = sys.argv[1:]
        mounted = (*_DATA, _LIBRETV_AUTH) if options[-1:] == ["--libretv-auth"] else _DATA
        if _LIBRETV_AUTH in mounted:
            options.pop()
        roots = {k: Path("/snapshot") / k for k in mounted}
        if options == ["restore"]:
            _restore(roots, sys.stdin.buffer)
        elif options == ["snapshot"]:
            _archive(roots, sys.stdout.buffer)
        else:
            action, flag = options
            _require(flag in {"0", "1"} and action in {"snapshot", "verify", "verify-legacy"}, "备份参数无效。")
            if action == "snapshot":
                _archive(roots, sys.stdout.buffer, claimed=flag == "1")
            else:
                for key, root in roots.items():
                    if key == _LIBRETV_AUTH:
                        continue
                    for _ in _entries(root, key):
                        pass
                print(json.dumps(_validate(roots, claimed=flag == "1", inventory=True,
                                           empty_libretv=action == "verify-legacy")))
    except Exception:
        sys.exit(42)
