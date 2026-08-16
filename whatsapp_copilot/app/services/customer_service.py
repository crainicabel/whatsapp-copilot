"""
app/services/customer_service.py
----------------------------------
Step 2: Find or create the Customer record.

IDEMPOTENCY
-----------
Twilio may deliver the same webhook twice (it retries on non-200 or timeout).
We guard against duplicate customer creation with the unique constraint on
(business_id, whatsapp_number). If a race condition triggers two simultaneous
INSERTs, the DB constraint prevents a duplicate and we catch the IntegrityError.

OPT-OUT CHECK
-------------
If opted_out=True the customer texted STOP. We must not reply. The pipeline
checks this flag early and returns empty TwiML.

NAME ENRICHMENT
---------------
Twilio's ProfileName (the customer's WhatsApp display name) is unreliable —
it's absent in sandbox mode and can be null. We use it to pre-populate
customer.name only if the customer has no name yet. We never overwrite an
existing name with the Twilio profile name.
"""

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.models.customer import Customer
from app.models.business import Business
from app.utils.logging import BoundLogger


class CustomerOptedOutError(Exception):
    """Raised when a customer has opted out of WhatsApp messages."""
    pass


def get_or_create_customer(
    db: Session,
    business: Business,
    whatsapp_number: str,
    profile_name: str | None,
    log: BoundLogger,
) -> Customer:
    """
    Find an existing customer or create a new one.

    Args:
        db:               SQLAlchemy session.
        business:         The matched Business instance.
        whatsapp_number:  E.164 customer number.
        profile_name:     WhatsApp display name (may be None).
        log:              Bound logger.

    Returns:
        Customer ORM instance.

    Raises:
        CustomerOptedOutError: if the customer previously sent STOP.
    """
    # Try to find existing customer
    customer = (
        db.query(Customer)
        .filter(
            Customer.business_id == business.id,
            Customer.whatsapp_number == whatsapp_number,
        )
        .first()
    )

    if customer:
        # Opted-out check — must happen before any reply logic
        if customer.opted_out:
            log.warning(
                "customer_opted_out",
                customer_id=customer.id,
                whatsapp_number=whatsapp_number,
            )
            raise CustomerOptedOutError(
                f"Customer {whatsapp_number} has opted out of messages"
            )

        # Enrich name if missing and Twilio provided one
        if profile_name and not customer.name:
            customer.name = profile_name
            db.flush()
            log.info(
                "customer_name_enriched",
                customer_id=customer.id,
                name=profile_name,
            )
        else:
            log.info(
                "customer_found",
                customer_id=customer.id,
                has_name=bool(customer.name),
            )
        return customer

    # Create new customer
    try:
        customer = Customer(
            business_id=business.id,
            whatsapp_number=whatsapp_number,
            name=profile_name,
        )
        db.add(customer)
        db.flush()  # get the ID without committing
        log.info(
            "customer_created",
            customer_id=customer.id,
            whatsapp_number=whatsapp_number,
            name=profile_name,
        )
        return customer

    except IntegrityError:
        # Race condition: another request created the same customer concurrently.
        # Roll back and re-fetch.
        db.rollback()
        log.warning(
            "customer_creation_race_condition",
            whatsapp_number=whatsapp_number,
        )
        customer = (
            db.query(Customer)
            .filter(
                Customer.business_id == business.id,
                Customer.whatsapp_number == whatsapp_number,
            )
            .one()
        )
        return customer
