"""
app/services/business_service.py
---------------------------------
Step 1: Identify the Business from the Twilio 'To' number.

LOOKUP STRATEGY
---------------
1. Exact match on whatsapp_number (E.164, stripped of "whatsapp:" prefix).
2. If no match → fall back to DEFAULT_BUSINESS_ID for single-tenant dev.
3. If still no match → raise a hard error. We cannot process the message
   without knowing which business it belongs to.

WHY NOT JUST USE THE DEFAULT ALWAYS
-------------------------------------
In production you may have multiple businesses using the same Twilio
sub-account (e.g. via Twilio's Messaging Services). Each business has its
own number. The To field tells us exactly which business was messaged.
"""

from sqlalchemy.orm import Session

from app.models.business import Business
from app.utils.logging import BoundLogger
from app.core.config import get_settings

settings = get_settings()


class BusinessNotFoundError(Exception):
    """Raised when no business can be matched to the To number."""
    pass


def get_business_by_number(db: Session, whatsapp_number: str, log: BoundLogger) -> Business:
    """
    Look up an active business by its WhatsApp number.

    Args:
        db:               SQLAlchemy session.
        whatsapp_number:  E.164 number string (e.g. '+14155238886').
        log:              Bound logger carrying request context.

    Returns:
        Business ORM instance.

    Raises:
        BusinessNotFoundError: if no matching active business is found.
    """
    # Primary: exact match on number
    business = (
        db.query(Business)
        .filter(
            Business.whatsapp_number == whatsapp_number,
            Business.is_active == True,
        )
        .first()
    )

    if business:
        log.info(
            "business_identified",
            business_id=business.id,
            business_name=business.name,
            match="exact_number",
        )
        return business

    # Fallback: default business ID (dev / single-tenant)
    if settings.default_business_id:
        business = (
            db.query(Business)
            .filter(
                Business.id == settings.default_business_id,
                Business.is_active == True,
            )
            .first()
        )
        if business:
            log.warning(
                "business_identified_by_default",
                business_id=business.id,
                to_number=whatsapp_number,
                reason="no_exact_match_for_to_number",
            )
            return business

    raise BusinessNotFoundError(
        f"No active business found for WhatsApp number: {whatsapp_number}"
    )
