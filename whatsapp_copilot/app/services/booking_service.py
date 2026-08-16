"""
app/services/booking_service.py
---------------------------------
Creates a Booking record when Claude signals booking_ready=True.

DATETIME PARSING
----------------
Claude returns datetime_str as "YYYY-MM-DD HH:MM". We parse this with
strptime. If parsing fails (Claude hallucinated an invalid date), we log
the error and return None — the conversation continues so the customer
can provide the date again. We never crash the pipeline on a bad date.

SERVICE RESOLUTION
------------------
We try to match the booking's service name to a BusinessService record
using a case-insensitive LIKE query. We store both service_id (FK, nullable)
and service_name_snapshot (denormalized, immutable). Even if the FK later
becomes null (service deleted), the booking record remains self-describing.

CUSTOMER NAME UPDATE
--------------------
If we now know the customer's name (from booking_data.customer_name), we
update customer.name. The booking stores customer_name_snapshot which is
immutable — the booking record always reflects who booked it.
"""

from datetime import datetime
from sqlalchemy.orm import Session

from app.models.business import Business
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.booking import Booking
from app.models.business_service import BusinessService
from app.models.lead import Lead
from app.utils.logging import BoundLogger


def create_booking(
    db: Session,
    business: Business,
    customer: Customer,
    conversation: Conversation,
    booking_data: dict,
    log: BoundLogger,
) -> Booking | None:
    """
    Parse booking_data from Claude and create a Booking record.

    Args:
        db:           SQLAlchemy session.
        business:     The business receiving the booking.
        customer:     The customer making the booking.
        conversation: The conversation that led to the booking.
        booking_data: Dict with keys: service, datetime_str, customer_name.
        log:          Bound logger.

    Returns:
        Booking instance on success, None if datetime parsing fails.
    """
    # ── Parse datetime ────────────────────────────────────────────────────────
    datetime_str = booking_data.get("datetime_str", "")
    try:
        scheduled_at = datetime.strptime(datetime_str, "%Y-%m-%d %H:%M")
    except (ValueError, TypeError) as exc:
        log.error(
            "booking_datetime_parse_failed",
            datetime_str=datetime_str,
            error=str(exc),
        )
        return None

    # ── Extract fields ────────────────────────────────────────────────────────
    service_name = booking_data.get("service", "Serviciu neprecizat")
    customer_name = booking_data.get("customer_name") or customer.name or "Client"

    # ── Update customer name if now known ─────────────────────────────────────
    if booking_data.get("customer_name") and not customer.name:
        customer.name = booking_data["customer_name"]
        db.flush()
        log.info("customer_name_set_from_booking", name=customer.name)

    # ── Resolve service FK (best-effort) ─────────────────────────────────────
    service_record = (
        db.query(BusinessService)
        .filter(
            BusinessService.business_id == business.id,
            BusinessService.name.ilike(f"%{service_name}%"),
            BusinessService.is_active == True,
        )
        .first()
    )

    if service_record:
        log.info("service_resolved", service_id=service_record.id, service_name=service_name)
    else:
        log.warning("service_not_resolved", service_name=service_name)

    # ── Create booking ────────────────────────────────────────────────────────
    booking = Booking(
        business_id=business.id,
        customer_id=customer.id,
        conversation_id=conversation.id,
        service_id=service_record.id if service_record else None,
        service_name_snapshot=service_name,                          # immutable
        customer_name_snapshot=customer_name,                        # immutable
        duration_minutes_snapshot=service_record.duration_minutes if service_record else 60,
        scheduled_at=scheduled_at,
        status="pending",
    )
    db.add(booking)
    db.flush()

    log.info(
        "booking_created",
        booking_id=booking.id,
        service=service_name,
        scheduled_at=str(scheduled_at),
        customer_name=customer_name,
        service_resolved=bool(service_record),
    )
    return booking
