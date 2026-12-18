"""Minimal published-results register for Phase 5 read/result-draft tools.

This is intentionally a narrow, auditable results store (one row per enrollment
and examination) that supports the AI assistant read-only "view published
results" tool and the approval-gated "prepare result entry draft" tool. It is
NOT the full Examination/Certificates module described in
``EXAM_CERTIFICATE_BACKUP_SETTINGS_DESIGN.py``; that module still requires the
open policy decisions (A-I) recorded in the design document.

Published rows are immutable except for an explicit revocation with a reason.
"""
from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

RESULT_STATUSES = ("DRAFT", "PUBLISHED", "REVOKED")


class ExamResult(Base):
    __tablename__ = "exam_results"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT','PUBLISHED','REVOKED')", name="ck_exam_result_status"),
        CheckConstraint("total_marks_minor > 0", name="ck_exam_result_total_marks"),
        CheckConstraint("marks_obtained_minor >= 0", name="ck_exam_result_marks"),
        CheckConstraint("marks_obtained_minor <= total_marks_minor", name="ck_exam_result_marks_bound"),
        CheckConstraint("length(trim(exam_title)) > 0", name="ck_exam_result_title"),
        Index("ix_exam_results_enrollment", "enrollment_id", "exam_date"),
        Index("ix_exam_results_status", "status"),
    )
    result_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    exam_title: Mapped[str] = mapped_column(String(160), nullable=False)
    exam_date: Mapped[str] = mapped_column(String(10), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(120))
    total_marks_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    marks_obtained_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    grade: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="DRAFT")
    remarks: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[str | None] = mapped_column(String(120))
    recorded_at: Mapped[str] = mapped_column(String, nullable=False)
    published_at: Mapped[str | None] = mapped_column(String)
