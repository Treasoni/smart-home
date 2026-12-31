"""Snapshots of the persistent volumes in a managed installation.

The engine verifies ownership and stops all writers before capture. Only the
isolated cinema worker mounts these volumes. Backups are private to the updater.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

if __package__ == "updater":
    import media_guard as guard
else:
    from .. import media_guard as guard


def _check(manifest: dict) -> None:
    if not (type(manifest) is dict and type(manifest.get("schema")) is int and manifest["schema"] in (1, 2)
            and type(manifest.get("claimed")) is bool
            and type(manifest.get("size")) is int and manifest["size"] > 0
            and all(isinstance(manifest.get(k), str) and re.fullmatch("[0-9a-f]{64}", manifest[k])
                    for k in ("sha256", "fingerprint"))):
        raise RuntimeError("升级备份清单无效。")


def capture(volumes: dict[str, str], image: str, destination: Path, *, claimed: bool) -> dict:
    """Create the archive without replacing an earlier backup or exposing credentials."""
    if type(claimed) is not bool or destination.is_symlink():
        raise RuntimeError("备份参数无效。")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise RuntimeError("请使用独立空目录保存升级备份。")
    manifest = guard._capture(image, volumes, destination, claimed=claimed)
    _check(manifest)
    if os.name == "posix":
        # Ensure the new name survives a power failure before the journal advances.
        directory = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return manifest


def restore(volumes: dict[str, str], image: str, destination: Path, manifest: dict) -> None:
    """Recover only into pre-created empty volumes. Never touch the failed installation."""
    _check(manifest)
    if (guard._LIBRETV_AUTH in volumes) != (manifest["schema"] == 2):
        raise RuntimeError("恢复目标与升级备份的卷清单不匹配。")
    archive = destination / "volumes.tar"
    if destination.is_symlink() or archive.is_symlink() or not archive.is_file():
        raise RuntimeError("升级备份缺失或路径无效。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(archive, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != manifest["size"]
                or hashlib.file_digest(stream, "sha256").hexdigest() != manifest["sha256"]):
            raise RuntimeError("升级备份校验失败，未写入目标卷。")
        stream.seek(0)
        guard._docker(*guard._worker_args(image, volumes, "restore"), source=stream, timeout=1800)
    verify(volumes, image, manifest)


def verify(volumes: dict[str, str], image: str, manifest: dict) -> None:
    """Compare protected state after startup in maintenance mode or after restore."""
    _check(manifest)
    libretv = guard._LIBRETV_AUTH in volumes
    if manifest["schema"] == 2 and not libretv:
        raise RuntimeError("缺少升级备份中的 LibreTV 密码卷。")
    # A four-volume installation can add LibreTV while retaining its previous fingerprint.
    action = "verify-legacy" if libretv and manifest["schema"] == 1 else "verify"
    args = guard._worker_args(image, volumes, action, manifest["claimed"])
    current = json.loads(guard._docker(*args, timeout=1800))
    if current != {"claimed": manifest["claimed"], "fingerprint": manifest["fingerprint"]}:
        raise RuntimeError("账号、设备关联、影视设置、LibreTV 密码或证书与升级前不一致。")
