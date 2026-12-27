"""Playwright-only API entry point. Never imported by the deployable application."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter

from app import ha_client
from app.main import app


@dataclass
class Timing:
    start: float = field(default_factory=perf_counter)
    dispatched: float | None = None
    accepted: float | None = None
    writes: int = 0
    reads: int = 0


# Only commands in this request count. HA subscriptions and background refreshes
# are separate tasks. Never record payloads, credentials or device identifiers.
current: ContextVar[Timing | None] = ContextVar("current", default=None)
command = ha_client._command


async def timed_command(ws, number, kind, **params):
    timing = current.get()
    if timing and kind == "call_service":
        timing.writes += 1
        timing.dispatched = perf_counter()
    if timing and kind == "get_states":
        timing.reads += 1
    result = await command(ws, number, kind, **params)
    if timing and kind == "call_service":
        timing.accepted = perf_counter()
    return result


ha_client._command = timed_command


@app.middleware("http")
async def measure_control(request, call_next):
    if request.method != "POST" or not request.url.path.endswith("/control"):
        return await call_next(request)
    timing = Timing()
    token = current.set(timing)
    try:
        response = await call_next(request)
        # Cumulative durations from API ingress. 'accepted' is not confirmation.
        # The caller must also verify the API's confirmed flag after read-back.
        stages = {"dispatch": timing.dispatched, "accepted": timing.accepted, "done": perf_counter()}
        response.headers["Server-Timing"] = ", ".join(
            f"{name};dur={(end - timing.start) * 1000:.3f}"
            for name, end in stages.items() if end is not None
        )
        response.headers["X-Test-HA-Writes"] = str(timing.writes)
        response.headers["X-Test-HA-Reads"] = str(timing.reads)
        return response
    finally:
        current.reset(token)
