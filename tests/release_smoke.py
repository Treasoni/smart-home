"""Exercise independent installs, updates and recovery with existing local smoke images.

No registry, build, production Compose file, user-supplied project or volume is used.
Both successful package versions use the same application binaries.
"""
from contextlib import closing, ExitStack
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time

from compose_smoke import ROOT, ROOMS, check, credentials, smoke_environment, web_client


ENV = {k: v for k, v in smoke_environment().items() if not k.startswith("RELEASE_")}
PYTHON = [sys.executable, "-B"]
PREFIX = "release-" + secrets.token_hex(10)
REPOSITORY = "localhost:5011/" + PREFIX
API, WEB = "smart-home-api:smoke", "smart-home-web:smoke"


def docker(*args):
    return subprocess.check_output(["docker", *args], cwd=ROOT, env=ENV, text=True).strip()


def tag(stack, source, name, suffix="smoke"):
    repository = f"{REPOSITORY}/{name}"
    temporary = f"{repository}:{suffix}"
    docker("tag", source, temporary)
    stack.callback(docker, "image", "rm", temporary)
    refs = json.loads(docker("image", "inspect", "--format", "{{json .RepoDigests}}", temporary))
    digest = next((ref.split("@")[1] for ref in refs or [] if ref.startswith(repository + "@sha256:")), None)
    check(digest, "Docker 未为本地测试标签提供摘要，请使用支持本地镜像摘要的存储后端")
    return digest


def bundle(output, version, api, web):
    # No CLI in this test. A CLI lookup would fail because we never tag that repository.
    subprocess.run([*PYTHON, ROOT / "deploy/build_release.py", "--output", output, "--version", version,
                    "--repository", REPOSITORY, "--api", api, "--web", web, "--api-fnos", api],
                   env=ENV, check=True, stdout=subprocess.DEVNULL)
    with tarfile.open(output / f"smart-home-{version}.tar.gz") as archive:
        archive.extractall(output, filter="data")
    return output / f"smart-home-{version}" / "manage.py"


def manage(script, state, *args, failure=False):
    result = subprocess.run([*PYTHON, script, *args, "--state", state], cwd=state.parent,
                            env=ENV, capture_output=True, text=True)
    if (result.returncode != 0) != failure:
        sys.stderr.write(result.stdout + result.stderr)
        raise AssertionError(f"{script.parent.name} {args[0]} 返回码不符合预期")
    return result.stdout + result.stderr


def current(state, version):
    config = json.loads((state / "current.json").read_text())
    check(config["version"] == version, f"{state.name} 未运行预期版本 {version}")
    return config["storage"]


def resources(project):
    project_filter = "label=com.docker.compose.project=" + project
    ids = docker("container", "ls", "-aq", "--no-trunc", "--filter", project_filter).split()
    networks = docker("network", "ls", "-q", "--no-trunc", "--filter", project_filter).split()
    volumes = docker("volume", "ls", "-q", "--filter", "label=smart-home.release.project=" + project).split()
    return ids, networks, volumes


def cleanup(project):
    ids, networks, volumes = resources(project)
    if ids:
        docker("container", "rm", "-f", *ids)
    if networks:
        docker("network", "rm", *networks)
    if volumes:
        check(all(v.startswith(project + "_") for v in volumes), "测试卷名与标签不符")
        docker("volume", "rm", *volumes)
    check(not any(resources(project)), "测试资源未全部清理")


def reclaim_setup(state):
    # On Linux the offline initializer changes the setup directory owner to UID 10001.
    # Restore just that directory's owner so TemporaryDirectory can unlink its contents.
    for path in (state / "data").glob("*/setup"):
        if os.access(path, os.W_OK | os.X_OK):
            continue
        check(path.resolve() == path and path.is_dir(), "测试设置目录无效")
        docker("run", "--rm", "--pull=never", "--network=none", "--read-only", "--user=0:0",
               "--cap-drop=ALL", "--cap-add=CHOWN", "--mount", f"type=bind,source={path},target=/setup",
               "--entrypoint", "python", API, "-c", "import os, sys; os.chown('/setup', int(sys.argv[1]), -1)",
               str(os.getuid()))


def live(project):
    ids = docker("container", "ls", "-q", "--filter", "label=com.docker.compose.project=" + project).split()
    check(len(ids) == 2, f"{project} 服务数量异常")
    result = {}
    for item in json.loads(docker("inspect", *ids)):
        name = item["Config"]["Labels"]["com.docker.compose.service"]
        check(item["State"]["Health"]["Status"] == "healthy", f"{name} 未通过健康检查")
        ports = item["NetworkSettings"]["Ports"]
        for bindings in ports.values():
            for port in bindings or []:
                check(name == "web" and port["HostIp"] == "127.0.0.1", "只允许 Web 回环访问")
        result[name] = (item["Id"], item["State"]["StartedAt"])
    check(set(result) == {"api", "web"}, "出现计划外服务")
    return result


def home(port, login, room=None):
    client = web_client(f"127.0.0.1:{port}")
    if room is None:
        client("POST", "/api/auth/setup", login, 201)
        room = client("POST", ROOMS, {"name": "客厅", "kind": "living"}, 201)
    else:
        client("POST", "/api/auth/login", login)
    check(client("GET", ROOMS) == [room], "原账号或房间数据不匹配")
    return client, room


def wall(project, port, password, *, claim=False):
    services = live(project)
    api = services["api"][0]
    certificate = docker("exec", services["web"][0], "cat", "/tls/server.crt")
    context = ssl.create_default_context(cadata=certificate)
    data = {"password": password}
    if claim:
        data["code"] = docker("exec", api, "cat", "/setup-data/pairing.txt")
    path = "/api/admin/claim" if claim else "/api/admin/login"
    headers = {"Origin": f"https://127.0.0.1:{port}", "Content-Type": "application/json", "X-Smart-Home": "1"}
    deadline = time.monotonic() + 15
    while True:
        try:
            with closing(HTTPSConnection("127.0.0.1", port, context=context, timeout=5)) as conn:
                conn.connect()
                break
        except (ConnectionError, TimeoutError, ssl.SSLEOFError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    with closing(HTTPSConnection("127.0.0.1", port, context=context, timeout=5)) as conn:
        conn.request("POST", path, json.dumps(data), headers)
        with conn.getresponse() as response:
            check(response.status == 200 and json.load(response)["authenticated"], "影视墙管理员验证失败")
    key = docker("exec", api, "python", "-c",
                 "import hashlib; print(hashlib.sha256(open('/setup-data/settings.key','rb').read()).hexdigest())")
    return key, certificate


def exercise(root, stack):
    # Reserve distinct ephemeral loopback ports for both installations and the wall.
    with ExitStack() as sockets:
        ports = []
        for _ in range(4):
            sock = sockets.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            ports.append(str(sock.getsockname()[1]))
    api = tag(stack, API, "api")
    web = tag(stack, WEB, "web")
    first = bundle(root, "v1.0.0", api, web)
    second = bundle(root, "v1.1.0", api, web)
    missing = bundle(root, "v1.2.0", api, "sha256:" + secrets.token_hex(32))
    broken = bundle(root, "v1.3.0", tag(stack, WEB, "api", "broken"), web)

    a, b, media = (root / (PREFIX + suffix) for suffix in ("-a", "-b", "-wall"))
    stack.callback(reclaim_setup, media)
    for state in (a, b, media):
        check(not any(resources(state.name)), "测试项目已存在")
        stack.callback(cleanup, state.name)
    for state, port in ((a, ports[0]), (b, ports[1])):
        manage(first, state, "install", "home", "--project", state.name, "--port", port, "--cached")
    manage(first, media, "install", "wall", "--project", media.name, "--bind-ip", "127.0.0.1",
           "--admin-port", ports[2], "--family-port", ports[3], "--cached")
    login, other, password = credentials(), credentials(), secrets.token_hex(18)
    _, room = home(ports[0], login)
    _, other_room = home(ports[1], other)
    keys = wall(media.name, ports[2], password, claim=True)
    original = current(a, "v1.0.0")
    # Subsequent commands must not rely on files from the initial extraction directory.
    first.parent.rename(root / "moved-old-package")
    old_a, old_b, old_wall = live(a.name), live(b.name), live(media.name)
    print("三个隔离实例安装、首次设置和健康检查通过。", flush=True)

    error = manage(missing, a, "update", "--cached", failure=True)
    check(f"{REPOSITORY}/web@" in error and not (a / "pending.json").exists(), "未检测到缺少的 Web 镜像\n" + error)
    check(live(a.name) == old_a and current(a, "v1.0.0") == original, "镜像缺失时不应停机")
    manage(second, a, "update", "--cached")
    current(a, "v1.1.0")
    client, _ = home(ports[0], login, room)
    client("POST", ROOMS, {"name": "升级后新增"}, 201)
    check(live(b.name) == old_b and live(media.name) == old_wall, "升级中控影响了其他实例")
    current(b, "v1.0.0")
    current(media, "v1.0.0")
    print("缺镜像不停机、单独升级和旧账号数据保留通过。", flush=True)

    manage(second, a, "rollback", "--confirm-restore")
    restored = current(a, "v1.0.0")
    check(restored["room_data"] != original["room_data"], "未使用新卷恢复")
    home(ports[0], login, room)

    # The cached image exists but is Nginx instead of the API. Startup must fail
    # after backup and the old release must become healthy without manual steps.
    error = manage(broken, a, "update", "--cached", failure=True)
    check(current(a, "v1.0.0")["room_data"] != restored["room_data"] and not (a / "pending.json").exists(),
          "启动故障未触发自动恢复\n" + error)
    home(ports[0], login, room)
    check(live(b.name) == old_b and live(media.name) == old_wall, "中控回退影响了其他实例")
    print("手动回退和错误镜像启动失败后的自动恢复通过。", flush=True)

    recovered_a = live(a.name)
    manage(second, media, "update", "--cached")
    current(media, "v1.1.0")
    check(wall(media.name, ports[2], password) == keys, "影视墙设置密钥或证书变化")
    check(live(a.name) == recovered_a and live(b.name) == old_b, "影视墙升级影响了中控")
    home(ports[1], other, other_room)
    print("影视墙升级后原管理员、设置密钥和证书均保留，其他实例未重启。", flush=True)
    manage(second, media, "rollback", "--confirm-restore")
    current(media, "v1.0.0")
    check(wall(media.name, ports[2], password) == keys, "影视墙回退丢失设置密钥或证书")
    check(live(a.name) == recovered_a and live(b.name) == old_b, "影视墙回退影响了中控")

    clone = root / (PREFIX + "-copy")
    check(not any(resources(clone.name)), "迁移项目已存在")
    stack.callback(cleanup, clone.name)
    docker("container", "stop", *(item[0] for item in old_b.values()))
    manage(second, clone, "install", "home", "--project", clone.name, "--port", ports[1],
           "--cached", "--from-project", b.name)
    check(current(clone, "v1.1.0")["room_data"] != current(b, "v1.0.0")["room_data"], "迁移复用了原卷")
    home(ports[1], other, other_room)
    check(live(a.name) == recovered_a, "迁移影响了其他客户")
    print("影视墙回退、从停用项目迁移和原账号登录通过。", flush=True)


if __name__ == "__main__":
    endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
    endpoint = endpoint or docker("context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}')
    check(endpoint.startswith("unix://"), "只允许使用本机 Docker Unix 套接字")
    folder = Path(os.environ.get("SMART_HOME_TLS_TEST_ROOT") or ROOT / "workspace" / "tls-tests").resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=PREFIX) as temporary, ExitStack() as cleanup_stack:
        exercise(Path(temporary), cleanup_stack)
    print("测试临时标签、容器、网络、卷及目录已清理。")
