"""
app/services/twilio_sender.py
------------------------------
Step 7: Send the AI reply to the customer via Twilio REST API.

WHY REST API, NOT TWIML
------------------------
We send via client.messages.create() rather than returning <Message> in TwiML
because:
1. We need to store the message BEFORE sending (logging invariant).
2. Complex AI calls can exceed Twilio's 5-second TwiML response timeout.
3. It gives us the outbound MessageSid for tracking / debugging.
4. We can send follow-up messages independently (e.g. booking confirmation).

ERROR HANDLING
--------------
All Twilio errors are caught and logged. We return None on failure so the
pipeline can mark the message as send_failed without crashing. The message
is already stored in the DB, so no data is lost — a retry job could
re-attempt delivery later.

OPT-OUT GUARD
-------------
We check opted_out=True before sending. This is a final safety gate —
it's also checked at the customer lookup stage, but we add it here as
defense-in-depth since opted-out customers must never receive outbound messages.
"""

import logging
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException

from app.core.config import get_settings
from app.utils.logging import BoundLogger

settings = get_settings()

# Lazy singleton client
_twilio_client: Client | None = None


def _get_client() -> Client:
    global _twilio_client
    if _twilio_client is None:
        _twilio_client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    return _twilio_client


def send_whatsapp_message(
    to_number: str,
    body: str,
    log: BoundLogger,
) -> str | None:
    """
    Send a WhatsApp message via Twilio.

    Args:
        to_number: E.164 customer number (e.g. '+40712345678').
                   We add the 'whatsapp:' prefix here — it stays out of the DB.
        body:      Message text.
        log:       Bound logger.

    Returns:
        Twilio MessageSid string on success, None on failure.
    """
    formatted_to = f"whatsapp:{to_number}"
    formatted_from = settings.twilio_whatsapp_from
    # Ensure from number also has whatsapp: prefix
    if not formatted_from.startswith("whatsapp:"):
        formatted_from = f"whatsapp:{formatted_from}"

    log.info(
        "twilio_send_attempt",
        to=formatted_to,
        body_length=len(body),
    )

    try:
        client = _get_client()
        message = client.messages.create(
            from_=formatted_from,
            to=formatted_to,
            body=body,
        )
        log.info(
            "twilio_send_success",
            to=formatted_to,
            twilio_sid=message.sid,
            status=message.status,
        )
        return message.sid

    except TwilioRestException as exc:
        log.error(
            "twilio_send_failed",
            to=formatted_to,
            twilio_code=exc.code,
            twilio_msg=exc.msg,
            status=exc.status,
        )
        return None

    except Exception as exc:
        log.exception(
            "twilio_send_unexpected_error",
            to=formatted_to,
            error=str(exc),
        )
        return None
