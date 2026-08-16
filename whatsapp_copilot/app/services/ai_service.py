"""
app/services/ai_service.py
---------------------------
Step 5 & 6: Build Claude prompt from conversation history, call the API,
parse the response, and persist an AIEvent record.

PROMPT CONTRACT
---------------
Claude is instructed to ALWAYS return a JSON object — never plain text.
This makes parsing reliable and lets us extract structured data (booking
details, detected service, etc.) without regex or NLP.

JSON SCHEMA CLAUDE MUST RETURN:
{
  "reply":           "Mesajul în română (max 3 propoziții)",
  "booking_ready":   true | false,
  "booking_data":    { "service": "...", "datetime_str": "YYYY-MM-DD HH:MM", "customer_name": "..." } | null,
  "human_handoff":   true | false,
  "detected_service": "..." | null,
  "detected_name":   "..." | null
}

FALLBACK STRATEGY
-----------------
If the Claude API call fails (network, rate limit, 5xx) or the response
cannot be parsed as JSON, we return a canned Romanian apology message and
set is_fallback=True on the AIEvent. We never surface raw errors to the customer.

CONTEXT WINDOW
--------------
We send the last N messages (configurable via CLAUDE_CONTEXT_WINDOW env var).
We always include the current inbound message, so Claude always has the latest input.

COST TRACKING
-------------
We extract prompt_tokens and completion_tokens from the usage field and store
them on the AIEvent for cost analytics.
"""

import json
import hashlib
import time
from typing import Any

import anthropic

from sqlalchemy.orm import Session

from app.models.business import Business
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.ai_event import AIEvent
from app.utils.logging import BoundLogger, Timer
from app.core.config import get_settings

settings = get_settings()

# Lazy singleton — one client per worker process
_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    return _client


# ── System prompt ─────────────────────────────────────────────────────────────

_SYSTEM_TEMPLATE = """Ești un asistent de vânzări și programări pentru {business_name}.

REGULILE TALE (obligatorii, fără excepții):
1. Răspunde ÎNTOTDEAUNA în română, scurt și la obiect — maxim 3 propoziții.
2. Scopul tău este să colectezi 3 lucruri: serviciul dorit, data+ora preferată, și numele clientului.
3. Când ai toate 3 informații → confirmă programarea.
4. Dacă clientul este agresiv, confuz sau cere ceva în afara domeniului → setează human_handoff=true.
5. Nu inventa prețuri exacte dacă nu le știi.
6. Nu oferi informații personale ale angajaților.

DESPRE AFACERE:
- Servicii: {services}
- Program: {working_hours}
- {extra_info}

LOCURI DISPONIBILE (pentru referință):
{available_slots}

FORMATUL RĂSPUNSULUI (returnează EXCLUSIV acest JSON, fără altceva):
{{
  "reply": "Mesajul tău în română",
  "booking_ready": false,
  "booking_data": null,
  "human_handoff": false,
  "detected_service": null,
  "detected_name": null
}}

Când ai toate datele pentru programare, returnează:
{{
  "reply": "Perfect! Am înregistrat programarea ta pentru [serviciu] pe [data] la [ora]. Te așteptăm, [nume]!",
  "booking_ready": true,
  "booking_data": {{
    "service": "numele exact al serviciului",
    "datetime_str": "YYYY-MM-DD HH:MM",
    "customer_name": "numele clientului"
  }},
  "human_handoff": false,
  "detected_service": "numele serviciului",
  "detected_name": "numele clientului"
}}"""

_FALLBACK_REPLY = (
    "Ne pare rău, asistentul nostru întâmpină o problemă tehnică momentan. "
    "Un coleg vă va contacta în curând. Mulțumim pentru înțelegere!"
)

_HANDOFF_REASON = (
    "Sunt conectat momentan cu un coleg care vă va putea ajuta mai bine. "
    "Vă rugăm să așteptați — cineva din echipă vă va contacta în scurt timp."
)


# ── Public interface ──────────────────────────────────────────────────────────

class AIResult:
    """Structured result from a Claude call."""

    def __init__(
        self,
        reply: str,
        booking_ready: bool = False,
        booking_data: dict | None = None,
        human_handoff: bool = False,
        detected_service: str | None = None,
        detected_name: str | None = None,
        raw_json: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        latency_ms: int | None = None,
        error_message: str | None = None,
        is_fallback: bool = False,
    ) -> None:
        self.reply = reply
        self.booking_ready = booking_ready
        self.booking_data = booking_data
        self.human_handoff = human_handoff
        self.detected_service = detected_service
        self.detected_name = detected_name
        self.raw_json = raw_json
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.latency_ms = latency_ms
        self.error_message = error_message
        self.is_fallback = is_fallback


def generate_reply(
    db: Session,
    business: Business,
    conversation: Conversation,
    history: list[Message],
    available_slots: list[str],
    log: BoundLogger,
) -> AIResult:
    """
    Call Claude with the conversation history and return a structured AIResult.

    This function:
    1. Builds the system prompt from business context.
    2. Converts message history to Claude's format.
    3. Calls the API with timing.
    4. Parses the JSON response.
    5. Returns AIResult (never raises — always returns something usable).
    """
    timer = Timer()
    system_prompt = _build_system_prompt(business, available_slots)
    messages = _build_messages(history)

    log.info(
        "ai_call_start",
        model=settings.claude_model,
        message_count=len(messages),
        history_messages=len(history),
    )

    try:
        client = _get_client()
        response = client.messages.create(
            model=settings.claude_model,
            max_tokens=settings.claude_max_tokens,
            system=system_prompt,
            messages=messages,
        )

        latency_ms = timer.elapsed_ms()
        raw_text = response.content[0].text.strip()
        usage = response.usage

        log.info(
            "ai_call_success",
            latency_ms=latency_ms,
            prompt_tokens=usage.input_tokens,
            completion_tokens=usage.output_tokens,
            raw_length=len(raw_text),
        )

        return _parse_response(
            raw_text=raw_text,
            latency_ms=latency_ms,
            prompt_tokens=usage.input_tokens,
            completion_tokens=usage.output_tokens,
            log=log,
        )

    except anthropic.RateLimitError as exc:
        latency_ms = timer.elapsed_ms()
        log.error("ai_rate_limit", latency_ms=latency_ms, error=str(exc))
        return _fallback_result(str(exc), latency_ms)

    except anthropic.APIStatusError as exc:
        latency_ms = timer.elapsed_ms()
        log.error("ai_api_error", status_code=exc.status_code, latency_ms=latency_ms, error=str(exc))
        return _fallback_result(str(exc), latency_ms)

    except Exception as exc:
        latency_ms = timer.elapsed_ms()
        log.exception("ai_unexpected_error", latency_ms=latency_ms, error=str(exc))
        return _fallback_result(str(exc), latency_ms)


def persist_ai_event(
    db: Session,
    business: Business,
    conversation: Conversation,
    result: AIResult,
    message_id: str | None,
    prompt_messages: list[dict],
    system_prompt_hash: str,
    log: BoundLogger,
) -> AIEvent:
    """
    Store the full AI event record for debugging and analytics.

    Called AFTER store_outbound_message so we can link message_id.
    """
    event = AIEvent(
        business_id=business.id,
        conversation_id=conversation.id,
        message_id=message_id,
        event_type="reply",
        model=settings.claude_model,
        prompt_messages_json=json.dumps(prompt_messages, ensure_ascii=False),
        system_prompt_hash=system_prompt_hash,
        raw_response_json=result.raw_json,
        parsed_reply=result.reply,
        parsed_booking_data_json=json.dumps(result.booking_data, ensure_ascii=False) if result.booking_data else None,
        booking_ready=result.booking_ready,
        human_handoff=result.human_handoff,
        detected_service=result.detected_service,
        detected_customer_name=result.detected_name,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        latency_ms=result.latency_ms,
        error_message=result.error_message,
        is_fallback=result.is_fallback,
    )
    db.add(event)
    db.flush()

    log.info(
        "ai_event_persisted",
        event_id=event.id,
        booking_ready=event.booking_ready,
        human_handoff=event.human_handoff,
        is_fallback=event.is_fallback,
        prompt_tokens=event.prompt_tokens,
        completion_tokens=event.completion_tokens,
    )
    return event


# ── Private helpers ───────────────────────────────────────────────────────────

def _build_system_prompt(business: Business, available_slots: list[str]) -> str:
    slots_str = "\n".join(f"• {s}" for s in available_slots[:8]) if available_slots else "• Contactați-ne pentru disponibilitate"
    return _SYSTEM_TEMPLATE.format(
        business_name=business.name,
        services=business.services_description or "Servicii diverse — întrebați-ne!",
        working_hours=business.working_hours or "Luni–Vineri 09:00–18:00",
        extra_info=f"Mesaj handoff: '{business.handoff_message}'" if business.handoff_message else "",
        available_slots=slots_str,
    )


def build_system_prompt_hash(business: Business, available_slots: list[str]) -> str:
    """SHA-256 of the system prompt — lets you group AIEvents by prompt version."""
    prompt = _build_system_prompt(business, available_slots)
    return hashlib.sha256(prompt.encode()).hexdigest()


def _build_messages(history: list[Message]) -> list[dict]:
    """
    Convert Message ORM objects to Claude's messages[] format.
    customer messages → role: "user"
    ai/agent messages → role: "assistant"
    """
    claude_messages = []
    for msg in history:
        role = "user" if msg.sender_role == "customer" else "assistant"
        claude_messages.append({"role": role, "content": msg.body})

    # Claude requires the last message to be from the user
    if claude_messages and claude_messages[-1]["role"] != "user":
        # Edge case: last stored message was AI — skip to avoid API error
        claude_messages = claude_messages[:-1]

    return claude_messages


def build_prompt_messages(history: list[Message]) -> list[dict]:
    """Public wrapper so the route can pass prompt_messages to persist_ai_event."""
    return _build_messages(history)


def _parse_response(
    raw_text: str,
    latency_ms: int,
    prompt_tokens: int,
    completion_tokens: int,
    log: BoundLogger,
) -> AIResult:
    """Parse Claude's JSON response into an AIResult."""
    try:
        # Claude sometimes wraps JSON in ```json ... ``` fences despite instructions
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            cleaned = "\n".join(lines[1:-1])

        data = json.loads(cleaned)

        return AIResult(
            reply=data.get("reply", _FALLBACK_REPLY),
            booking_ready=bool(data.get("booking_ready", False)),
            booking_data=data.get("booking_data"),
            human_handoff=bool(data.get("human_handoff", False)),
            detected_service=data.get("detected_service"),
            detected_name=data.get("detected_name"),
            raw_json=raw_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
        )

    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        log.error(
            "ai_json_parse_failed",
            error=str(exc),
            raw_preview=raw_text[:200],
        )
        # If Claude returned something that looks like a plain reply (no JSON),
        # use it directly as long as it's short and doesn't look like an error.
        if raw_text and len(raw_text) < 400 and not raw_text.startswith("{"):
            reply = raw_text
            is_fallback = False
        else:
            reply = _FALLBACK_REPLY
            is_fallback = True

        return AIResult(
            reply=reply,
            raw_json=raw_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            error_message=f"JSON parse failed: {exc}",
            is_fallback=is_fallback,
        )


def _fallback_result(error_message: str, latency_ms: int) -> AIResult:
    return AIResult(
        reply=_FALLBACK_REPLY,
        human_handoff=True,  # escalate to human when AI is completely down
        latency_ms=latency_ms,
        error_message=error_message[:500],
        is_fallback=True,
    )
