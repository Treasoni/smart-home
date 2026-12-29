#!/usr/bin/env python3
"""在运行 Docker 的主机上安装、升级和恢复一个独立的中控或影视墙。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

if __package__:
    from . import snapshot
else:
    import snapshot

BUNDLE = Path(__file__).resolve().parent
VERSION = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
IMAGE = re.compile(r"([a-z0-9][a-z0-9.-]*(?::\d+)?/(?:[a-z0-9][a-z0-9._-]*/)+)"
                   r"(smart-home|smart-cinema|api|web|api-fnos)@sha256:[a-f0-9]{64}")
PRODUCT = {"home": "smart-home", "wall": "smart-cinema"}
FILES = {"manage.py", "snapshot.py", "compose.home.yaml", "compose.wall.yaml",
         "compose.lan.yaml", "compose.dlna.yaml", "compose.cli.yaml", "README.md",
         "THIRD_PARTY_NOTICES.md", "deploy/lan.py", "deploy/lan_cert.py"}
# Existing installations retain their original, integrity-checked deployment files.
LEGACY_FILES = FILES | {"deploy/init.py", "deploy/init_fnos.py", "deploy/nginx.fnos.conf"}
VOLUMES = {"home": ("room_data",), "wall": ("fnos_data", "fnos_tls")}
LABEL = "smart-home.release.project"
UP = ("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "120", "--force-recreate")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def version(value):
    match = VERSION.fullmatch(value)
    require(match, "版本号必须为 v主版本.次版本.修订号")
    return tuple(map(int, match.groups()))


def manifest(folder):
    data = read(folder / "manifest.json")
    schema = data["schema"]
    require(type(schema) is int and schema in (1, 2), "无法识别的安装包格式")
    version(data["version"])
    require(set(data["files"]) == (LEGACY_FILES if schema == 1 else FILES), "部署包文件清单有误")
    for name, expected in data["files"].items():
        path = folder / name
        require(path.resolve() == path and path.is_file() and sha(path) == expected,
                f"部署文件校验失败：{name}")
    expected_images = {"api", "web", "api-fnos"} if schema == 1 else set(PRODUCT.values())
    require(set(data["images"]) == expected_images, "镜像清单不完整")
    repositories = set()
    for name, ref in data["images"].items():
        match = IMAGE.fullmatch(ref)
        require(match and match[2] == name, f"{name} 缺失仓库地址或固定镜像摘要")
        repositories.add(match[1])
    require(len(repositories) == 1, "组件镜像仓库不一致")
    return data


def cache_bundle(state):
    """Never write into the extracted package or depend on its original location."""
    data = manifest(BUNDLE)
    destination = state / "versions" / data["version"]
    destination.parent.mkdir(mode=0o700, exist_ok=True)
    if destination.exists():
        require(manifest(destination) == data, "同版本包内容不同，请使用新版本号")
    else:
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            for name in (*data["files"], "manifest.json"):
                target = Path(tmp) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(BUNDLE / name, target)
            require(manifest(Path(tmp)) == data, "部署包复制失败")
            Path(tmp).rename(destination)
    return data["version"], sha(destination / "manifest.json")


def docker(*args, env=None, capture=False):
    result = subprocess.run(["docker", *args], check=True, env=env, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else None


def output(*args):
    return docker(*args, capture=True)


def containers(project):
    require(PROJECT.fullmatch(project), "请使用小写英文、数字、连字符或下划线指定项目名")
    ids = output("ps", "-aq", "--filter", f"label=com.docker.compose.project={project}").split()
    if not ids:
        return {}
    records = json.loads(output("inspect", *ids))
    result = {}
    for item in records:
        labels = item["Config"]["Labels"]
        name = labels["com.docker.compose.service"]
        require(labels["com.docker.compose.project"] == project and name not in result,
                "项目包含重复服务或其他项目的容器")
        result[name] = item
    return result


def lan_tools(folder):
    spec = importlib.util.spec_from_file_location("lan", folder / "deploy/lan.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fresh_storage(state, config):
    project = config["project"]
    token = uuid4().hex[:12]
    result = {}
    existing = set(output("volume", "ls", "--format", "{{.Name}}").splitlines())
    for key in VOLUMES[config["app"]]:
        volume = f"{project}_{token}_{key}"
        require(volume not in existing, "目标数据卷已存在")
        docker("volume", "create", "--label", f"{LABEL}={project}", volume, capture=True)
        result[key] = volume
    for key in (["setup", "certs"] if config["app"] == "wall" else ["lan"] if config.get("lan") else []):
        folder = state / "data" / token / key
        folder.mkdir(parents=True, mode=0o700)
        result[key] = str(folder)
    return result


@dataclass
class Deployment:
    state: Path
    config: dict

    def __post_init__(self):
        cfg = self.config
        self.project = cfg["project"]
        require(PROJECT.fullmatch(self.project), "无效的项目名")
        self.app = cfg["app"]
        require(self.app in VOLUMES, "未知应用")
        version(cfg["version"])
        self.folder = self.state / "versions" / cfg["version"]
        require(sha(self.folder / "manifest.json") == cfg["manifest"], "已存部署清单被改动")
        data = manifest(self.folder)
        require(data["version"] == cfg["version"], "清单版本不匹配")
        self.images = data["images"]
        self.storage = cfg["storage"]
        self.legacy = data["schema"] == 1
        self.api = self.images["api" if self.legacy else PRODUCT[self.app]]
        self.lan = cfg.get("lan")

    def services(self):
        """Map live service names to pinned images, including archived split releases."""
        images = {"api": self.api}
        if self.legacy:
            images["web"] = self.images["web"]
            if self.app == "wall":
                images["init"] = self.api
                if self.config.get("cli"):
                    images["api"] = self.images["api-fnos"]
        if self.app == "wall" and "CINEMA_DLNA_INTERFACE" in self.config["env"]:
            images["dlna"] = self.api
        return images

    def prepare(self, cached):
        start = time.monotonic()
        arch = output("info", "--format", "{{.OSType}}/{{.Architecture}}")
        arch = {"linux/aarch64": "linux/arm64", "linux/x86_64": "linux/amd64"}.get(arch, arch)
        require(arch in ("linux/arm64", "linux/amd64"), "需要 Linux AMD64 或 ARM64 Docker 引擎")
        for image in dict.fromkeys(self.services().values()):
            if not cached:
                docker("pull", image)
            platform = output("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image)
            require(platform == arch, f"{image} 镜像平台 {platform} 与 {arch} 不匹配")
        print(f"镜像就绪，耗时 {time.monotonic()-start:.1f} 秒", flush=True)

    def compose(self, *args, capture=False):
        # Do not let a developer's .env, profile or Compose overrides leak into a customer project.
        excluded = ("COMPOSE_", "SMART_HOME_", "FNOS_", "CINEMA_", "RELEASE_")
        env = {k: v for k, v in os.environ.items() if not k.startswith(excluded)}
        env.update(self.config["env"], COMPOSE_DISABLE_ENV_FILE="1")
        if self.legacy:
            env.update(RELEASE_API_IMAGE=self.api, RELEASE_WEB_IMAGE=self.images["web"],
                       RELEASE_FNOS_IMAGE=self.images["api-fnos"])
        else:
            env["RELEASE_PRODUCT_IMAGE"] = self.api
        files = [f"compose.{self.app}.yaml"]
        for name in VOLUMES[self.app]:
            env["RELEASE_" + name.upper()] = self.storage[name]
        if self.app == "wall":
            env.update(FNOS_SETUP_DIR=self.storage["setup"], FNOS_CERT_DIR=self.storage["certs"])
            if self.config.get("cli"):
                files.append("compose.cli.yaml")
            if "CINEMA_DLNA_INTERFACE" in env:
                files.append("compose.dlna.yaml")
        if self.lan:
            files.append("compose.lan.yaml")
            env.update(lan_tools(self.folder).settings(*self.lan, Path(self.storage["lan"])))
        options = [arg for name in files for arg in ("-f", str(self.folder / name))]
        return docker("compose", "-p", self.project, *options, *args, env=env, capture=capture)

    def check_config(self, *, renewal=False):
        self.compose("config", "--quiet")
        if self.lan and not renewal:
            lan_tools(self.folder).certificates("check", self.lan[0], Path(self.storage["lan"]), image=self.api)

    def probe(self):
        required = (["room_data/smart-home.sqlite3"] if self.app == "home" else
                    ["fnos_data/fnos.sqlite3", "fnos_tls/server.crt", "fnos_tls/server.key", "setup/settings.key"])
        if self.lan:
            required.extend(["lan/server/tls.crt", "lan/server/tls.key", "lan/ca.crt"])
        return snapshot.probe(self.api, self.storage, required)

    def check_owner(self, *, partial=False):
        live = containers(self.project)
        expected = self.services()
        require(live.keys() <= expected.keys() if partial else live.keys() == expected.keys(),
                "项目服务不符，拒绝操作")
        gateway, initializer = ("web", "init") if self.legacy else ("api", "api")
        for name, item in live.items():
            files = item["Config"]["Labels"].get("com.docker.compose.project.config_files", "").split(",")
            require(files and Path(files[0]).parent.parent == self.state / "versions",
                    "项目名被其他部署占用，拒绝操作")
            if not partial:
                require(Path(files[0]).parent == self.folder, "运行中的版本与本地记录不一致")
                require(item["Config"]["Image"] == expected[name], f"{name} 容器镜像与记录不一致")
                mounts = {m["Destination"]: m.get("Name") or m["Source"] for m in item["Mounts"]}
                expected_mounts = {}
                if name == "api":
                    expected_mounts["/data"] = self.storage[VOLUMES[self.app][0]]
                if self.app == "wall":
                    if name in ("api", initializer):
                        expected_mounts["/setup-data"] = self.storage["setup"]
                    if name in (gateway, initializer):
                        expected_mounts["/tls"] = self.storage["fnos_tls"]
                    if name == initializer:
                        expected_mounts["/certs"] = self.storage["certs"]
                if self.lan and name == gateway:
                    for file in ("tls.crt", "tls.key"):
                        expected_mounts["/etc/nginx/tls/" + file] = str(Path(self.storage["lan"]) / "server" / file)
                for dest, source in expected_mounts.items():
                    require(mounts.get(dest) == source, f"{dest} 挂载与记录不一致")

    def up(self):
        start = time.monotonic()
        self.compose(*UP)
        self.check_owner()
        self.probe()
        if self.lan:
            lan_tools(self.folder).check_service(*self.lan, Path(self.storage["lan"]), wait=True)
        print(f"{self.project} {self.config['version']} 健康检查通过，启动耗时 {time.monotonic()-start:.1f} 秒")

    def preflight(self, *, renewal=False):
        self.check_owner()
        self.prepare(True)
        self.check_config(renewal=renewal)
        size = self.probe()
        require(shutil.disk_usage(self.state).free > size * 2 + 64 * 1024**2, "备份空间不足，请清理磁盘后重试")


def backup_stopped(old):
    """All writers must be stopped before the byte-for-byte copy."""
    old.probe()
    token = time.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:10]
    folder = old.state / "backups" / token
    folder.mkdir(parents=True, mode=0o700)
    snapshot.capture(old.api, old.storage, folder / "data.tar")
    save(folder / "deployment.json", old.config)
    print(f"已备份 {old.project} {old.config['version']} 至 {folder}", flush=True)
    return token


def restored(old, token):
    require(re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{10}", token or ""), "请指定已有备份编号")
    folder = old.state / "backups" / token
    config = read(folder / "deployment.json")
    require((config["project"], config["app"]) == (old.project, old.app), "备份属于其他项目")
    target = Deployment(old.state, config)
    target.prepare(True)
    config["storage"] = fresh_storage(old.state, config)
    target = Deployment(old.state, config)
    snapshot.restore(target.api, folder / "data.tar", target.storage)
    target.probe()
    target.check_config()
    return target


def activate(target):
    target.up()
    pending = target.state / "pending.json"
    save(target.state / "current.json", {**target.config, "transaction": read(pending)["transaction"]})
    pending.unlink()


def resume(state):
    pending = read(state / "pending.json")
    # A crash after committing the healthy version must not undo it on restart.
    current = state / "current.json"
    if current.exists() and read(current).get("transaction") == pending["transaction"]:
        committed = Deployment(state, read(current))
        committed.check_owner()
        committed.probe()
        (state / "pending.json").unlink()
        return
    old = Deployment(state, pending["original"])
    # A failed cross-format rollback can leave the old web/init services in this project.
    layout = old
    if "legacy_layout" in pending:
        layout = Deployment(state, pending["legacy_layout"])
        require(layout.legacy and (layout.project, layout.app) == (old.project, old.app),
                "中断的操作记录与原项目不一致")
    layout.check_owner(partial=True)
    if pending.get("backup"):
        # Prepare a separate restoration first. A failed copy must never overwrite live files.
        target = restored(old, pending["backup"])
        layout.compose("down" if "legacy_layout" in pending else "stop")
    else:
        # No upgraded process has had access to these volumes.
        target = old
        target.prepare(True)
        target.check_config()
        if not pending.get("install"):
            target.probe()
    activate(target)


def change(old, action, cached, token=None):
    old.preflight(renewal=action == "renew")
    if action == "update":
        name, digest = cache_bundle(old.state)
        if name == old.config["version"]:
            print(f"已经是 {name}，无需更新")
            return
        require(version(name) > version(old.config["version"]), "旧版本请通过 rollback 配合备份恢复")
        new = Deployment(old.state, {**old.config, "version": name, "manifest": digest})
        new.prepare(cached)
        new.check_config()
    elif action == "rollback":
        new = restored(old, token or old.config.get("previous"))
    else:
        require(action in ("backup", "renew"), "未知操作")
        require(action != "renew" or old.lan, "此中控没有配置家庭 HTTPS")
        new = Deployment(old.state, dict(old.config))

    if action == "renew":
        # Sign in a separate directory: a leaf may have expired, and the original may still be in use.
        copy = old.state / "data" / uuid4().hex[:12] / "lan"
        shutil.copytree(old.storage["lan"], copy, symlinks=True)
        renewed = {**old.config, "storage": {**old.storage, "lan": str(copy)}}
        new = Deployment(old.state, renewed)
        lan_tools(old.folder).certificates("renew", old.lan[0], copy, image=old.api)
        new.check_config()

    pending = old.state / "pending.json"
    journal = {"original": old.config, "transaction": uuid4().hex}
    save(pending, journal)
    try:
        old.compose("stop")
        backup_id = backup_stopped(old)
        if action != "backup":
            if old.legacy != new.legacy:
                journal["legacy_layout"] = (old if old.legacy else new).config
            save(pending, {**journal, "backup": backup_id})
            if "legacy_layout" in journal:
                # Drop only this stopped project's old service layout. Never delete volumes.
                old.compose("down")
            if action != "renew":
                new.config["previous"] = backup_id
        activate(new)
    except (Exception, KeyboardInterrupt):
        print("操作未完成，尝试恢复原版本。新写入不会被直接覆盖。", file=sys.stderr)
        try:
            resume(old.state)
        except (Exception, KeyboardInterrupt) as exc:
            raise RuntimeError("自动恢复未完成，保留了操作记录和数据。排查后执行 recover --confirm-restore。"
                               f" 恢复错误：{exc}") from exc
        raise


def port(value):
    result = int(value)
    if not 1 <= result <= 65535:
        raise argparse.ArgumentTypeError("端口须在 1 至 65535 之间")
    return result


def settings(args):
    require(PROJECT.fullmatch(args.project), "无效的项目名")
    cfg = {"project": args.project, "app": args.app, "env": {}}
    if args.app == "home":
        cfg["env"]["SMART_HOME_PORT"] = str(args.port)
        if args.lan_ip:
            cfg["lan"] = [args.lan_ip, args.https_port]
    else:
        require(args.admin_port != args.family_port, "管理与家人访问端口必须不同")
        bind = ipaddress.IPv4Address(args.bind_ip)
        require(bind.is_loopback or (bind.is_private and not bind.is_unspecified and not bind.is_link_local),
                "影视墙请绑定本机或指定的家庭内网地址")
        cfg["env"].update(FNOS_BIND_IP=str(bind), FNOS_ADMIN_PORT=str(args.admin_port),
                          FNOS_FAMILY_PORT=str(args.family_port), FNOS_TLS_HOST=args.tls_host or str(bind))
        cfg["cli"] = args.fnos_cli
        if args.dlna_ip:
            lan_tools(BUNDLE).settings(args.dlna_ip, 1, Path("."))
            cfg["env"]["CINEMA_DLNA_INTERFACE"] = args.dlna_ip
    return cfg


def import_stopped(target, source, lan_dir):
    """Copy a stopped project without changing its files, volumes or containers."""
    require(source != target.project, "迁移必须使用新项目名，原项目保留供回退")
    records = containers(source)
    require("api" in records and all(item["State"]["Status"] in ("exited", "created")
                                     for item in records.values()),
            "旧项目必须存在且已停止，请核对项目名和全部服务")
    integrated = "web" not in records
    gateway, initializer = ("api", "api") if integrated else ("web", "init")
    if integrated:
        match = IMAGE.fullmatch(records["api"].get("Config", {}).get("Image", ""))
        require(match and match[2] == PRODUCT[target.app], "来源项目不是所选产品的标准单镜像部署")
    expected = {"api", gateway}
    if target.app == "wall":
        expected.add(initializer)
        if "dlna" in records:
            expected.add("dlna")
    require(records.keys() == expected, "旧项目的服务与所选产品不符，请核对部署方式及第三方组件")
    mounts = {name: {m["Destination"]: m for m in item["Mounts"]} for name, item in records.items()}
    old = {}
    for service, dest, key in ([("api", "/data", "room_data")] if target.app == "home" else [
            ("api", "/data", "fnos_data"), (gateway, "/tls", "fnos_tls"),
            ("api", "/setup-data", "setup"), (initializer, "/certs", "certs")]):
        require(dest in mounts[service], f"原项目缺少 {dest} 挂载，请核对部署方式")
        mount = mounts[service][dest]
        require(mount["Type"] == ("volume" if key in VOLUMES[target.app] else "bind"),
                "旧版挂载方式与标准配置不符")
        old[key] = mount.get("Name") or mount["Source"]
    if target.app == "home":
        require(("/etc/nginx/tls/tls.crt" in mounts[gateway]) == bool(target.lan) == bool(lan_dir),
                "旧项目使用家庭 HTTPS 时必须提供 --lan-ip 和 --lan-dir")
        if lan_dir:
            old["lan"] = str(lan_dir.resolve(strict=True))
            require(mounts[gateway]["/etc/nginx/tls/tls.crt"]["Source"] ==
                    str(lan_dir.resolve() / "server/tls.crt"), "家庭证书目录不匹配")
    else:
        require(("dlna" in records) == ("CINEMA_DLNA_INTERFACE" in target.config["env"]),
                "请保持旧项目的投屏方式")
        require(any(v.startswith("FNOS_CLI_BIN=") for v in records["api"]["Config"]["Env"])
                == bool(target.config["cli"]), "请保持旧项目的飞牛 CLI 配置")
        require("/organize/media" not in mounts["api"], "迁移前请核对外部整理目录")
    legacy = Deployment(target.state, {**target.config, "storage": old})
    legacy.probe()
    archive = target.state / f"import-{uuid4().hex}.tar"
    snapshot.capture(target.api, old, archive)
    snapshot.restore(target.api, archive, target.storage)
    target.probe()


def install(state, args):
    require(not (state / "current.json").exists(), "该状态目录已经安装，请用 update")
    name, digest = cache_bundle(state)
    config = {**settings(args), "version": name, "manifest": digest, "storage": {}}
    require(not containers(config["project"]), "项目名已被占用，请为每位客户、每套应用选择独立名称")
    target = Deployment(state, config)
    if target.lan:
        lan_tools(target.folder).settings(*target.lan, state)
    target.prepare(args.cached)
    config["storage"] = fresh_storage(state, config)
    target = Deployment(state, config)
    if args.from_project:
        require(not getattr(args, "cert_dir", None), "迁移时自动复制旧证书，不应另设 --cert-dir")
        import_stopped(target, args.from_project, getattr(args, "lan_dir", None))
    elif target.lan:
        lan_tools(target.folder).certificates("init", target.lan[0], Path(target.storage["lan"]), image=target.api)
    elif target.app == "wall" and args.cert_dir:
        for name in ("server.key", "server.crt"):
            path = args.cert_dir / name
            require(path.is_file() and not path.is_symlink(), f"无效的证书文件 {name}")
            shutil.copyfile(path, Path(target.storage["certs"]) / name)
    target.check_config()
    require(not containers(target.project), "项目名已被占用")
    save(state / "pending.json", {"original": config, "install": True, "transaction": uuid4().hex})
    activate(target)


@contextmanager
def locked(state, installing):
    import fcntl

    if installing:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(state.is_dir() and state.stat().st_mode & 0o077 == 0,
            "请使用独立的私有状态目录（权限 0700），并核对路径")
    with (state / ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("该项目正在执行另一项操作") from None
        yield


def arguments(argv):
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    apps = actions.add_parser("install", help="从本版本包安装新实例").add_subparsers(dest="app", required=True)
    home = apps.add_parser("home", help="智能家居中控")
    home.add_argument("--port", type=port, default=8080)
    home.add_argument("--lan-ip")
    home.add_argument("--https-port", type=port, default=8443)
    home.add_argument("--lan-dir", type=Path, help="仅用于迁移已启用家庭 HTTPS 的中控")
    wall = apps.add_parser("wall", help="家庭影视墙")
    wall.add_argument("--bind-ip", default="127.0.0.1")
    wall.add_argument("--admin-port", type=port, default=18621)
    wall.add_argument("--family-port", type=port, default=18622)
    wall.add_argument("--tls-host")
    wall.add_argument("--cert-dir", type=Path)
    wall.add_argument("--fnos-cli", action="store_true")
    wall.add_argument("--dlna-ip")
    for cmd in (home, wall):
        cmd.add_argument("--project", required=True, help="本机唯一的 Compose 项目名")
        cmd.add_argument("--from-project", help="从已停止的旧项目复制数据，保留原项目")
    update = actions.add_parser("update", help="升级到当前安装包的版本")
    for cmd in (home, wall, update):
        cmd.add_argument("--cached", action="store_true", help="只用本地已缓存的相同摘要镜像")
    rollback = actions.add_parser("rollback", help="从上次更新前或指定的快照恢复")
    rollback.add_argument("--backup", help="备份编号，默认选择上次更新前的快照")
    recover = actions.add_parser("recover", help="处理未结束的操作")
    for cmd in (rollback, recover):
        cmd.add_argument("--confirm-restore", action="store_true", required=True,
                         help="确认将切换到快照数据，快照之后的写入不会出现在恢复版中")
    for cmd in (home, wall, update, rollback, recover,
                actions.add_parser("backup", help="停机备份后重启原版本"),
                actions.add_parser("renew", help="用现有根证书续签家庭 HTTPS"),
                actions.add_parser("status", help="查看项目、版本、挂载和服务状态"),
                actions.add_parser("start", help="按已保存配置重新启动服务")):
        cmd.add_argument("--state", type=Path, required=True, help="本机独立、持久的私有目录")
    return cli.parse_args(argv)


def main(argv=None):
    os.umask(0o077)
    args = arguments(argv)
    state = args.state.resolve()
    require(not state.is_relative_to(BUNDLE) and not any(c in str(state) for c in ',\n\r"'),
            "请将状态目录放在解压目录之外，避开逗号、引号与换行")
    with locked(state, args.action == "install"):
        pending = state / "pending.json"
        if args.action == "recover":
            require(pending.exists(), "没有中断的操作")
            return resume(state)
        if pending.exists():
            raise ValueError("上次操作尚未结束，请先核对现场并执行 recover --confirm-restore")
        if args.action == "install":
            return install(state, args)
        old = Deployment(state, read(state / "current.json"))
        if args.action == "status":
            print(f"{old.project} {old.app} {old.config['version']}，上次升级前备份 {old.config.get('previous', '无')}")
            print(json.dumps(old.storage, ensure_ascii=False))
            old.compose("ps", "-a")
        elif args.action == "start":
            old.check_owner(partial=True)
            old.prepare(True)
            old.check_config()
            old.probe()
            old.up()
        else:
            change(old, args.action, getattr(args, "cached", True), getattr(args, "backup", None))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"操作失败：{error}") from None
