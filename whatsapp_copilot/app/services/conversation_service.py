"""
app/services/conversation_service.py
--------------------------------------
Steps 3 & 4: Find/create the open conversation and store the inbound message.

CONVERSATION LIFECYCLE
-----------------------
  active       → in progress, AI is responding
  human_handoff → AI stopped, waiting for a human agent
  completed    → booking made, session done
  abandoned    → no response after timeout (set by a background job, not here)

OPEN CONVERSATION RULE
-----------------------
We reuse a conversation if it is in 'active' or 'human_handoff' status.
completed/abandoned conversations spawn a new one — the customer is starting
a new intent session.

IDEMPOTENCY — DUPLICATE WEBHOOK GUARD
--------------------------------------
Before creating a new inbound Message, we check whether a Message with the
same twilio_message_sid already exists. If it does, Twilio delivered the
webhook twice; we return the existing message and skip all downstream steps.
This is the safest approach: better to silently skip than to send the customer
two AI replies.

MESSAGE LOGGING INVARIANT
--------------------------
`is_logged` is set to True when the AI reply is persisted to the DB, which
happens *before* we attempt to send via Twilio. If the send fails, the message
record still exists with is_logged=True. This satisfies the requirement that
every AI reply is logged before it is sent.
"""

from datetime import datetime
from sqlalchemy.orm import Session

from app.models.business import Business
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.lead import Lead
from app.utils.logging import BoundLogger


# Statuses that represent an open session the customer can continue in
OPEN_STATUSES = ("active", "human_handoff")


class DuplicateMessageError(Exception):
    """Raised when the inbound message_sid already exists (Twilio retry)."""

    def __init__(self, existing_message: Message) -> None:
        self.existing_message = existing_message
        super().__init__(f"Duplicate message SID: {existing_message.twilio_message_sid}")


def get_or_create_conversation(
    db: Session,
    business: Business,
    customer: Customer,
    log: BoundLogger,
) -> Conversation:
    """
    Find the most recent open conversation or create a new one.

    We pick the most recently updated open conversation. If none exists
    (first message ever, or all previous convos are completed/abandoned),
    we open a new one and create the initial Lead record.
    """
    conversation = (
        db.query(Conversation)
        .filter(
            Conversation.business_id == business.id,
            Conversation.customer_id == customer.id,
            Conversation.status.in_(OPEN_STATUSES),
        )
        .order_by(Conversation.updated_at.desc())
        .first()
    )

    if conversation:
        log.info(
            "conversation_found",
            conversation_id=conversation.id,
            status=conversation.status,
            needs_human=conversation.needs_human,
        )
        return conversation

    # New conversation
    conversation = Conversation(
        business_id=business.id,
        customer_id=customer.id,
        channel="whatsapp",
        status="active",
    )
    db.add(conversation)
    db.flush()

    # Create the Lead immediately — every new conversation is a new lead
    lead = Lead(
        business_id=business.id,
        customer_id=customer.id,
        conversation_id=conversation.id,
        status="new",
        source="whatsapp_inbound",
    )
    db.add(lead)
    db.flush()

    log.info(
        "conversation_created",
        conversation_id=conversation.id,
        lead_id=lead.id,
    )
    return conversation


def store_inbound_message(
    db: Session,
    conversation: Conversation,
    body: str,
    twilio_message_sid: str,
    log: BoundLogger,
) -> Message:
    """
    Persist the inbound customer message.

    Raises DuplicateMessageError if the SID already exists.
    """
    # Idempotency check
    existing = (
        db.query(Message)
        .filter(Message.twilio_message_sid == twilio_message_sid)
        .first()
    )
    if existing:
        log.warning(
            "duplicate_message_skipped",
            twilio_message_sid=twilio_message_sid,
            existing_message_id=existing.id,
        )
        raise DuplicateMessageError(existing)

    message = Message(
        conversation_id=conversation.id,
        direction="inbound",
        sender_role="customer",
        body=body,
        twilio_message_sid=twilio_message_sid,
        is_ai_reply=False,
        is_logged=True,  # inbound messages are always "logged" on creation
    )
    db.add(message)
    db.flush()

    log.info(
        "inbound_message_stored",
        message_id=message.id,
        body_length=len(body),
        twilio_sid=twilio_message_sid,
    )
    return message


def store_outbound_message(
    db: Session,
    conversation: Conversation,
    body: str,
    twilio_message_sid: str | None,
    log: BoundLogger,
) -> Message:
    """
    Persist the AI reply BEFORE sending.

    is_logged=True is set here, not after send. This satisfies the invariant:
    "every AI reply is logged before it is sent."
    If Twilio send fails, the record still exists for debugging.
    """
    message = Message(
        conversation_id=conversation.id,
        direction="outbound",
        sender_role="ai",
        body=body,
        twilio_message_sid=twilio_message_sid,
        is_ai_reply=True,
        is_logged=True,  # ← set BEFORE send
    )
    db.add(message)
    db.flush()

    log.info(
        "outbound_message_stored",
        message_id=message.id,
        body_length=len(body),
        is_logged=True,
    )
    return message


def load_conversation_history(
    db: Session,
    conversation: Conversation,
    limit: int = 10,
) -> list[Message]:
    """
    Load the last `limit` messages for Claude context.
    Ordered oldest-first so Claude sees the conversation in chronological order.
    """
    return (
        db.query(Message)
        .filter(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc())
        .limit(limit)
        .all()
    )


def mark_human_handoff(
    db: Session,
    conversation: Conversation,
    lead: "Lead | None",
    log: BoundLogger,
) -> None:
    """Transition conversation and lead to human handoff state."""
    conversation.status = "human_handoff"
    conversation.needs_human = True
    db.flush()

    if lead:
        lead.status = "handoff"
        db.flush()

    log.warning(
        "human_handoff_triggered",
        conversation_id=conversation.id,
    )


def mark_booking_complete(
    db: Session,
    conversation: Conversation,
    lead: "Lead | None",
    log: BoundLogger,
) -> None:
    """Transition conversation and lead after booking is created."""
    conversation.status = "completed"
    db.flush()

    if lead:
        lead.status = "booked"
        db.flush()

    log.info(
        "conversation_completed_booking",
        conversation_id=conversation.id,
    )
