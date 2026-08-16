import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.session import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.utcnow()


class AIEvent(Base):
    __tablename__ = "ai_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    business_id: Mapped[str] = mapped_column(String(36), ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id: Mapped[str] = mapped_column(String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    message_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False, default="reply")
    model: Mapped[str] = mapped_column(String(60), nullable=False)
    prompt_messages_json: Mapped[str] = mapped_column(Text, nullable=False)
    system_prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_booking_data_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    booking_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    human_handoff: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    detected_service: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detected_customer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now)

    business: Mapped["Business"] = relationship("Business", back_populates="ai_events")
    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="ai_events")
    message: Mapped["Message | None"] = relationship("Message", back_populates="ai_event")
