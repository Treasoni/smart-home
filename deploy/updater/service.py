"""Local-only control plane. The public hub never receives Docker access."""
import base64
import fcntl
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socket
from socketserver import UnixStreamServer
import stat
import sys
import time

from . import bundled_ha, channel
from .engine import Engine
from .manager import BUSY, Conflict, Manager, diagnose, encode

SOCKET = Path("/socket/service.sock")
STATE = Path("/state")
INTERVAL = 6 * 3600


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def respond(self, code, value):
        data = encode(value)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/status":
            return self.respond(404, {"detail": "未知操作"})
        self.respond(200, self.server.manager.status())

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if (not 0 <= length <= 128 or self.headers.get("Transfer-Encoding")
                    or len(self.headers.get_all("Content-Length", [])) > 1):
                raise ValueError()
            version = None
            if self.path == "/apply":
                data = channel.parse(self.rfile.read(length))
                if set(data) != {"version"}:
                    raise ValueError()
                version = data["version"]
                channel.version_tuple(version)
            elif self.path != "/check" or length:
                raise ValueError()
            result = self.server.manager.request(version)
        except ValueError:
            return self.respond(400, {"detail": "操作或版本无效"})
        except Conflict as e:
            return self.respond(409, {"detail": str(e)})
        except Exception:
            return self.respond(503, {"detail": "升级服务暂时不可用"})
        self.respond(202, result)


class Control(UnixStreamServer):
    def handle_error(self, request, client_address):
        # A disconnected browser never cancels a transaction. Don't echo headers or input.
        pass


def serve(manager):
    path = SOCKET
    path.parent.chmod(0o755)
    if os.path.lexists(path):
        if not stat.S_ISSOCK(path.lstat().st_mode):
            raise RuntimeError("通信卷异常")
        path.unlink()
    with Control(str(path), Handler) as server:
        server.manager = manager
        os.chown(path, 10001, 10001)
        path.chmod(0o660)
        server.timeout = 1
        next_check = float("inf") if manager.engine.offline else 0
        while True:
            # A worker can fail to persist even the error state, e.g. on a full
            # disk. Exit so recovery reads the last durable record under flock.
            with manager.lock:
                if manager.state["phase"] in BUSY and not (manager.thread and manager.thread.is_alive()):
                    raise RuntimeError("升级任务中断")
            if time.monotonic() >= next_check:
                if manager.status()["phase"] != "attention":
                    manager.request(automatic=True)
                next_check = time.monotonic() + INTERVAL
            server.handle_request()


def diagnostic():
    # Available via local Docker admin even when neither application starts.
    try:
        state = json.loads((STATE / "installation.json").read_bytes())
        report = {k: state.get(k) for k in ("phase", "taskId", "checkedAt", "downtime", "backupBytes")}
        report["version"] = (state.get("active") or {}).get("release", {}).get("version")
        print(json.dumps(report, ensure_ascii=False))
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(2)
            probe.connect(str(SOCKET))
            probe.sendall(b"GET /status HTTP/1.0\r\n\r\n")
            if b" 200 " not in probe.recv(128):
                return 1
        return int(report["phase"] == "attention")
    except (OSError, ValueError):
        print("升级服务尚未就绪，请检查 Docker 权限、数据卷和安装日志。")
        return 1


def main():
    if sys.argv[1:] == ["status"]:
        raise SystemExit(diagnostic())
    os.umask(0o077)
    try:
        with (STATE / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            engine = Engine(os.environ["PROJECT"], os.environ["REPOSITORY"])
            manager = Manager(engine, os.environ["PUBLIC_KEY"], base64.b64decode(
                os.environ["INITIAL_RELEASE"], validate=True))
            if "OFFLINE_BUNDLE" in os.environ:
                engine.offline = channel.verify_offline(
                    os.environ["OFFLINE_BUNDLE"], manager.initial, manager.public_key)
            try:
                engine.controls()
            except Exception:
                raise SystemExit("无法访问本机 Docker 或升级卷。请检查本机套接字权限和安装包挂载。") from None
            engine.ha_mode = bundled_ha.selected_mode(engine.offline)
            manager.startup()
            if engine.ha_mode == "bundled" and manager.state["phase"] != "attention":
                bundled_ha.operate(engine, STATE, "start")
            print("升级服务已启动，系统状态", manager.status()["phase"], flush=True)
            serve(manager)
    except Exception:
        diagnose("启动失败")
        raise SystemExit("升级服务未能启动。请检查签名、网络、端口、原数据卷及本机 Docker 权限。") from None


if __name__ == "__main__":
    main()
