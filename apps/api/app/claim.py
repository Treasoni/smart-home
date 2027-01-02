"""One local installation, one proof of possession, one first administrator."""
import argparse
import base64
import hashlib
from io import BytesIO
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from fastapi import HTTPException
from pydantic import BaseModel

from .database import connect

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEVICE = re.compile(f"[{ALPHABET}]{{16}}")


class CardStatus(BaseModel):
    device_id: str
    issued: bool


def _random(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def _digest(device: str, code: str) -> bytes:
    return hashlib.sha256(f"HOME1:{device}:{code}".encode()).digest()


def _identity(db: sqlite3.Connection) -> sqlite3.Row:
    row = db.execute("SELECT * FROM home_identity WHERE id=1").fetchone()
    if not row or not DEVICE.fullmatch(row["device_id"]):
        raise RuntimeError("中枢身份记录异常，请检查原数据卷")
    return row


def initialize(path: Path) -> bool:
    """Keep the same protection after an environment change. Never reopen a claimed home."""
    marker = path.parent / ".hub-claimed"
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='home_identity'").fetchone()
        required = os.getenv("SMART_HOME_UPDATES") == "1" or os.getenv("SMART_HOME_REQUIRE_CLAIM") == "1"
        if not exists and not marker.exists() and not required:
            return False
        admin = db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1").fetchone()
        if not exists:
            db.execute("""CREATE TABLE home_identity (
                id INTEGER PRIMARY KEY CHECK (id=1),
                device_id TEXT NOT NULL,
                digest BLOB CHECK (length(digest)=32),
                claimed INTEGER NOT NULL CHECK (claimed IN (0,1)),
                failures INTEGER NOT NULL DEFAULT 0,
                window_start INTEGER NOT NULL DEFAULT 0,
                CHECK (claimed=0 OR digest IS NULL)
            )""")
            db.execute("INSERT INTO home_identity (id, device_id, claimed) VALUES (1, ?, ?)",
                       (_random(16), int(bool(admin))))
        record = _identity(db)
        if not admin and (marker.exists() or record["claimed"] or db.execute("SELECT 1 FROM users").fetchone()):
            raise RuntimeError("中枢管理员记录缺失，请检查原数据卷")
        if admin and not record["claimed"]:
            db.execute("UPDATE home_identity SET claimed=1, digest=NULL")
        if admin and not marker.exists():
            marker.touch(mode=0o600, exist_ok=False)
    return True


def mark_claimed(path: Path) -> None:
    # The database transaction is authoritative. A marker written before COMMIT
    # would strand an empty device if SQLite rejects that commit.
    try:
        (path.parent / ".hub-claimed").touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    except OSError:
        # Startup reconstructs this extra loss-of-database guard from the admin.
        logging.getLogger(__name__).warning("管理员已保存，认领标记写入失败，请检查存储")


def status(db: sqlite3.Connection) -> CardStatus:
    row = _identity(db)
    if row["claimed"]:
        raise HTTPException(503, "中枢管理员记录缺失，请检查原数据卷")
    return CardStatus(device_id=row["device_id"], issued=row["digest"] is not None)


def consume(db: sqlite3.Connection, code: str) -> None:
    """Runs under setup's BEGIN IMMEDIATE. Never consume on a failed account write."""
    row = _identity(db)
    if row["claimed"] or row["digest"] is None:
        raise HTTPException(403, "请先从安装端领取本机认领卡")
    now = int(time.time())
    start, failures = row["window_start"], row["failures"]
    if not 0 <= now - start < 60:
        start, failures = now, 0
    if failures >= 5:
        raise HTTPException(429, "尝试次数过多，请一分钟后重试", headers={"Retry-After": str(start + 60 - now)})
    normalized = code.replace("-", "").replace(" ", "")
    normalized = normalized.upper() if normalized.isascii() else ""
    if not secrets.compare_digest(row["digest"], _digest(row["device_id"], normalized)):
        db.execute("UPDATE home_identity SET window_start=?, failures=?", (start, failures + 1))
        db.commit()  # A rejected request must not roll back the rate limit.
        raise HTTPException(403, "认领码不正确或已失效，请核对本机认领卡")
    db.execute("UPDATE home_identity SET claimed=1, digest=NULL, failures=0, window_start=0")


def issue(path: Path, *, replace: bool = False) -> tuple[str, str]:
    """Local operator only. No network endpoint may read or replace an issued card."""
    if not path.is_file():
        raise ValueError("请先启动托管中枢")
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = _identity(db)
        if (row["claimed"] or (path.parent / ".hub-claimed").exists()
                or db.execute("SELECT 1 FROM users").fetchone()):
            raise ValueError("本机已认领，不能再生成认领卡")
        if row["digest"] is not None and not replace:
            raise ValueError("已发卡。如需补发，请使用 replace，旧卡将立即失效")
        if row["digest"] is None and replace:
            raise ValueError("尚未发卡，请使用 issue")
        device, code = row["device_id"], _random(20)
        db.execute("UPDATE home_identity SET digest=?, failures=0, window_start=0", (_digest(device, code),))
        return device, code


def _groups(value: str) -> str:
    return "-".join(value[i:i+4] for i in range(0, len(value), 4))


def print_card(device: str, code: str, *, html: bool) -> None:
    import qrcode
    from qrcode.image.pure import PyPNGImage

    qr = qrcode.QRCode(box_size=8)
    qr.add_data(f"HOME1:{device}:{code}")
    if not html:
        print("Home 认领卡 · 请保密，仅用于首次创建管理员")
        print("设备编号", _groups(device))
        qr.print_ascii()
        print("认领码", _groups(code))
        return
    output = BytesIO()
    qr.make_image(image_factory=PyPNGImage).save(output)
    image = base64.b64encode(output.getvalue()).decode("ascii")
    print(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Home 认领卡</title><style>
body{{margin:2rem auto;padding:0 1rem;font:16px/1.6 system-ui;color:#253b34;text-align:center}}
main{{max-width:24rem;border:1px solid #b6c9ba;border-radius:20px;margin:auto;padding:1rem}}
h1{{font-size:1.35rem}}code{{font:bold clamp(.8rem,4vw,1.13rem) monospace}}
img{{width:15rem;max-width:100%}}p{{font-size:.9rem}}
</style><main><h1>Home · 家庭认领卡</h1>设备编号<br><code>{_groups(device)}</code>
<p>在家庭网络中打开 Home，核对设备编号。<br>在创建管理员页面扫码或输入认领码。</p>
<img alt="仅供 Home 识别的认领码" src="data:image/png;base64,{image}"><br>
<code>{_groups(code)}</code><p>请保密 · 创建管理员后自动失效</p></main></html>""")


def main():
    parser = argparse.ArgumentParser(description="本机生成保密认领卡，输出仅交给持有人")
    parser.add_argument("action", choices=("issue", "replace"))
    parser.add_argument("--html", action="store_true", help="输出独立可打印文件")
    args = parser.parse_args()
    try:
        path = Path(os.environ["SMART_HOME_DB"])
        device, code = issue(path, replace=args.action == "replace")
    except (KeyError, OSError, sqlite3.Error):
        raise SystemExit("请检查托管中枢是否已启动并可写入") from None
    except (RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print_card(device, code, html=args.html)


if __name__ == "__main__":
    main()
