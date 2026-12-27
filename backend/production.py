"""Single-process entry point for the web client, commerce and MCP."""

import logging
import os

import uvicorn

from backend.catalogue.database import settings
from backend.commerce.gateway import commerce
from backend.genie.site import app


@commerce.get("/healthz", include_in_schema=False)
async def health():
    """Liveness only. Do not wake the database or invoke the model."""
    return {"status": "ok"}


def main():
    settings("catalogue_reader")
    settings("commerce_api")
    if not os.environ.get("GROQ_API_KEY", "").strip():
        raise RuntimeError("Missing GROQ_API_KEY")
    metrics = logging.getLogger("backend.genie.planner")
    metrics.setLevel(logging.INFO)
    if not metrics.handlers:
        metrics.addHandler(logging.StreamHandler())
    metrics.propagate = False
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "10000")),
        workers=1,
        access_log=False,
        proxy_headers=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
