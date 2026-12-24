"""Serve the Genie browser client alongside authenticated chat and MCP."""

from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

from backend.commerce.gateway import commerce
from backend.genie.web import app

__all__ = ["app"]

_ROOT = Path(__file__).resolve().parents[2] / "frontend"
_TYPES = {
    "app.js": "text/javascript",
    "style.css": "text/css",
    "bowl.svg": "image/svg+xml",
}
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


@commerce.get("/", include_in_schema=False)
async def home():
    return FileResponse(_ROOT / "index.html", media_type="text/html", headers=_HEADERS)


@commerce.get("/ui/{filename}", include_in_schema=False)
async def asset(filename: str):
    if filename not in _TYPES:
        raise HTTPException(404)
    return FileResponse(_ROOT / filename, media_type=_TYPES[filename], headers=_HEADERS)
