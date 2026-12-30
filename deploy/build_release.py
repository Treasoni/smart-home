"""Assemble the customer bundle from the same checkout as the published images."""

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
# Archive paths are fixed. Never recurse through a developer's working directory.
FILES = {
    **{name: f"deploy/release/{name}" for name in (
        "manage.py", "snapshot.py", "compose.home.yaml", "compose.wall.yaml",
        "compose.cli.yaml", "compose.dlna.yaml", "compose.lan.yaml", "README.md",
    )},
    "THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
    **{f"deploy/{name}": f"deploy/{name}" for name in (
        "lan.py", "lan_cert.py",
    )},
}
IMAGE_NAMES = ("smart-home", "smart-cinema")
PLATFORMS = ("linux/amd64", "linux/arm64")
NUMBER = r"(?:0|[1-9][0-9]*)"
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
PATH_PART = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
HUB_HOSTS = {"docker.io", "index.docker.io", "registry-1.docker.io", "registry.hub.docker.com"}


def validate_target(version: str, repository: str) -> str:
    """Validate before logging in. A bare namespace could send images to Docker Hub."""
    if len(version) > 128 or not re.fullmatch(rf"v{NUMBER}\.{NUMBER}\.{NUMBER}", version):
        raise ValueError("版本须为 vX.Y.Z，例如 v1.2.3")
    target = re.fullmatch(
        rf"(?P<host>{HOST_LABEL}(?:\.{HOST_LABEL})*)(?::(?P<port>[0-9]{{1,5}}))?(?:/{PATH_PART})+",
        repository,
    )
    if not target or len(repository + "/smart-cinema") > 255:
        raise ValueError("仓库格式为 registry.example.com[:端口]/命名空间，不要包含协议、凭据或标签")
    host, port = target.group("host", "port")
    if "." not in host and host != "localhost" and not port:
        raise ValueError("请明确指定镜像仓库主机")
    if port and not 1 <= int(port) <= 65535:
        raise ValueError("无效的仓库端口")
    if host in HUB_HOSTS and not re.fullmatch(r"docker\.io/[a-z0-9]+(?:[_-][a-z0-9]+)*", repository):
        raise ValueError("Docker Hub 只接受 docker.io/用户名或组织名")
    return repository.split("/", 1)[0]


def workflow_target(tag: str, sha: str, source: str, configured: str) -> tuple[str, str]:
    """Only a commit-specific test tag can bypass production registry settings."""
    ghcr = f"ghcr.io/{source.lower()}"
    if tag.startswith("ghcr-test-"):
        if not re.fullmatch("[0-9a-f]{40}", sha) or tag != f"ghcr-test-{sha[:12]}":
            raise ValueError("测试标签必须是 ghcr-test- 加当前提交的前 12 位")
        return validate_target("v0.0.0", ghcr), ghcr
    registry = validate_target(tag, configured)
    if registry.partition(":")[0] == "ghcr.io" and configured != ghcr:
        raise ValueError("GHCR 只允许发布到当前项目的私有镜像路径")
    return registry, configured


def check_hub_tags(version: str, repository: str):
    """Fail closed on ambiguous registry errors before pushing either image."""
    if validate_target(version, repository) != "docker.io":
        raise ValueError("只检查 Docker Hub 发布版本")
    for name in IMAGE_NAMES:
        target = f"{repository}/{name}:{version}"
        result = subprocess.run(
            ["docker", "buildx", "imagetools", "inspect", "--raw", target],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=90,
        )
        if result.returncode == 0:
            raise ValueError(f"{target} 已存在，请使用新版本号")
        if not re.search(r": not found$|manifest unknown", result.stderr.strip(), re.I):
            raise ValueError(f"无法确认 {target} 是否可用，请检查仓库和访问权限")


def read_inputs(root: Path) -> dict[str, bytes]:
    root = root.resolve(strict=True)
    files = {}
    for name, source in FILES.items():
        path = root / source
        if not path.is_file() or path.resolve(strict=True) != path:
            raise ValueError(f"缺少发布文件或路径包含符号链接：{source}")
        files[name] = path.read_bytes()
    return files


def check_platforms(image: str):
    """Check by digest, not a movable tag. Attestations may add unknown/unknown entries."""
    raw = subprocess.check_output(["docker", "buildx", "imagetools", "inspect", "--raw", image], timeout=90)
    seen = set()
    for item in json.loads(raw).get("manifests", []):
        platform = item.get("platform") or {}
        seen.add(f"{platform.get('os')}/{platform.get('architecture')}")
    missing = set(PLATFORMS) - seen
    if missing:
        raise ValueError(f"{image} 缺少镜像平台 {', '.join(sorted(missing))}")


def build(root: Path, output: Path, version: str, repository: str, digests: dict[str, str],
          *, verify_published: bool = False) -> Path:
    validate_target(version, repository)
    if set(digests) != set(IMAGE_NAMES) or not all(
        re.fullmatch("sha256:[0-9a-f]{64}", value) for value in digests.values()
    ):
        raise ValueError("需要 smart-home、smart-cinema 两个多架构镜像的 sha256 摘要")
    files = read_inputs(root)
    manifest = {
        "schema": 2,
        "version": version,
        "package_version": version,
        "platforms": PLATFORMS,
        "database_compatibility": "snapshot-required",
        "images": {name: f"{repository}/{name}@{digests[name]}" for name in IMAGE_NAMES},
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    if verify_published:
        for image in manifest["images"].values():
            check_platforms(image)
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    prefix = "smart-home-" + version
    # Normalize metadata so the same inputs yield the same checksum on every runner.
    buffer = io.BytesIO()
    with gzip.GzipFile(mode="wb", fileobj=buffer, mtime=0) as zipped:
        with tarfile.open(mode="w", fileobj=zipped) as archive:
            for name, data in sorted(files.items()):
                entry = tarfile.TarInfo(f"{prefix}/{name}")
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
    output.mkdir(parents=True, exist_ok=True)
    bundle = output / f"{prefix}.tar.gz"
    checksum = output / f"{bundle.name}.sha256"
    payload = buffer.getvalue()
    if checksum.exists() or bundle.exists():
        raise FileExistsError("目标版本的部署包或校验文件已存在，请使用空输出目录")
    with bundle.open("xb") as dest:
        dest.write(payload)
    with checksum.open("x", encoding="ascii", newline="\n") as dest:
        dest.write(f"{hashlib.sha256(payload).hexdigest()}  {bundle.name}\n")
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--verify-published", action="store_true", help="打包前从已登录的仓库核对两种产品的多架构清单")
    parser.add_argument("--output", type=Path, required=True)
    for name in IMAGE_NAMES:
        parser.add_argument(f"--{name}", required=True, metavar="sha256:…")
    args = parser.parse_args()
    digests = {name: getattr(args, name.replace("-", "_")) for name in IMAGE_NAMES}
    try:
        print(build(ROOT, args.output, args.version, args.repository, digests, verify_published=args.verify_published))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
