"""Validate and back up one existing combined installation before the GUI upgrades it.

The host needs only Docker and the Python standard library. Database checks run
inside the local cinema image using read-only volumes, with no host paths or network.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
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
_REQUIRED = {"hub_data/smart-home.sqlite3", "hub_tls/server.crt", "hub_tls/server.key",
             "cinema_data/fnos.sqlite3", "cinema_setup/settings.key"}
_COMPOSE = "com.docker.compose."


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _docker(*args, output=None, timeout=30):
    try:
        result = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, timeout=timeout,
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


def _entries(root, key):
    """Only the managed certificate aliases can be symlinks. Never follow other links."""
    permitted = {".active": {".cert-a", ".cert-b"}}
    for name in ("server.crt", "server.key", "source", "tls.sha256"):
        permitted[name] = {".active/" + name}
    folders = [root]
    while folders:
        for file in folders.pop().iterdir():
            info = file.lstat()
            if stat.S_ISLNK(info.st_mode):
                path = file.relative_to(root).as_posix()
                _require(key in {"hub_tls", "cinema_setup"} and os.readlink(file) in permitted.get(path, ()),
                         "卷内包含意外链接。")
            elif stat.S_ISDIR(info.st_mode):
                folders.append(file)
            else:
                _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "卷内包含意外文件。")
            yield file


def _validate(roots):
    # These imports run only inside the pinned application image.
    from cryptography import x509
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes, serialization

    def open_db(file):
        db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            _require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "数据库校验未通过。")
            return db
        except BaseException:
            db.close()
            raise

    def cipher(key):
        _require(not key.stat().st_mode & 0o077 and key.stat().st_size == 44, "密钥权限或内容异常。")
        return Fernet(key.read_bytes())

    hub, tls, wall, setup = (roots[k] for k in _DATA)
    with closing(open_db(hub / "smart-home.sqlite3")) as db:
        _require(db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1 AND length(password_hash)>0")
                 .fetchone(), "未找到中枢管理员。")
        url, token = db.execute("SELECT url, encrypted_token FROM ha_connection WHERE id=1").fetchone()
        if url is not None or token is not None:
            source, _, secret = cipher(hub / "smart-home.sqlite3.ha.key").decrypt(token).decode().partition("\n")
            _require(source == url and secret, "中枢密钥与连接不匹配。")
    with closing(open_db(wall / "fnos.sqlite3")) as db:
        record = db.execute("""SELECT preferences FROM cinema_admin
            WHERE id=1 AND length(salt)>0 AND length(verifier)>0""").fetchone()
        _require(record, "未找到影视墙管理员。")
        saved = cipher(setup / "settings.key")
        _require(isinstance(json.loads(saved.decrypt(record[0])), dict), "无法读取原影视设置。")
        for profile, in db.execute("SELECT profile FROM fn_official WHERE profile IS NOT NULL"):
            _require(isinstance(json.loads(saved.decrypt(profile)), dict), "无法读取原飞牛授权。")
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


def _archive(roots, stream):
    files = {key: sorted(_entries(roots[key], key)) for key in _DATA}
    _validate(roots)
    with tarfile.open(fileobj=stream, mode="w|", dereference=False) as archive:
        for key in _DATA:
            root = roots[key]
            archive.add(root, arcname=key, recursive=False)
            for file in files[key]:
                archive.add(file, arcname=key + "/" + file.relative_to(root).as_posix(), recursive=False)


def _capture(image_id, volumes, destination):
    args = ["run", "--rm", "--pull=never", "--network=none", "--user=0:0", "--read-only",
            "--log-driver=none", "--security-opt=no-new-privileges", "--cap-drop=ALL",
            "--cap-add=DAC_OVERRIDE", "--entrypoint=python"]
    for key in _DATA:
        args.extend(["--mount", f"type=volume,source={volumes[key]},target=/snapshot/{key},volume-nocopy,readonly"])
    with tempfile.NamedTemporaryFile(dir=destination) as stream:
        _docker(*args, image_id, "-IB", "-c", Path(__file__).read_text(encoding="utf-8"), "snapshot",
                output=stream, timeout=1800)
        stream.flush()
        os.fsync(stream.fileno())
        size = stream.seek(0, os.SEEK_END)
        _require(size >= 1024 and size % 512 == 0, "备份长度无效。")
        stream.seek(-1024, os.SEEK_END)
        _require(stream.read(1024) == bytes(1024), "备份未完整写入。")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            _require(_REQUIRED.issubset(archive.getnames()), "未收到完整备份。")
        stream.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        os.link(stream.name, destination / "volumes.tar")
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


if __name__ == "__main__" and sys.argv == ["-c", "snapshot"]:
    try:
        _require(Path("/opt/product/product").read_text().strip() == "wall", "镜像类型不匹配。")
        _archive({k: Path("/snapshot") / k for k in _DATA}, sys.stdout.buffer)
    except Exception:
        sys.exit(42)
