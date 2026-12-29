"""Render the three independent installation files for one verified GHCR test build."""

import argparse
from pathlib import Path
import re


TEMPLATES = Path(__file__).resolve().parent / "box"
SOURCE = "ghcr.io/treasoni/smart-home"
TAG = "${SMART_BOX_TAG:?请使用已填好版本的安装文件}"


def render(tag: str, output: Path, repository: str = SOURCE):
    if not re.fullmatch(r"ghcr-test-[a-f0-9]{12}", tag):
        raise ValueError("需要与测试提交对应的 ghcr-test 标签")
    if not re.fullmatch(r"ghcr\.io/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]*", repository):
        raise ValueError("需要 GHCR 私有仓库路径")
    files = {}
    for name in ("home", "cinema", "both"):
        path = TEMPLATES / f"compose.{name}.yaml"
        text = path.read_text(encoding="utf-8")
        count = 2 if name == "both" else 1
        if text.count(TAG) != count or text.count(SOURCE + "/") != count:
            raise ValueError(f"请检查模板 {path.name} 中的镜像版本")
        files[path.name] = text.replace(SOURCE + "/", repository + "/").replace(TAG, tag)
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in files):
        raise FileExistsError("请指定新的输出目录，避免覆盖已有安装文件")
    for name, text in files.items():
        with (output / name).open("x", encoding="utf-8") as target:
            target.write(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", default=SOURCE)
    args = parser.parse_args()
    render(args.tag, args.output, args.repository)
