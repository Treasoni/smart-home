"""Internal authorization subrequest for the optional cinema-only listener."""
import os
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.security import HTTPBasic

router = APIRouter(include_in_schema=False)
_basic = HTTPBasic(realm="Smart Home Cinema", auto_error=False)
_headers = {"Cache-Control": "private, no-store"}


@router.get("/internal/cinema-access")
async def cinema_access(request: Request) -> Response:
    password = os.getenv("CINEMA_LAN_PASSWORD", "")
    if len(password) < 12 or not password.isascii() or not password.isprintable() or not password.strip():
        return Response(status_code=403, headers=_headers)

    try:
        credentials = await _basic(request)
    except HTTPException:
        credentials = None
    if credentials and len(request.headers.getlist("authorization")) == 1:
        user_ok = secrets.compare_digest(credentials.username, "cinema")
        password_ok = secrets.compare_digest(credentials.password, password)
        if user_ok and password_ok:
            return Response(status_code=204, headers=_headers)
    return Response(status_code=401, headers={**_headers, **_basic.make_authenticate_headers()})
