"""Internal authorization subrequest for the optional cinema-only listener."""
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.security import HTTPBasic

from .settings import setting

router = APIRouter(include_in_schema=False)
_basic = HTTPBasic(realm="Smart Home Cinema", auto_error=False)
_headers = {"Cache-Control": "private, no-store"}


def enabled() -> bool:
    password = setting("CINEMA_LAN_PASSWORD")
    return len(password) >= 12 and password.isascii() and password.isprintable() and bool(password.strip())


@router.get("/internal/cinema-access")
async def cinema_access(request: Request) -> Response:
    if not enabled():
        return Response(status_code=403, headers=_headers)

    try:
        credentials = await _basic(request)
    except HTTPException:
        credentials = None
    if credentials and len(request.headers.getlist("authorization")) == 1:
        user_ok = secrets.compare_digest(credentials.username, "cinema")
        password_ok = secrets.compare_digest(credentials.password, setting("CINEMA_LAN_PASSWORD"))
        if user_ok and password_ok:
            return Response(status_code=204, headers=_headers)
    return Response(status_code=401, headers={**_headers, **_basic.make_authenticate_headers()})
