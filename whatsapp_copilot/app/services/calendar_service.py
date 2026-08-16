"""
app/services/calendar_service.py
----------------------------------
Mock calendar availability for MVP.

In production, replace get_available_slots() with a call to:
  - Google Calendar API (check free/busy)
  - Calendly API
  - Your own BookedSlot table

For now, returns hardcoded slots Mon–Fri that Claude uses as context
when suggesting appointment times to the customer.
"""

from app.models.business import Business

MOCK_SLOTS = [
    "Luni 09:00", "Luni 11:00", "Luni 14:00",
    "Marți 10:00", "Marți 15:00",
    "Miercuri 09:00", "Miercuri 13:00",
    "Joi 10:00", "Joi 16:00",
    "Vineri 09:00", "Vineri 11:00",
]


def get_available_slots(business: Business, limit: int = 8) -> list[str]:
    """
    Return available booking slots for a business.

    Args:
        business: Business instance (used for future DB/API lookups).
        limit:    Max slots to return (Claude context window is limited).

    Returns:
        List of human-readable Romanian slot strings.
    """
    # TODO: Replace with real calendar integration
    return MOCK_SLOTS[:limit]
