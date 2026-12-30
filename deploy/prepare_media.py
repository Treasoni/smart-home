"""Stage just the reviewed cinema changes on top of the shipped combined product.

The research branch predates the hub bridge and casting. Never overwrite an existing
checkout, or copy unrelated edits (in particular the paused import work).
"""
import argparse
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = "ac69f941aae97db495d44e7bf955e087e8c567e9"
PRODUCT = "64bc664d2f79a840c7e5fa381a1738c9e356ee36"
PATCH = [
    *("apps/api/app/fnos_" + key + ".py" for key in (
        "cli", "discovery", "jobs", "main", "online", "receive", "requests", "sites")),
    *("apps/web/src/Fnos" + key + ".tsx" for key in (
        "Official", "Online", "Search", "Wall", "WallSettings", "Follows", "Requests")),
    "apps/web/src/PlayerGuide.tsx", "apps/web/src/fnos-online.css", "apps/web/src/fnos-discover.css",
    "deploy/nginx.fnos.conf", "deploy/check.py", "apps/api/requirements.txt",
]
NEW = [
    *("apps/api/app/fnos_" + key + ".py" for key in (
        "companion", "storage", "storage_smb", "storage_dav", "library", "library_scan", "playback", "tvbox")),
    "apps/web/src/FnosFolders.tsx", "apps/web/src/FnosLibrary.tsx", "apps/web/src/fnos-library.css",
    "deploy/companion/controller.py", "deploy/product/start.py", "deploy/product/Dockerfile",
    "deploy/product/Dockerfile.dockerignore", "deploy/media.md", "deploy/media_smoke.py",
]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def merge(path, product):
    base = git("show", RESEARCH + ":" + path)
    feature = (ROOT / path).read_bytes()
    if path.endswith("/fnos_cli.py"):
        # Pick only the runtime location and validation. Preserve the paused
        # import draft in the checkout without adding its commands to the image.
        start, end = b"ROOT = Path(", b"def origin("
        ref = base[base.index(start):base.index(end)]
        segment = feature[feature.index(start):feature.index(end)]
        assert product.count(ref) == 1 and b"def available()" in segment
        return product.replace(ref, segment)
    if path in ("deploy/nginx.fnos.conf", "deploy/check.py"):
        # Only extend the viewer route list. Keep the product's bridge and cast blocks.
        old = b"|trailer|art/"
        new = b"|trailer|local(?:/(?:play|stop|(?:status|video)/[a-f0-9]+))?|art/"
        assert feature == base.replace(old, new) and product.count(old) == (1 if path.endswith(".py") else 2)
        return product.replace(old, new)
    if path.endswith("/fnos_main.py"):
        # Product inserts its home socket setup just above this line.
        old = b"asyncio.create_task(app.state.jobs.run(),"
        new = b"asyncio.create_task(fnos_companion.run_jobs(app.state.jobs),"
        assert base.count(old) == product.count(old) == feature.count(new) == 1
        base = base.replace(old, new)
        product = product.replace(old, new)
    if path.endswith("FnosWallSettings.tsx"):
        # Product wraps the preceding family setting in a combined-mode conditional.
        # Remove the superseded legacy instructions from both inputs before merging.
        start = base.index("    {player === 'fnos' && <Setting title=\"NAS 本地整理".encode())
        end = base.index(b"    {player === 'fnos' && (config.configured", start)
        legacy = base[start:end]
        assert product.count(legacy) == 1 and legacy not in feature
        product = product.replace(legacy, b"")
        base = base.replace(legacy, b"")
    if base == product:
        return feature
    with tempfile.TemporaryDirectory() as directory:
        paths = [Path(directory, name) for name in ("product", "base", "feature")]
        for name, data in zip(paths, (product, base, feature)):
            name.write_bytes(data)
        result = subprocess.run(["git", "merge-file", "-p", *paths], capture_output=True)
        if result.returncode:
            raise RuntimeError("合装基线存在冲突，请开发者核对 " + path)
        return result.stdout


def stage(destination):
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", PRODUCT, "apps", "deploy", "compose.yaml", "THIRD_PARTY_NOTICES.md"],
                       cwd=ROOT, stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as files:
            files.extractall(destination, filter="data")
    for path in PATCH:
        target = destination / path
        target.write_bytes(merge(path, target.read_bytes()))
    for path in NEW:
        target = destination / path
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / path, target)
    notices = destination / "THIRD_PARTY_NOTICES.md"
    notices.write_text(notices.read_text().replace(
        "由可选的 Compose 配置从上游镜像仓库拉取，使用前请阅读上游的学习研究和非营利使用说明。基础部署不启动该服务。",
        "由固定源码 221665fb 构建，监听地址改为容器内回环，搜索进程默认关闭。使用前请阅读上游的学习研究和非营利使用说明。"
        "许可全文在影视镜像内 /opt/search/LICENSE.pansou。"
        "\n\n本测试包还会在构建时安装 smbprotocol 和 Debian 提供的 FFmpeg。"
        "相关许可见安装后的 Python 包元数据及镜像中的 /usr/share/doc/ffmpeg/copyright。"))
    for module, text in (("apps/api/app/fnos_main.py", "home_allowed"), ("apps/api/app/fnos_online.py", "native.allow"),
                         ("apps/web/src/FnosOnline.tsx", "CastControls"), ("deploy/nginx.fnos.conf", "local(?:")):
        if text not in (destination / module).read_text():
            raise RuntimeError("缺少合装所需的影院模块 " + module)

    # Leave the published two-service baseline untouched for upgrade tests.
    # The offline override changes only the cinema image and pull policy.
    shutil.copyfile(ROOT / "deploy/compose.media.yaml", destination / "compose.media.yaml")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    stage(parser.parse_args().output.absolute())
