"""Sign a combined release locally. Only the explicit publish command can write to Docker Hub."""

import argparse
import base64
import os
from pathlib import Path
import stat
import subprocess

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

if __package__:
    from .updater import channel
else:
    from updater import channel

DEFAULT_REPOSITORY = "docker.io/zhqnboutlook/smart-home"
ROOT = Path(__file__).resolve().parents[1]


def _key_path(path: Path) -> Path:
    if path.resolve().is_relative_to(ROOT) or path.is_symlink():
        raise ValueError("私钥需存放在项目外，不能是符号链接")
    return path


def generate_key(path: Path) -> str:
    key = Ed25519PrivateKey.generate()
    fd = os.open(_key_path(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ))
    return channel.public_key(key)


def load_key(path: Path) -> Ed25519PrivateKey:
    info = _key_path(path).stat()
    if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_mode & 0o077):
        raise ValueError("私钥必须为仅当前用户可读的普通文件")
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("需要 Ed25519 私钥")
    return key


def prepare(args) -> None:
    key = load_key(args.private_key)
    if channel.public_key(key) != args.public_key:
        raise ValueError("私钥与安装包公钥不匹配")
    registry = None if args.offline is not None else channel.Registry(args.repository)
    payload = {
        "schema": channel.ARTIFACT,
        "repository": args.repository,
        "version": args.version,
        "min_version": args.min_version,
        "notes": args.notes_file.read_text(encoding="utf-8").strip(),
        "images": channel.image_digests(args.version, registry=registry, offline=args.offline),
    }
    data = channel.sign(payload, key)
    channel.verify(data, args.public_key, args.repository)
    with args.output.open("xb") as output:
        output.write(data)
    print("已生成本地签名清单，尚未发布。")


def publish(data: bytes, repository: str, public_key: str, *, bootstrap: bool) -> None:
    release = channel.verify(data, public_key, repository)
    registry = channel.Registry(repository)
    if channel.image_digests(release["version"], registry=registry) != release["images"]:
        raise ValueError("公开标签与候选摘要不一致，取消发布")
    try:
        current = registry.stable(public_key)
    except channel.MissingManifest:
        if not bootstrap:
            raise ValueError("未找到稳定版，首次创建须显式指定 --bootstrap") from None
    else:
        if current == release:
            print("稳定版已是相同的签名清单。")
            return
        if bootstrap or not channel.allows(release, current["version"]):
            raise ValueError("不允许降级、覆盖同版本、重复初始化或跳过最低兼容版本")
    # All checks precede the only registry write. Never pass private key material to ORAS.
    annotation = channel.ANNOTATION + "=" + base64.b64encode(data).decode("ascii")
    cmd = [
        "oras", "push", "--image-spec", "v1.1", "--artifact-type", channel.ARTIFACT,
        "--annotation", annotation, f"{repository}:{channel.STABLE}",
    ]
    try:
        subprocess.run(cmd, check=True, timeout=90)
        if channel.fetch(repository, public_key) != release:
            raise ValueError("回读未匹配")
    except (subprocess.SubprocessError, OSError, ValueError) as error:
        raise ValueError("未确认稳定通道写入结果。请核对远端清单或重试同一份签名文件。") from error
    print("已发布并校验稳定版", release["version"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("keygen", help="首次生成 Ed25519 私钥并输出公钥")
    create.add_argument("--private-key", type=Path, required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--repository", default=DEFAULT_REPOSITORY)
    shared.add_argument("--public-key", required=True, help="安装包固定的 Base64 公钥")
    signing = argparse.ArgumentParser(add_help=False, parents=[shared])
    signing.add_argument("--private-key", type=Path, required=True)
    signing.add_argument("--version", required=True)
    signing.add_argument("--min-version", required=True)
    signing.add_argument("--notes-file", type=Path, required=True)
    signing.add_argument("--output", type=Path, required=True)
    candidate = commands.add_parser("prepare", parents=[signing], help="检查并签名，仅写本地文件")
    candidate.add_argument("--offline", type=Path, help="只读已保存的双平台索引目录，不访问网络")
    release = commands.add_parser("release", parents=[signing], help="正式发布末步，在线检查、签名并写入稳定通道")
    release.set_defaults(offline=None)
    release.add_argument("--bootstrap", action="store_true", help="仅在首次创建通道时使用")
    push = commands.add_parser("publish", parents=[shared], help="复核并写入 Docker Hub 稳定通道")
    push.add_argument("--input", type=Path, required=True)
    push.add_argument("--bootstrap", action="store_true", help="仅在首次创建通道时使用")
    args = parser.parse_args(argv)
    try:
        if args.action == "keygen":
            print(generate_key(args.private_key))
        else:
            if args.action in ("prepare", "release"):
                prepare(args)
            if args.action in ("publish", "release"):
                source = args.output if args.action == "release" else args.input
                publish(source.read_bytes(), args.repository, args.public_key, bootstrap=args.bootstrap)
    except (OSError, ValueError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
