import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class BrandConfig(Base):
    """G2: Per-brand customization for tone, allowed actions, and languages."""

    __tablename__ = "brand_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    brand_name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    tone: Mapped[str] = mapped_column(String(40), default="warm_concise")
    allowed_actions: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["reattempt", "address_update", "prepaid", "rto"]
    )
    allowed_languages: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["en", "hinglish", "hi", "ta"]
    )
    ops_contact_text: Mapped[str] = mapped_column(
        String(255), default="our support team via the brand order page"
    )
    custom_note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NdrEvent(Base):
    """Deduplicated NDR events ingested from TMS poller, webhook, or eval API."""

    __tablename__ = "ndr_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    ndr_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    awb: Mapped[str] = mapped_column(String(100), index=True)
    brand: Mapped[str] = mapped_column(String(120), index=True, default="Unknown")
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    courier_remark: Mapped[str] = mapped_column(Text, default="")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(20), default="COD")
    cod_amount: Mapped[int] = mapped_column(Integer, default=0)

    # PII fields stay ONLY in our database — masked before LLM prompts and logs.
    customer_name: Mapped[str] = mapped_column(String(200), default="")
    customer_phone: Mapped[str] = mapped_column(String(40), default="")
    preferred_language: Mapped[str | None] = mapped_column(String(20), nullable=True)
    address_line1: Mapped[str] = mapped_column(Text, default="")
    address_landmark: Mapped[str] = mapped_column(Text, default="")
    address_city: Mapped[str] = mapped_column(String(120), default="")
    address_pincode: Mapped[str] = mapped_column(String(20), default="")
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    source: Mapped[str] = mapped_column(String(30), default="poller")  # poller | webhook | eval | seed
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversations: Mapped[list["Conversation"]] = relationship(back_populates="ndr_event")


class Conversation(Base):
    """Stateful rescue conversation tied to one shipment NDR."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    ndr_event_id: Mapped[str] = mapped_column(ForeignKey("ndr_events.id"), index=True)
    awb: Mapped[str] = mapped_column(String(100), index=True)
    brand: Mapped[str] = mapped_column(String(120), index=True)
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    language: Mapped[str] = mapped_column(String(20), default="en")

    # Conversation lifecycle state:
    # INIT | COLLECTING | AWAITING_CONFIRMATION | RESOLVED | OPTED_OUT | CLOSED_POLITELY | NEEDS_OPS | HUMAN_TAKEOVER
    state: Mapped[str] = mapped_column(String(40), default="COLLECTING", index=True)
    status: Mapped[str] = mapped_column(String(40), default="awaiting_reply", index=True)
    outcome: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    resolved_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # Flags & counters
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False)
    is_eval: Mapped[bool] = mapped_column(Boolean, default=False)

    # Multi-tenant eval support: stores the caller's sandbox TMS key for write-backs
    tms_api_key: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Metrics
    last_customer_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_agent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    ndr_event: Mapped[NdrEvent] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", order_by="Message.created_at"
    )
    timeline_events: Mapped[list["TimelineEvent"]] = relationship(
        back_populates="conversation", order_by="TimelineEvent.created_at"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # agent | customer | human_ops | system
    text: Mapped[str] = mapped_column(Text)
    masked_text: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(20), default="en")
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class TimelineEvent(Base):
    """Append-only per-shipment audit timeline (M4)."""

    __tablename__ = "timeline_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    awb: Mapped[str] = mapped_column(String(100), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    conversation: Mapped[Conversation | None] = relationship(back_populates="timeline_events")


class IdempotentWrite(Base):
    """Persists deterministic Idempotency-Key per logical TMS write to prevent double-booking."""

    __tablename__ = "idempotent_writes"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_idempotent_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True)
    awb: Mapped[str] = mapped_column(String(100), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | succeeded | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    response_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LlmUsageLog(Base):
    """Tracks masked prompts, token counts, and ₹ cost per conversation/turn (G1 + M6 audit)."""

    __tablename__ = "llm_usage_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(80))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0)
    masked_prompt_preview: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
