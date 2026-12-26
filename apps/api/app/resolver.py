"""Only contact search providers for a missing title or an explicit request."""
import asyncio
from collections.abc import Callable, Awaitable

from fastapi import APIRouter, Request, Response

from . import providers
from .media_types import Resolution, Selection, Source

router = APIRouter(prefix="/api/cinema", tags=["cinema"])


async def _lookup(provider: Callable[[Selection], Awaitable[Source]], film: Selection, seconds: int) -> Source:
    try:
        async with asyncio.timeout(seconds):
            return await provider(film)
    except Exception:
        # Each adapter is a separate failure domain. Its exception may contain a private URL.
        return Source(status="error")


@router.post("/resolve")
async def resolve(film: Selection, request: Request, response: Response) -> Resolution:
    response.headers["Cache-Control"] = "private, no-store"
    skipped = Source(status="skipped")
    if film.external_only:
        library = skipped
    else:
        library = await _lookup(request.app.state.jellyfin.lookup, film, 7)
        if library.status not in ("empty", "unconfigured"):
            return Resolution(library=library, online=skipped, drives=skipped)

    online, drives = await asyncio.gather(
        _lookup(providers.search_online, film, 8),
        _lookup(providers.search_drives, film, 8),
    )
    request.app.state.transfers.attach(drives, film)
    request.app.state.casting.allow_online(online.items)
    return Resolution(library=library, online=online, drives=drives)
