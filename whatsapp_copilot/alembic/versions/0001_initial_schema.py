"""initial schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2024-01-01 00:00:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "businesses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("whatsapp_number", sa.String(20), nullable=False, unique=True),
        sa.Column("timezone", sa.String(60), nullable=False, server_default="Europe/Bucharest"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("ai_enabled", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("handoff_message", sa.Text, nullable=True),
        sa.Column("services_description", sa.Text, nullable=True),
        sa.Column("working_hours", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "business_services",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("duration_minutes", sa.Integer, nullable=False, server_default="60"),
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_business_services_business_id", "business_services", ["business_id"])
    op.create_table(
        "customers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("whatsapp_number", sa.String(20), nullable=False),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("opted_out", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("business_id", "whatsapp_number", name="uq_customers_business_whatsapp"),
    )
    op.create_index("ix_customers_business_id", "customers", ["business_id"])
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False, server_default="whatsapp"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("needs_human", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("context_json", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('active','completed','abandoned','human_handoff')", name="ck_conversations_status"),
    )
    op.create_index("ix_conversations_business_id", "conversations", ["business_id"])
    op.create_index("ix_conversations_customer_id", "conversations", ["customer_id"])
    op.create_index("ix_conversations_status", "conversations", ["status"])
    op.create_table(
        "messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("sender_role", sa.String(10), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("twilio_message_sid", sa.String(34), nullable=True, unique=True),
        sa.Column("is_ai_reply", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("is_logged", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("direction IN ('inbound','outbound')", name="ck_messages_direction"),
        sa.CheckConstraint("sender_role IN ('customer','ai','agent')", name="ck_messages_sender_role"),
    )
    op.create_index("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"])
    op.create_table(
        "leads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("interested_service_id", sa.String(36), sa.ForeignKey("business_services.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("interested_service_name", sa.String(255), nullable=True),
        sa.Column("source", sa.String(50), nullable=False, server_default="whatsapp_inbound"),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('new','qualified','booked','completed','lost','handoff')", name="ck_leads_status"),
        sa.UniqueConstraint("conversation_id", name="uq_leads_conversation"),
    )
    op.create_index("ix_leads_business_id", "leads", ["business_id"])
    op.create_index("ix_leads_status", "leads", ["status"])
    op.create_table(
        "bookings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("service_id", sa.String(36), sa.ForeignKey("business_services.id", ondelete="SET NULL"), nullable=True),
        sa.Column("service_name_snapshot", sa.String(255), nullable=False),
        sa.Column("customer_name_snapshot", sa.String(255), nullable=False),
        sa.Column("duration_minutes_snapshot", sa.Integer, nullable=False, server_default="60"),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.String(500), nullable=True),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('pending','confirmed','cancelled','completed','no_show')", name="ck_bookings_status"),
    )
    op.create_index("ix_bookings_business_scheduled", "bookings", ["business_id", "scheduled_at"])
    op.create_index("ix_bookings_status", "bookings", ["status"])
    op.create_table(
        "ai_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.String(36), sa.ForeignKey("messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_type", sa.String(20), nullable=False, server_default="reply"),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("prompt_messages_json", sa.Text, nullable=False),
        sa.Column("system_prompt_hash", sa.String(64), nullable=True),
        sa.Column("raw_response_json", sa.Text, nullable=True),
        sa.Column("parsed_reply", sa.Text, nullable=True),
        sa.Column("parsed_booking_data_json", sa.Text, nullable=True),
        sa.Column("booking_ready", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("human_handoff", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("detected_service", sa.String(255), nullable=True),
        sa.Column("detected_customer_name", sa.String(255), nullable=True),
        sa.Column("prompt_tokens", sa.Integer, nullable=True),
        sa.Column("completion_tokens", sa.Integer, nullable=True),
        sa.Column("latency_ms", sa.Integer, nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("is_fallback", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_ai_events_conversation_id", "ai_events", ["conversation_id"])
    op.create_index("ix_ai_events_business_id", "ai_events", ["business_id"])


def downgrade() -> None:
    op.drop_table("ai_events")
    op.drop_table("bookings")
    op.drop_table("leads")
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("customers")
    op.drop_table("business_services")
    op.drop_table("businesses")
