"""Render the public Docker Hub Compose file or pinned private GHCR installers."""

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "deploy/box"
SOURCE = "ghcr.io/treasoni/smart-home"
TAG = "${SMART_BOX_TAG:?请使用已填好版本的安装文件}"
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = rf"v{NUMBER}\.{NUMBER}\.{NUMBER}"
HUB = r"docker\.io/[a-z0-9]+(?:[_-][a-z0-9]+)*"


def read_input(path: Path) -> bytes:
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"缺少安装文件或路径包含符号链接：{path.name}")
    return path.read_bytes()


def hub_compose(tag: str, repository: str, *, check_root: bool = False) -> bytes:
    """Only rewrite the two reviewed image/policy pairs in the root installer."""
    # An explicit /smart-home selects one repository with two versioned tags.
    # A namespace alone retains the two-repository layout of legacy releases.
    single = repository.endswith("/smart-home") and repository.count("/") == 2
    namespace = repository.removesuffix("/smart-home") if single else repository
    if not re.fullmatch(HUB, namespace) or len(namespace + "/smart-cinema") > 255:
        raise ValueError("需要 docker.io/命名空间 或 docker.io/命名空间/smart-home")
    if not re.fullmatch(VERSION, tag) or len("cinema-" + tag if single else tag) > 128:
        raise ValueError("Docker Hub 镜像需要 vX.Y.Z 版本号")
    original = text = read_input(ROOT / "compose.yaml").decode("utf-8").replace("\r\n", "\n")
    # A previous release can be repinned. Reject partial edits and mixed versions.
    if ("$" in text or len(re.findall(r"(?m)^ +image:", text)) != 2
            or len(re.findall(r"(?m)^ +pull_policy:", text)) != 2):
        raise ValueError("根 compose.yaml 需要两个无占位符的镜像及拉取策略")
    sources = set()
    for service, product in (("hub", "smart-home"), ("cinema", "smart-cinema")):
        pattern = rf"(?m)^  {service}:\n    image: (\S+)\n    pull_policy: (\S+)$"
        match = re.search(pattern, original)
        if not match:
            raise ValueError(f"请核对根 compose.yaml 中 {service} 的镜像和拉取策略")
        image, policy = match.groups()
        if (image, policy) == (f"{product}:smoke", "never"):
            sources.add(("local", "smoke"))
        elif service == "cinema" and policy == "missing" and (
                source := re.fullmatch(rf"({HUB})/smart-home:cinema-({VERSION})", image)):
            sources.add(source.groups())
        elif policy == "missing" and (source := re.fullmatch(rf"({HUB})/{product}:({VERSION})", image)):
            sources.add(source.groups())
        else:
            raise ValueError(f"根 compose.yaml 中 {service} 的镜像或拉取策略无效")
        if single:
            target = f"{repository}:{'cinema-' if service == 'cinema' else ''}{tag}"
        else:
            target = f"{repository}/{product}:{tag}"
        text = text.replace(match[0], f"  {service}:\n    image: {target}\n    pull_policy: missing")
    if len(sources) != 1:
        raise ValueError("两个镜像必须来自同一命名空间和版本")
    if check_root and text != original:
        raise ValueError("根 compose.yaml 尚未指向本次 Docker Hub 发布的两款镜像")
    return text.encode("utf-8")


def instructions(tag: str) -> bytes:
    text = read_input(TEMPLATES / "README.md").decode("utf-8")
    text = re.sub(r"\[([^\]\n]+)\]\([^)\n]+\)", r"\1", text)
    lines = [f"盒子安装包 {tag}", ""]
    for line in text.splitlines():
        if line.startswith("| ---"):
            continue
        if line.startswith("|"):
            line = "    ".join(cell.strip() for cell in line.strip("|").split("|"))
        lines.append(line.lstrip("# ").replace("**", "").replace("`", ""))
    return ("\n".join(lines) + "\n").encode("utf-8")


def bundle_bytes(tag: str, installers: dict[str, bytes]) -> bytes:
    files = {
        **installers,
        "先读我.txt": instructions(tag),
        "手机图解.html": read_input(ROOT / "docs/quick-start.html"),
        "新手图解.pdf": read_input(ROOT / "docs/quick-start.pdf"),
    }
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in files.items():
            # Fixed timestamps, Unix permissions and stored bytes make the
            # checksum reproducible across local and Actions environments.
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return output.getvalue()


def ghcr_files(tag: str, repository: str, bundle: bool) -> dict[str, bytes]:
    if len(tag) > 128 or not re.fullmatch(rf"{VERSION}|ghcr-test-[a-f0-9]{{12}}", tag):
        raise ValueError("需要 vX.Y.Z 版本号或与测试提交对应的 ghcr-test 标签")
    if not re.fullmatch(r"ghcr\.io/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]*", repository):
        raise ValueError("需要 GHCR 私有仓库路径")
    files = {}
    for name in ("home", "cinema", "both"):
        path = TEMPLATES / f"compose.{name}.yaml"
        text = read_input(path).decode("utf-8").replace("\r\n", "\n")
        products = ("home", "cinema") if name == "both" else (name,)
        images = [line.strip() for line in text.splitlines() if line.strip().startswith("image:")]
        expected = [f'image: "{SOURCE}/smart-{product}:{TAG}"' for product in products]
        if images != expected or text.count(TAG) != len(products) or text.count(SOURCE + "/") != len(products):
            raise ValueError(f"请检查模板 {path.name} 中的镜像版本")
        files[path.name] = text.replace(SOURCE + "/", repository + "/").replace(TAG, tag).encode("utf-8")
    if bundle:
        name = f"smart-box-{tag}.zip"
        files[name] = bundle_bytes(tag, files)
        digest = hashlib.sha256(files[name]).hexdigest()
        files[name + ".sha256"] = f"{digest}  {name}\n".encode("ascii")
    return files


def render(tag: str, output: Path, repository: str = SOURCE, *, bundle: bool = False):
    if repository.startswith("docker.io/"):
        if bundle:
            raise ValueError("Docker Hub 只生成根 compose.yaml，旧版 ZIP 仅用于 GHCR")
        files = {"compose.yaml": hub_compose(tag, repository)}
    else:
        files = ghcr_files(tag, repository, bundle)
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() or (output / name).is_symlink() for name in files):
        raise FileExistsError("请指定新的输出目录，避免覆盖已有安装文件")
    for name, data in files.items():
        with (output / name).open("xb") as target:
            target.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path)
    target.add_argument("--check-root", action="store_true", help="检查根 compose.yaml 是否已固定到 Docker Hub 目标版本")
    parser.add_argument("--repository", default=SOURCE)
    parser.add_argument("--bundle", action="store_true", help="同时生成三合一安装 ZIP 及 SHA-256 校验文件")
    args = parser.parse_args()
    try:
        if args.check_root:
            if args.bundle:
                parser.error("--check-root 与 --bundle 不能同时使用")
            hub_compose(args.tag, args.repository, check_root=True)
        else:
            render(args.tag, args.output, args.repository, bundle=args.bundle)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
