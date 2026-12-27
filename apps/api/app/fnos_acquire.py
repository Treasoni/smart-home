"""Server-side authorizations for a single file in a single shared library."""
import hashlib
import json
import re
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from itertools import zip_longest
from pathlib import PurePosixPath
from uuid import uuid4

from fastapi import HTTPException

from . import catalog, fnos_drive as drive, fnos_live, fnos_sources as sources, providers
from .transfer_types import Account, Drive, Share, name_key, root_names

DRIVES = ("115", "quark", "baidu")
MOUNTS = "FNOS_MOUNTS"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_saves (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), offer TEXT UNIQUE NOT NULL,
    ticket TEXT UNIQUE NOT NULL, phase TEXT NOT NULL, plan BLOB NOT NULL,
    checks INTEGER NOT NULL DEFAULT 0
);
"""

ERRORS = {
    "auth": "网盘登录已失效，请更新登录凭据",
    "code": "请核对分享提取码",
    "expired": "分享已失效，请更换来源",
    "conflict": "目标目录已有同名文件，请先核对",
    "empty": "分享中没有可识别的视频",
    "limit": "请检查可用空间或换用内容较少的分享",
    "blocked": "网盘要求安全验证，请在网盘官方客户端处理",
    "destination": "无法核对接收目录，请检查文件夹和权限",
    "invalid": "分享文件有变化，请重新读取并核对",
    "network": "网盘连接超时，请检查网络",
}


def message(reason):
    return ERRORS.get(reason, "无法核对网盘返回结果，请稍后重试")


class ExpiredShare(HTTPException):
    def __init__(self):
        super().__init__(422, message("expired"))


class NoMatchingFile(HTTPException):
    def __init__(self):
        super().__init__(422, "没有可单独转存且片名、年份和季集一致的视频，请更换分享或继续查找")


def live(store) -> fnos_live.Config | None:
    raw = store.values.get("FNOS_LIVE")
    return fnos_live.Config.model_validate_json(raw) if raw else None


def scope(config):
    # A token renewal for the same library must not lose the old receipt.
    identity = config.home_url + "\0" + config.library_id
    return "live:" + hashlib.sha256(identity.encode()).hexdigest()


def key(provider):
    return "FNOS_SAVE_" + provider


def profile(store, provider):
    raw = store.values.get(key(provider))
    return json.loads(raw) if raw else {}


def mounted(store):
    """Administrator-declared mounts in this library, never a drive write grant."""
    config = live(store)
    raw = store.values.get(MOUNTS)
    if not config or not raw:
        return set()
    data = json.loads(raw)
    return set(DRIVES).intersection(data["drives"]) if data["scope"] == scope(config) else set()


def mount_change(store, edit):
    config = live(store)
    if not config:
        raise HTTPException(409, "请先接入实际飞牛片库，再登记已挂载的网盘")
    drives = mounted(store)
    if (edit.drive in drives) == edit.enabled:
        return {}
    if edit.enabled:
        drives.add(edit.drive)
    else:
        drives.remove(edit.drive)
    return {MOUNTS: json.dumps({"scope": scope(config), "drives": sorted(drives)}) if drives else ""}


def configured(store):
    return mounted(store) | {provider for provider in DRIVES if profile(store, provider)}


def prioritize(store, candidates):
    """Share the bounded review queue across drives, configured destinations first."""
    groups = {provider: [] for provider in DRIVES}
    other = []
    for item in candidates:
        groups.get(item.key.split(":", 1)[0], other).append(item)
    result = []
    destinations = configured(store)
    for enabled in (True, False):
        choices = [rows for provider, rows in groups.items() if (provider in destinations) == enabled]
        for group in zip_longest(*choices):
            result.extend(item for item in group if item)
    return result + other


def settings(store):
    config = live(store)
    mounts = mounted(store)
    drives = []
    for provider in DRIVES:
        data = profile(store, provider)
        drives.append({"drive": provider, "enabled": bool(data), "mounted": provider in mounts,
                       "destination": data.get("destination", ""),
                       "staging": data.get("staging", "")})
    return {"drives": drives, "tmdb_enabled": bool(store.values.get("FNOS_TOKEN")),
            "live": {"enabled": bool(config), "url": config.url if config else "",
                     "library": config.library_id if config else "", "home": config.home_url if config else ""}}


def drive_change(store, edit):
    if not edit.enabled:
        return {key(edit.drive): ""}
    if not live(store):
        raise HTTPException(409, "请先接入实际飞牛片库，演示模式无需网盘授权")
    previous = profile(store, edit.drive)
    destination = edit.destination.strip()
    staging = edit.staging.strip() if edit.staging is not None else previous.get("staging", "")
    credential = edit.credential.strip()
    if not credential and destination == previous.get("destination") and staging == previous.get("staging", ""):
        return {}
    if not drive.validate(edit.drive, Account(credential, destination)):
        raise HTTPException(422, "请检查网盘登录凭据和非根接收目录，变更目录时请重新填写凭据")
    if staging:
        target, temp = name_key(destination), name_key(staging)
        if (not drive.validate(edit.drive, Account(credential, staging))
                or target == temp or target.startswith(temp + "/") or temp.startswith(target + "/")):
            raise HTTPException(422, "请使用独立的临时目录，不能与接收目录相同或互相包含")
    return {key(edit.drive): json.dumps({"destination": destination, "staging": staging,
                                         "credential": credential, "id": uuid4().hex})}


class Tickets:
    """Opaque, short-lived references. No drive ids or NAS login tokens in browsers."""
    def __init__(self):
        self.entries = OrderedDict()

    def issue(self, binding, value):
        now = time.monotonic()
        while self.entries and (len(self.entries) >= 2048 or next(iter(self.entries.values()))[0] <= now):
            self.entries.popitem(last=False)
        token = uuid4().hex
        self.entries[token] = (now + 300, binding, value)
        return token

    def take(self, ticket, binding):
        item = self.entries.get(ticket)
        if not item or item[0] <= time.monotonic() or item[1] != binding:
            raise HTTPException(409, "确认信息已过期或设置有变化，请重新读取")
        del self.entries[ticket]
        return item[2]


def match(card, file):
    """Use the provider listing, never an index's claimed filename, as write authority."""
    path = file.path or file.name
    if (not card.year or not file.size or not root_names([file.name]) or not path.isprintable()
            or PurePosixPath(path).name != file.name or PurePosixPath(path).suffix.lower() not in sources._VIDEO
            or catalog.EXTRA.search(path)):
        return False
    # The destination keeps the basename, not the parent folder. Require the title
    # in the saved file itself; never confuse S01E13, S02E13 or multi-episode files.
    stem = PurePosixPath(path).stem
    name = re.sub(r"(?i)(?=S\d+E\d+|第\s*\d+\s*[季集])", " ", stem)
    title = catalog._text(card.title)
    if not title or f" {title} " not in f" {catalog._text(name)} ":
        return False
    dates = set(sources._YEAR.findall(path.replace(card.title, "")))
    if dates != {card.year}:
        return False
    episodes = catalog.EPISODE.findall(stem) + catalog.CHINESE_EPISODE.findall(stem)
    if card.kind == "movie":
        return not episodes and not re.search(r"(?i)第\s*\d+\s*[集季]|(?:^|[\W_])(?:EP?|S)\d+", path)
    if (len(episodes) != 1 or re.search(r"(?i)E\d+(?:\s*[-~+&]\s*E?|E)\d+|第\s*\d+[-~至]\d+集", stem)
            or len(re.findall(r"(?i)E\d+|第\s*\d+\s*集", stem)) != 1):
        return False
    return tuple(map(int, episodes[0])) == (card.season, card.episode)


@dataclass(frozen=True, repr=False)
class Plan:
    provider: Drive
    profile_id: str
    file: drive.File
    share: Share
    expires: int
    revision: int

    def encrypt(self, store):
        return store.box.encrypt(json.dumps(asdict(self)).encode())

    def receipt(self, store):
        # A restart needs the destination metadata, never the share or its passcode.
        return replace(self, share=Share(""), file=replace(self.file, id="", path="")).encrypt(store)

    @classmethod
    def read(cls, store, row):
        data = json.loads(store.box.decrypt(row["plan"]))
        data["file"] = drive.File(**data["file"])
        data["share"] = Share(**data["share"])
        return cls(**data)

    @property
    def demo(self):
        return self.profile_id == "demo"

    def account(self, store):
        data = profile(store, self.provider)
        if not self.demo and live(store) and data.get("id") == self.profile_id:
            return Account(data["credential"], data["destination"])
        return None


async def inspect(store, card, candidate, expires):
    provider, share_id = candidate.key.split(":", 1)
    if provider not in DRIVES:
        raise HTTPException(422, "仅支持 115、夸克和百度网盘转存")
    share = Share(share_id, candidate.code)
    revision = store.revision
    if live(store):
        account = profile(store, provider)
        if not account:
            raise HTTPException(409, "请先设置该网盘的接收目录及授权")
        identity = account["id"]
        destination = account["destination"]
        try:
            files = await drive.inspect(provider, share, Account(account["credential"], destination))
        except drive.DriveError as error:
            if error.reason == "expired":
                raise ExpiredShare() from None
            raise HTTPException(422, message(error.reason)) from None
    else:
        identity = "demo"
        destination = "模拟片库 / " + providers.DRIVES[provider][0]
        names = candidate.files or sources.simulated(card).files
        files = [drive.File(str(i), PurePosixPath(path).name, (i + 1) * 1024**3, path)
                 for i, path in enumerate(names)]
    plans = [Plan(provider, identity, file, share, expires, revision) for file in files if match(card, file)]
    if not plans:
        raise NoMatchingFile()
    return destination, plans
