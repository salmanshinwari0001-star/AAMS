"""Report export request records for the approval-gated export workflow."""
from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

EXPORT_FORMATS = ("CSV", "PDF")
EXPORT_STATUSES = ("REQUESTED", "APPROVED", "EXPORTED", "REJECTED", "FAILED")


class ReportExport(Base):
    """A requested report export; files are only written after approval."""

    __tablename__ = "report_exports"
    __table_args__ = (
        CheckConstraint("export_format IN ('CSV','PDF')", name="ck_report_export_format"),
        CheckConstraint(
            "status IN ('REQUESTED','APPROVED','EXPORTED','REJECTED','FAILED')",
            name="ck_report_export_status",
        ),
        CheckConstraint("length(trim(report_code)) > 0", name="ck_report_export_code"),
        Index("ix_report_exports_status", "status", "export_id"),
    )
    export_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_code: Mapped[str] = mapped_column(String(60), nullable=False)
    params_json: Mapped[str | None] = mapped_column(Text)
    export_format: Mapped[str] = mapped_column(String(8), nullable=False, default="CSV")
    requested_by: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="REQUESTED")
    file_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(Text)
