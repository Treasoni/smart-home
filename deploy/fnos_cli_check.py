"""Local, opt-in fnOS Baidu application status check. See fnos-cli.md."""
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def command(args):
    # Avoid argument parsers that echo rejected arguments, including accidental secrets.
    if len(args) != 6 or set(args[::2]) != {"--cli", "--profile", "--origin"}:
        raise ValueError
    options = dict(zip(args[::2], args[1::2]))
    profile = options["--profile"]
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", profile):
        raise ValueError
    match = re.fullmatch(r"https://([A-Za-z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::([1-9][0-9]{0,4}))?/?",
                         options["--origin"])
    if not match:
        raise ValueError
    host, port = match[1], match[2] or "443"
    if int(port) > 65535 or len(host) > 253:
        raise ValueError
    if host.startswith("["):
        host = str(ipaddress.IPv6Address(host[1:-1]))
    elif re.fullmatch(r"[0-9.]+", host):
        ipaddress.IPv4Address(host)
    elif not all(re.fullmatch("[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
                 for part in host.split(".")):
        raise ValueError

    # Skill and npm launchers may install a runtime even for --version.
    binary = Path(options["--cli"])
    if (not binary.is_absolute() or binary.name != "fnos-cli" or binary.is_symlink()
            or not binary.is_file() or not os.access(binary, os.X_OK)):
        raise ValueError
    with binary.open("rb") as source:
        if source.read(4) not in (b"\x7fELF", b"\xcf\xfa\xed\xfe"):
            raise ValueError
    return [str(binary), "--profile", profile, "--host", host, "--port", port,
            "--scheme", "https", "baidu-netdisk", "status"]


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def invalid_number(_):
    raise ValueError


def authorized(raw):
    if len(raw) > 65536:
        raise ValueError
    reply = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number)
    if not isinstance(reply, dict):
        raise ValueError
    data = reply.get("data", reply)
    for obj in (reply, data):
        if (not isinstance(obj, dict) or obj.get("result", "succ") != "succ"
                or obj.get("ok", True) is not True or obj.get("success", True) is not True
                or obj.get("error") or obj.get("errmsg") or obj.get("status", 200) not in (200, "ok", "succ")):
            raise ValueError
        for key in ("code", "errno"):
            if key in obj and (type(obj[key]) is not int or obj[key] != 0):
                raise ValueError
    if data is not reply and "authorized" in reply:
        raise ValueError
    state = data.get("authorized")
    if type(state) is not bool:
        raise ValueError
    return state


def report(status, advice, code):
    print(json.dumps({"status": status, "advice": advice}, ensure_ascii=False))
    return code


def main(args):
    try:
        cmd = command(args)
    except (ValueError, OSError):
        return report("unknown", "请核对原生 CLI 路径、授权配置名称和原 HTTPS 地址。", 2)
    # Keep the profile's storage context, never inherit a target or a TLS override.
    keys = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS", "FNOS_CLI_CONFIG_DIR")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env["TRIM_CLI_DISTRIBUTION"] = "fnos"
    try:
        reply = subprocess.run(cmd, shell=False, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return report("unknown", "请检查运行环境和网络连接。", 2)
    if reply.returncode != 0:
        return report("unknown", "请核对飞牛授权范围、网关代理和百度网盘应用状态。", 2)
    try:
        ready = authorized(reply.stdout)
    except (ValueError, RecursionError):
        return report("unknown", "无法确认授权，请核对 CLI 版本和返回格式。", 2)
    if ready:
        return report("authorized", "百度网盘应用已授权，请单独核对飞牛影视的监控目录。", 0)
    return report("unavailable", "请在飞牛的百度网盘应用中检查账号授权。", 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
