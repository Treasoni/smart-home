"""SSDP sidecar. Only the private Unix socket receives requests from the API."""
import os

from fastapi import FastAPI, HTTPException

from . import dlna

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.post("/discover")
async def scan() -> list[dlna.Renderer]:
    interface = os.getenv("CINEMA_LAN_IP", "").strip()
    if not interface:
        raise HTTPException(503)
    try:
        return await dlna.discover(interface, [])
    except (dlna.DLNAError, OSError):
        raise HTTPException(503) from None
