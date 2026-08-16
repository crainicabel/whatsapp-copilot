"""
app/api/routes/webhook.py
--------------------------
POST /webhooks/twilio/whatsapp

This is the single entry point for all inbound WhatsApp messages from Twilio.

PIPELINE (9 steps):
  1.  Parse & validate inbound payload
  2.  Verify Twilio signature (security)
  3.  Identify business by To number
  4.  Find or create customer by From number
  5.  Find or create open conversation
  6.  Store inbound message (with idempotency check)
  7.  Check if conversation needs human — skip AI if so
  8.  Load conversation history → call Claude
  9.  Store AI reply (BEFORE sending — logging invariant)
  10. Send reply via Twilio REST API
  11. Persist AIEvent for debugging
  12. Create Booking if Claude signals booking_ready
  13. Transition conversation/lead status
  14. Commit everything and return 200 TwiML

ERROR CONTRACT:
  We ALWAYS return HTTP 200 to Twilio. Non-200 responses trigger Twilio retries.
  All internal errors are caught, logged, and handled gracefully:
    - Business not found   → log + return empty TwiML
    - Customer opted out   → log + return empty TwiML (legal requirement)
    - Duplicate message    → log + return empty TwiML (idempotency)
    - AI failure           → send fallback canned reply
    - Twilio send failure  → log, message stays in DB for retry
  The outer try/except is a last-resort safety net — it should never be
  reached if individual steps handle their own errors correctly.

DB TRANSACTION:
  A single session wraps the entire pipeline. We call db.commit() once,
  at the very end, after all DB writes and the Twilio send. This means:
    - All or nothing: if any step throws an unhandled exception, nothing
      is committed and the DB stays clean.
    - The Twilio send happens inside the transaction window intentionally:
      if the send succeeds but db.commit() fails, the message SID on the
      outbound Message row won't be persisted — but the message body
      already exists (set before send), so it's recoverable.
"""

import logging
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session
from typing import Optional

from app.db.session import get_db
from app.utils.logging import get_logger
from app.utils.twiml import twiml_response
from app.utils.twilio_security import validate_twilio_signature
from app.schemas.webhook import TwilioInboundPayload

from app.services.business_service import (
    get_business_by_number,
    BusinessNotFoundError,
)
from app.services.customer_service import (
    get_or_create_customer,
    CustomerOptedOutError,
)
from app.services.conversation_service import (
    get_or_create_conversation,
    store_inbound_message,
    store_outbound_message,
    load_conversation_history,
    mark_human_handoff,
    mark_booking_complete,
    DuplicateMessageError,
)
from app.services.ai_service import (
    generate_reply,
    persist_ai_event,
    build_system_prompt_hash,
    build_prompt_messages,
)
from app.services.twilio_sender import send_whatsapp_message
from app.services.booking_service import create_booking
from app.services.calendar_service import get_available_slots
from app.core.config import get_settings

settings = get_settings()
router = APIRouter()


@router.post(
    "/twilio/whatsapp",
    summary="Twilio inbound WhatsApp webhook",
    description="Receives inbound WhatsApp messages from Twilio, runs the AI pipeline, and sends a reply.",
    status_code=200,
    dependencies=[Depends(validate_twilio_signature)],
)
async def whatsapp_webhook(
    request: Request,
    db: Session = Depends(get_db),
    # Twilio sends form-encoded fields — declare each explicitly
    MessageSid: str = Form(...),
    From: str = Form(...),
    To: str = Form(...),
    Body: str = Form(default=""),
    ProfileName: Optional[str] = Form(default=None),
    NumMedia: Optional[str] = Form(default="0"),
    AccountSid: Optional[str] = Form(default=None),
) -> Response:
    """
    Main webhook handler. See module docstring for full pipeline description.
    """

    # ── Step 1: Parse & normalize payload ────────────────────────────────────
    try:
        payload = TwilioInboundPayload(
            MessageSid=MessageSid,
            From=From,
            To=To,
            Body=Body,
            ProfileName=ProfileName,
            NumMedia=int(NumMedia or 0),
            AccountSid=AccountSid,
        )
    except Exception as exc:
        # Malformed payload — log and return 200 to prevent Twilio retries
        logging.getLogger("copilot.webhook").error(
            f"payload_parse_failed | error={exc} | From={From} | To={To}"
        )
        return twiml_response()

    # Create a bound logger that carries message_sid on every line
    log = get_logger(
        "webhook",
        message_sid=payload.message_sid,
        from_number=payload.from_number,
        to_number=payload.to_number,
    )

    log.info(
        "webhook_received",
        body_length=len(payload.body),
        has_media=payload.num_media > 0,
        profile_name=payload.profile_name,
    )

    try:
        return await _run_pipeline(db, payload, log)
    except Exception as exc:
        # Last-resort safety net — should never be reached
        log.exception("pipeline_unhandled_error", error=str(exc))
        db.rollback()
        return twiml_response()


async def _run_pipeline(
    db: Session,
    payload: TwilioInboundPayload,
    log,
) -> Response:
    """
    The full 13-step pipeline. Isolated for testability and clean exception scoping.
    """

    # ── Step 2 (already done): Signature validation via Depends ──────────────

    # ── Step 3: Identify business ─────────────────────────────────────────────
    try:
        business = get_business_by_number(db, payload.to_number, log)
    except BusinessNotFoundError as exc:
        log.error("business_not_found", to_number=payload.to_number, error=str(exc))
        return twiml_response()  # Can't proceed without a business

    # Bind business context to all subsequent log lines
    log = log.bind(business_id=business.id, business_name=business.name)

    # ── Step 4: Find or create customer ──────────────────────────────────────
    try:
        customer = get_or_create_customer(
            db=db,
            business=business,
            whatsapp_number=payload.from_number,
            profile_name=payload.profile_name,
            log=log,
        )
    except CustomerOptedOutError:
        # Customer sent STOP — we must not reply (legal requirement)
        return twiml_response()

    log = log.bind(customer_id=customer.id)

    # ── Step 5: Find or create conversation ───────────────────────────────────
    conversation = get_or_create_conversation(
        db=db,
        business=business,
        customer=customer,
        log=log,
    )
    log = log.bind(conversation_id=conversation.id)

    # ── Step 6: Store inbound message (idempotency guard) ─────────────────────
    try:
        inbound_msg = store_inbound_message(
            db=db,
            conversation=conversation,
            body=payload.body,
            twilio_message_sid=payload.message_sid,
            log=log,
        )
    except DuplicateMessageError as exc:
        # Twilio delivered this message twice — already processed
        log.warning("duplicate_webhook_ignored", existing_id=exc.existing_message.id)
        return twiml_response()

    # ── Step 7: Skip AI if conversation needs human handoff ──────────────────
    if conversation.needs_human or conversation.status == "human_handoff":
        log.info(
            "ai_skipped_human_handoff",
            conversation_status=conversation.status,
            needs_human=conversation.needs_human,
        )
        db.commit()
        return twiml_response()

    # ── Step 8: Skip AI if AI is disabled for this business ──────────────────
    if not business.ai_enabled:
        log.info("ai_disabled_for_business")
        db.commit()
        return twiml_response()

    # ── Step 8: Load history + generate AI reply ──────────────────────────────
    history = load_conversation_history(
        db=db,
        conversation=conversation,
        limit=settings.claude_context_window,
    )

    available_slots = get_available_slots(business)

    ai_result = generate_reply(
        db=db,
        business=business,
        conversation=conversation,
        history=history,
        available_slots=available_slots,
        log=log,
    )

    log.info(
        "ai_reply_generated",
        booking_ready=ai_result.booking_ready,
        human_handoff=ai_result.human_handoff,
        is_fallback=ai_result.is_fallback,
        reply_preview=ai_result.reply[:60],
    )

    # ── Step 9: Store AI reply BEFORE sending (logging invariant) ────────────
    outbound_msg = store_outbound_message(
        db=db,
        conversation=conversation,
        body=ai_result.reply,
        twilio_message_sid=None,  # SID not yet known — updated after send
        log=log,
    )

    # ── Step 10: Send reply via Twilio REST API ───────────────────────────────
    sent_sid = send_whatsapp_message(
        to_number=payload.from_number,
        body=ai_result.reply,
        log=log,
    )

    # Update the outbound message with the Twilio SID we now have
    if sent_sid:
        outbound_msg.twilio_message_sid = sent_sid
        db.flush()

    reply_sent = sent_sid is not None
    log.info(
        "reply_send_result",
        reply_sent=reply_sent,
        twilio_sid=sent_sid,
    )

    # ── Step 11: Persist AIEvent (debug audit trail) ───────────────────────────
    prompt_messages = build_prompt_messages(history)
    system_prompt_hash = build_system_prompt_hash(business, available_slots)

    ai_event = persist_ai_event(
        db=db,
        business=business,
        conversation=conversation,
        result=ai_result,
        message_id=outbound_msg.id,
        prompt_messages=prompt_messages,
        system_prompt_hash=system_prompt_hash,
        log=log,
    )

    # ── Step 12: Create booking if AI collected all required info ─────────────
    booking_created = False
    if ai_result.booking_ready and ai_result.booking_data:
        booking = create_booking(
            db=db,
            business=business,
            customer=customer,
            conversation=conversation,
            booking_data=ai_result.booking_data,
            log=log,
        )
        if booking:
            booking_created = True
            mark_booking_complete(
                db=db,
                conversation=conversation,
                lead=conversation.lead,
                log=log,
            )

    # ── Step 13: Handle human handoff transition ───────────────────────────────
    if ai_result.human_handoff and not booking_created:
        mark_human_handoff(
            db=db,
            conversation=conversation,
            lead=conversation.lead,
            log=log,
        )

    # ── Commit all changes in a single transaction ────────────────────────────
    db.commit()

    log.info(
        "webhook_pipeline_complete",
        reply_sent=reply_sent,
        booking_created=booking_created,
        human_handoff=ai_result.human_handoff,
        ai_event_id=ai_event.id,
    )

    # Step 9 (Twilio): Return 200 with empty TwiML
    # We already sent the reply via REST — TwiML Message would cause a duplicate
    return twiml_response()
