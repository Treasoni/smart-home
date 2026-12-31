"""Run the opt-in reverse SSH tunnel without affecting LAN availability."""

import signal
import subprocess
import sys
import time
from pathlib import Path


class RemoteRuntime:
    def __init__(self, template: Path, nginx_command: list[str], *, data=Path("/data/remote"),
                 binding=Path("/run/bridge/public-host"), include=Path("/run/product-public.conf")):
        self.template = template
        self.nginx_command = nginx_command
        self.directory = data
        self.binding = binding
        self.include = include
        self.active = None
        self.tunnel = None
        self.next_connect = 0.0
        sys.path.insert(0, "/srv")

    def tick(self, nginx=None):
        from app.remote_config import RemoteConfig

        try:
            config = RemoteConfig.load(self.directory)
            prefix = config.bound_prefix(self.directory)
            desired = (config, f"{prefix}.{config.domain}") if prefix else None
        except (OSError, ValueError):
            desired = None
        if desired != self.active:
            try:
                self.publish(desired, nginx)
            except (OSError, subprocess.SubprocessError):
                print("公网入口暂时无法加载，将重试。局域网仍可使用。", file=sys.stderr, flush=True)
                return
            previous, self.active = self.active, desired
            if not previous or not desired or previous[0] != desired[0]:
                self.close()
                self.next_connect = 0.0
        if desired and (self.tunnel is None or self.tunnel.poll() is not None) and time.monotonic() >= self.next_connect:
            self.next_connect = time.monotonic() + 5
            try:
                self.tunnel = subprocess.Popen(desired[0].ssh_command(self.directory), user=10001, group=10001,
                                               extra_groups=[], umask=0o077, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                print("公网隧道暂时无法启动，将重试。", file=sys.stderr, flush=True)

    def publish(self, desired, nginx):
        from app.remote_config import replace_file

        contents, host = "", ""
        if desired:
            config, host = desired
            contents = (self.template.read_text(encoding="ascii").replace("${PUBLIC_HOST}", host)
                        .replace("${PUBLIC_TOKEN}", config.gateway_token)
                        .replace("${PUBLIC_WALL}", "include /opt/product/public-wall.conf;"))
        previous = self.include.read_text(encoding="ascii")
        previous_host = self.binding.read_text(encoding="ascii") if self.binding.exists() else ""
        replace_file(self.include, contents)
        try:
            if nginx:
                subprocess.run([*self.nginx_command, "-t", "-q"], check=True, timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            replace_file(self.binding, host + "\n" if host else "", mode=0o644)
            if nginx:
                nginx.send_signal(signal.SIGHUP)
        except (OSError, subprocess.SubprocessError):
            replace_file(self.include, previous)
            replace_file(self.binding, previous_host, mode=0o644)
            raise

    def close(self):
        if self.tunnel is not None and self.tunnel.poll() is None:
            self.tunnel.terminate()
            try:
                self.tunnel.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.tunnel.kill()
                self.tunnel.wait()
        self.tunnel = None
