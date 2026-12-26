"""Per-request overrides for the existing environment-based cinema adapters."""
import os
from contextlib import contextmanager
from contextvars import ContextVar

_active: ContextVar[dict[str, str]] = ContextVar("cinema_settings", default={})


def setting(name: str) -> str:
    values = _active.get()
    return values[name] if name in values else os.getenv(name, "")


@contextmanager
def using(values: dict[str, str]):
    token = _active.set(values)
    try:
        yield
    finally:
        _active.reset(token)


SERVICES = {
    "jellyfin": ("JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_USER_ID"),
    "tmdb": ("TMDB_READ_TOKEN",),
    "tvbox": ("TVBOX_API_URL",),
    "pansou": ("PANSOU_URL", "PANSOU_TOKEN"),
    "webdav": ("CINEMA_DAV_URL", "CINEMA_DAV_USER", "CINEMA_DAV_PASSWORD",
               "PAN115_DAV_PATH", "QUARK_DAV_PATH", "BAIDU_DAV_PATH"),
    "lan": ("CINEMA_LAN_PASSWORD", "CINEMA_LAN_IP"),
    "pan115": ("PAN115_COOKIE", "PAN115_FOLDER_ID", "PAN115_PROFILE"),
    "quark": ("QUARK_COOKIE", "QUARK_FOLDER_ID", "QUARK_PROFILE"),
    "baidu": ("BAIDU_COOKIE", "BAIDU_FOLDER_PATH", "BAIDU_PROFILE"),
}
PRIVATE = {"JELLYFIN_API_KEY", "TMDB_READ_TOKEN", "TVBOX_API_URL", "PANSOU_TOKEN",
           "CINEMA_DAV_PASSWORD", "CINEMA_LAN_PASSWORD", "PAN115_COOKIE", "QUARK_COOKIE", "BAIDU_COOKIE"}
