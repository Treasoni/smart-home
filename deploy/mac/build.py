"""Build a user-launched menu bar app for an existing Mac + Colima installation."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent


def build(directory: Path, digest: str, output: Path) -> None:
    docker = shutil.which("docker")
    if sys.platform != "darwin" or not docker or not Path(docker).is_absolute():
        raise ValueError("需要 macOS 和可用的 Docker 命令行")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("请传入本地家居 API 镜像 ID")
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("请指定原有的家庭证书目录")
    if output.suffix != ".app" or output.is_symlink() or output.exists():
        raise ValueError("请选择尚未存在的 .app 路径")
    config = {"directory": str(directory.resolve()), "python": sys.executable,
              "image": digest, "tools": str(Path(docker).parent)}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        bundle = Path(temp) / output.name
        contents = bundle / "Contents"
        resources = contents / "Resources"
        resources.mkdir(parents=True)
        (contents / "MacOS").mkdir()
        shutil.copyfile(SOURCE / "Info.plist", contents / "Info.plist")
        # Copy only the entrypoint and its library. No CA files or secrets in the app.
        for script in ("mac_lan.py", "lan.py", "lan_cert.py"):
            shutil.copyfile(SOURCE.parent / script, resources / script)
        (resources / "installation.json").write_text(json.dumps(config), encoding="utf-8")
        subprocess.run(["/usr/bin/swiftc", "-O", "-module-cache-path", Path(temp) / "modules",
                        "-o", contents / "MacOS" / "MobileAccess", SOURCE / "MobileAccess.swift"], check=True)
        subprocess.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", bundle], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", bundle], check=True)
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        bundle.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--api-image", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    build(args.directory, args.api_image, args.output)
