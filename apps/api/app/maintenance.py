"""Keep a newly started service private until both products pass verification."""
import asyncio
import os
from pathlib import Path

from starlette.responses import JSONResponse

READY = Path("/run/upgrade-gate/ready")


def paused():
    return os.getenv("SMART_HOME_UPDATES") == "1" and not READY.is_file()


class Gate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"} and paused():
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1013})
            if scope["method"] != "GET" or scope["path"] != "/api/health":
                response = JSONResponse({"detail": "系统维护中，请稍后重试"}, 503,
                                        headers={"Retry-After": "5", "Cache-Control": "no-store"})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


def worker(function, *args, name=None):
    async def run():
        if os.getenv("SMART_HOME_UPDATES") != "1":
            return await function(*args)
        while True:
            while paused():
                await asyncio.sleep(0.5)
            job = asyncio.create_task(function(*args))
            try:
                while not paused():
                    done, _ = await asyncio.wait([job], timeout=0.5)
                    if done:
                        return await job
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)

    return asyncio.create_task(run(), name=name)
