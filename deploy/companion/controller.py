"""Cinema's parent process owns one optional, isolated search worker.

Only the cinema API inherits a connected control descriptor. No listening control
port, shell, network-supplied command arguments or container API are needed.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess

JAIL = Path("/opt/search")
CLI = Path("/dev/shm/fnos-cli")
WORKER = 10002


def prepare_cli():
    # Docker's existing /dev/shm is a separate tmpfs. Refuse disk-backed
    # substitutes and pre-existing paths.
    try:
        with open("/proc/self/mountinfo") as info:
            if not any(row.split()[4] == "/dev/shm" and " - tmpfs " in row for row in info):
                return
        CLI.mkdir(mode=0o700)
        os.chown(CLI, 10001, 10001, follow_symlinks=False)
    except OSError:
        pass  # An unavailable CLI must never block the library or the hub.


def launch():
    channels, plugins = (JAIL / "defaults").read_text().splitlines()
    if not channels or not plugins:
        raise ValueError("Missing bundled search defaults")
    # The chroot has no access to the library, credentials, bridge, or setup
    # volumes. Only the cache directory is writable by the search worker.
    for name in ("resolv.conf", "hosts"):
        shutil.copyfile("/etc/" + name, JAIL / "etc" / name)
    env = {
        "CHANNELS": channels, "ENABLED_PLUGINS": plugins, "PORT": "8888",
        "HOME": "/cache", "TMPDIR": "/cache", "CACHE_PATH": "/cache",
        "TZ": "Asia/Shanghai", "CACHE_ENABLED": "true", "CACHE_MAX_SIZE": "64",
        "CACHE_TTL": "15", "ASYNC_PLUGIN_ENABLED": "true", "ASYNC_CACHE_TTL_HOURS": "1",
        "CONCURRENCY": "8", "HTTP_MAX_CONNS": "16", "ASYNC_RESPONSE_TIMEOUT": "3",
        "ASYNC_MAX_BACKGROUND_WORKERS": "4", "ASYNC_MAX_BACKGROUND_TASKS": "20",
        "ASYNC_LOG_ENABLED": "false", "INSECURE_SKIP_TLS_VERIFY": "false",
        "GOMEMLIMIT": "128MiB", "GOMAXPROCS": "2", "AUTH_ENABLED": "false",
    }
    return subprocess.Popen(
        ["/usr/sbin/chroot", f"--userspec={WORKER}:{WORKER}", f"--groups={WORKER}", str(JAIL), "/pansou"],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, close_fds=True, umask=0o077,
    )


class Search:
    def __init__(self):
        self.child = None
        self.parent, self.api = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.parent.setblocking(False)

    def api_options(self):
        fd = self.api.fileno()
        return dict(pass_fds=(fd,), env={**os.environ, "FNOS_CONTROL_FD": str(fd)})

    def running(self):
        return self.child is not None and self.child.poll() is None

    def stop(self):
        if self.running():
            self.child.terminate()
            try:
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=1)

    def tick(self):
        self.running()  # Reap an unexpected worker exit even if nobody is watching.
        try:
            packet = self.parent.recv(64)
        except BlockingIOError:
            return
        ident, verb = packet[:16], packet[16:]
        if len(ident) != 16 or verb not in (b"status", b"start", b"stop"):
            return
        try:
            if verb == b"start" and not self.running():
                self.child = launch()
            elif verb == b"stop":
                self.stop()
            result = b"1" if self.running() else b"0"
        except (OSError, ValueError, subprocess.SubprocessError):
            result = b"?"
        try:
            self.parent.send(ident + result)
        except OSError:
            pass  # A restarting API must not take down the gateway.

    def close(self):
        self.parent.close()
        self.api.close()
        self.stop()
