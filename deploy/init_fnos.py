"""First start of the separate fnOS wall. No media or cloud volumes."""
import os
from pathlib import Path

from init import prepare_tls


def prepare_socket(directory: Path):
    # A fresh volume can be root-owned. Only change the private mount root;
    # leave an existing Unix socket to the discovery server on restart.
    if directory.is_symlink() or any(p.name != "discovery.sock" or p.is_symlink() or not p.is_socket()
                                     for p in directory.iterdir()):
        raise SystemExit("请为 DLNA 服务使用独立的套接字卷。")
    os.chown(directory, 10001, 10001)
    os.chmod(directory, 0o700)


def prepare_libretv(directory: Path):
    # The wall owns this volume. LibreTV joins its read-only group.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(fd, 10001, 10001)
        os.fchmod(fd, 0o750)
    finally:
        os.close(fd)


if __name__ == "__main__":
    os.umask(0o077)
    setup = Path("/setup-data")
    tls = Path("/tls")
    if os.getenv("FNOS_DLNA_INIT") == "1":
        try:
            prepare_socket(Path("/dlna-socket"))
        except OSError:
            raise SystemExit("请检查 DLNA 套接字卷的挂载和写入权限。") from None
    libretv = os.getenv("FNOS_LIBRETV_PASSWORD_DIR")
    if libretv:
        try:
            prepare_libretv(Path(libretv))
        except OSError:
            raise SystemExit("请检查 LibreTV 密码卷的挂载和写入权限。") from None
    try:
        # Do not take ownership of a different directory accidentally mounted here.
        allowed = {"settings.key", "pairing.txt", "tls.sha256", ".DS_Store", "Thumbs.db"}
        if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in setup.iterdir()):
            raise SystemExit("请使用单独的 fnos-setup 目录，不要挂载其他应用或片库目录。")
        os.chown(setup, 10001, 10001)
        os.chmod(setup, 0o700)
        # Copies made by a NAS file manager can retain the owner's UID instead of the API UID.
        key = setup / "settings.key"
        if key.exists():
            with os.fdopen(os.open(key, os.O_RDONLY | os.O_NOFOLLOW), "rb") as saved:
                if os.fstat(saved.fileno()).st_nlink != 1:
                    raise SystemExit("请使用独立的 settings.key 副本。")
                os.fchown(saved.fileno(), 10001, 10001)
                os.fchmod(saved.fileno(), 0o600)
        os.chmod(tls, 0o700)
        # The automatic product supervisor performs initial synchronization
        # and subsequent renewals through the same guarded path.
        if not all(os.getenv(flag) == "1" for flag in ("SMART_HOME_AUTO_LAN", "SMART_HOME_BOX", "SMART_HOME_COMBINED")):
            prepare_tls(tls, Path("/certs"), setup, os.getenv("FNOS_TLS_HOST", "").strip())
            os.chown(setup / "tls.sha256", 10001, 10001)
    except OSError:
        raise SystemExit("检查 fnos-setup 和证书卷的写入权限，以及 fnos-certs 中的证书与私钥是否齐全。") from None
    except Exception:
        raise SystemExit("检查证书主机名、有效期、配套私钥和 PEM 格式。") from None
