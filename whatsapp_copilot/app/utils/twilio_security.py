"""
app/utils/twilio_security.py
-----------------------------
Validates the X-Twilio-Signature header on every inbound webhook request.

WHY THIS MATTERS
----------------
Without signature validation, anyone who discovers your webhook URL can
POST arbitrary messages and impersonate real customers. Twilio signs every
request it sends using your auth token and HMAC-SHA1 over the full URL +
sorted POST params. We must verify this before processing any payload.

HOW TWILIO SIGNS REQUESTS
--------------------------
1. Take the full URL (including query string).
2. Sort all POST params alphabetically by key.
3. Append each key+value pair to the URL string.
4. Compute HMAC-SHA1 of that string using your auth token as the key.
5. Base64-encode the result.
6. That becomes the X-Twilio-Signature header value.

VALIDATION IN DEV
-----------------
Set TWILIO_SKIP_SIGNATURE_VALIDATION=true in .env to bypass during local
testing (ngrok changes URLs constantly). Never set this in production.

Reference: https://www.twilio.com/docs/usage/webhooks/webhooks-security
"""

import hmac
import hashlib
import base64
import logging
from urllib.parse import urlparse

from fastapi import Request, HTTPException, status
from twilio.request_validator import RequestValidator

from app.core.config import get_settings

log = logging.getLogger("copilot.security")


async def validate_twilio_signature(request: Request) -> None:
    """
    FastAPI dependency — raises HTTP 403 if the signature is invalid.

    Usage in route:
        @router.post("/whatsapp", dependencies=[Depends(validate_twilio_signature)])
    """
    settings = get_settings()

    if settings.twilio_skip_signature_validation:
        log.warning("twilio_signature_validation=SKIPPED (dev mode only)")
        return

    signature = request.headers.get("X-Twilio-Signature", "")
    if not signature:
        log.warning("missing_twilio_signature", url=str(request.url))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing X-Twilio-Signature header",
        )

    # Reconstruct the URL exactly as Twilio sees it.
    # In production behind a proxy (nginx, AWS ALB), you MUST set the
    # WEBHOOK_BASE_URL env var to your public HTTPS URL, otherwise the
    # scheme/host will be wrong and validation will always fail.
    base_url = settings.webhook_base_url.rstrip("/")
    path = request.url.path
    full_url = f"{base_url}{path}"

    # Parse the form body (Twilio sends application/x-www-form-urlencoded)
    try:
        form_data = await request.form()
        params = dict(form_data)
    except Exception as exc:
        log.error("form_parse_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not parse request body",
        ) from exc

    validator = RequestValidator(settings.twilio_auth_token)
    is_valid = validator.validate(full_url, params, signature)

    if not is_valid:
        log.warning(
            "invalid_twilio_signature",
            url=full_url,
            signature_present=bool(signature),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Twilio signature",
        )

    log.info("twilio_signature_valid", url=full_url)
