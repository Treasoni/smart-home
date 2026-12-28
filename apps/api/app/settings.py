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
