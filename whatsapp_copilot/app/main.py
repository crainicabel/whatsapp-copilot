"""
app/main.py
-----------
FastAPI application factory.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes.webhook import router as webhook_router
from app.core.config import get_settings

settings = get_settings()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.getLogger("copilot.app").info(
        f"startup | env={settings.app_env} | sig_validation={'OFF (dev)' if settings.twilio_skip_signature_validation else 'ON'}"
    )
    yield
    logging.getLogger("copilot.app").info("shutdown")


app = FastAPI(
    title="WhatsApp AI Copilot",
    description="AI-powered WhatsApp Sales & Booking assistant for Romanian small businesses",
    version="1.0.0",
    lifespan=lifespan,
)

# ── Routes ────────────────────────────────────────────────────────────────────
app.include_router(webhook_router, prefix="/webhooks", tags=["webhooks"])


@app.get("/health", tags=["ops"])
def health() -> dict:
    return {"status": "ok", "env": settings.app_env}


# ── Global exception handler ─────────────────────────────────────────────────
# This catches anything that escapes the route-level try/except.
# In normal operation this should never fire.
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.getLogger("copilot.app").exception(
        f"unhandled_exception | path={request.url.path} | error={exc}"
    )
    # Return 200 for Twilio paths to prevent retries
    if request.url.path.startswith("/webhooks/twilio"):
        from app.utils.twiml import twiml_response
        return twiml_response()
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
