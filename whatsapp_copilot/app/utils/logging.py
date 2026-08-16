"""
app/utils/logging.py
--------------------
Structured logger that binds request-scoped context to every log line.

Every function in the webhook pipeline receives a `log` object created by
`get_logger(...)`. Calling log.info() / log.warning() / log.error() always
emits the bound context fields (business_id, conversation_id, message_sid)
alongside the message — no need to pass them manually to every call.

Usage:
    log = get_logger("webhook", message_sid="SM123", business_id="biz-uuid")
    log.info("inbound_received", from_number="+40712345678", body_length=42)
    log.error("ai_failed", error=str(exc), latency_ms=312)

Output (JSON-friendly, one line per event):
    [2024-01-15 10:23:01] INFO  webhook | inbound_received | message_sid=SM123 business_id=biz-uuid from_number=+40712345678 body_length=42
"""

import logging
import time
from typing import Any

# Configure root logger once at module import
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


class BoundLogger:
    """
    A thin wrapper around stdlib Logger that pre-binds key-value context
    and appends it to every log call.
    """

    def __init__(self, name: str, **context: Any) -> None:
        self._logger = logging.getLogger(name)
        self._context = context

    def _format(self, event: str, **kwargs: Any) -> str:
        all_ctx = {**self._context, **kwargs}
        parts = [event] + [f"{k}={v}" for k, v in all_ctx.items()]
        return " | ".join(parts)

    def bind(self, **extra: Any) -> "BoundLogger":
        """Return a new BoundLogger with additional context merged in."""
        return BoundLogger(self._logger.name, **{**self._context, **extra})

    def info(self, event: str, **kwargs: Any) -> None:
        self._logger.info(self._format(event, **kwargs))

    def warning(self, event: str, **kwargs: Any) -> None:
        self._logger.warning(self._format(event, **kwargs))

    def error(self, event: str, **kwargs: Any) -> None:
        self._logger.error(self._format(event, **kwargs))

    def debug(self, event: str, **kwargs: Any) -> None:
        self._logger.debug(self._format(event, **kwargs))

    def exception(self, event: str, **kwargs: Any) -> None:
        self._logger.exception(self._format(event, **kwargs))


def get_logger(name: str, **context: Any) -> BoundLogger:
    """Create a BoundLogger with initial context fields."""
    return BoundLogger(f"copilot.{name}", **context)


class Timer:
    """Simple wall-clock timer for latency logging."""

    def __init__(self) -> None:
        self._start = time.monotonic()

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self._start) * 1000)
