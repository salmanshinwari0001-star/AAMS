
"""Communication models for the AAMS WhatsApp draft/send workflow (Phase 5).

Messages are always created as DRAFT rows. A message can only become APPROVED
after a deterministic human/administrator approval and can only move to
SUBMITTED/SENT when an authorized WhatsApp Business provider is explicitly
configured. No personal WhatsApp account automation exists.

Consent is recorded separately per phone number so sending can respect opt-in
and opt-out decisions.
"""
from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

WHATSAPP_TEMPLATE_KINDS = (
    "FEE_REMINDER",
    "COURSE_ANNOUNCEMENT",
    "EXAM_RESULT",
    "CERTIFICATE_READY",
    "GENERAL",
)

WHATSAPP_STATUSES = (
    "DRAFT",
    "APPROVED",
    "QUEUED",
    "SUBMITTED",
    "SENT",
    "DELIVERED",
    "READ",
    "FAILED",
    "REJECTED",
    "CANCELLED",
)

CONSENT_STATUSES = ("OPT_IN", "OPT_OUT", "UNKNOWN")


class WhatsAppConsent(Base):
    """Explicit consent/opt-out state for one guardian contact number."""

    __tablename__ = "whatsapp_consents"
    __table_args__ = (
        CheckConstraint("status IN ('OPT_IN','OPT_OUT','UNKNOWN')", name="ck_whatsapp_consent_status"),
        CheckConstraint("length(trim(phone)) > 0", name="ck_whatsapp_consent_phone"),
        UniqueConstraint("phone", "channel", name="uq_whatsapp_consent_phone_channel"),
        Index("ix_whatsapp_consent_guardian", "guardian_id"),
    )
    consent_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    guardian_id: Mapped[int | None] = mapped_column(
        ForeignKey("guardians.guardian_id", ondelete="RESTRICT", onupdate="RESTRICT")
    )
    phone: Mapped[str] = mapped_column(String(40), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="WHATSAPP")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="UNKNOWN")
    consent_source: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    consent_at: Mapped[str] = mapped_column(String, nullable=False)
    recorded_by: Mapped[str | None] = mapped_column(String(120))


class WhatsAppMessage(Base):
    """A prepared guardian message with explicit approval and delivery state."""

    __tablename__ = "whatsapp_messages"
    __table_args__ = (
        CheckConstraint(
            "template_kind IN ('FEE_REMINDER','COURSE_ANNOUNCEMENT','EXAM_RESULT','CERTIFICATE_READY','GENERAL')",
            name="ck_whatsapp_template_kind",
        ),
        CheckConstraint("language IN ('ps','fa','en')", name="ck_whatsapp_language"),
        CheckConstraint(
            "status IN ('DRAFT','APPROVED','QUEUED','SUBMITTED','SENT','DELIVERED','READ','FAILED','REJECTED','CANCELLED')",
            name="ck_whatsapp_status",
        ),
        CheckConstraint("consent_snapshot IN (0,1)", name="ck_whatsapp_consent_snapshot"),
        CheckConstraint("length(trim(recipient_phone)) > 0", name="ck_whatsapp_recipient_phone"),
        CheckConstraint("length(trim(body)) > 0", name="ck_whatsapp_body"),
        UniqueConstraint("dedupe_key", name="uq_whatsapp_dedupe_key"),
        Index("ix_whatsapp_messages_status", "status", "message_id"),
        Index("ix_whatsapp_messages_student", "student_id"),
        Index("ix_whatsapp_messages_guardian", "guardian_id"),
    )
    message_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int | None] = mapped_column(
        ForeignKey("students.student_id", ondelete="RESTRICT", onupdate="RESTRICT")
    )
    guardian_id: Mapped[int | None] = mapped_column(
        ForeignKey("guardians.guardian_id", ondelete="RESTRICT", onupdate="RESTRICT")
    )
    recipient_phone: Mapped[str] = mapped_column(String(40), nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(String(200))
    template_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    language: Mapped[str] = mapped_column(String(4), nullable=False, default="ps")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    provider: Mapped[str] = mapped_column(String(30), nullable=False, default="draft_only")
    provider_message_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    consent_snapshot: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[str | None] = mapped_column(String)
    submitted_at: Mapped[str | None] = mapped_column(String)
    provider_status_at: Mapped[str | None] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
