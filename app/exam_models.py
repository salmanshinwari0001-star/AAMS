"""Phase 4 SQLAlchemy models: grading, exams, results, certificates, QR tokens and attendance corrections.

Reuses existing Student, Teacher, Program, Course, ClassOffering, AcademicYear,
Enrollment, StudentAttendance, TeacherAttendance, and Administrator tables.
"""
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GradingScale(Base):
    __tablename__ = "grading_scales"
    __table_args__ = (
        CheckConstraint("passing_percentage >= 0 AND passing_percentage <= 100", name="ck_grading_scale_pass"),
        CheckConstraint("is_default IN (0,1)", name="ck_grading_scale_default"),
        CheckConstraint("is_active IN (0,1)", name="ck_grading_scale_active"),
        Index("ix_grading_scales_course", "course_id"),
    )
    scale_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.course_id", ondelete="RESTRICT"))
    passing_percentage: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("50.00"))
    is_default: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class GradeBoundary(Base):
    __tablename__ = "grade_boundaries"
    __table_args__ = (
        CheckConstraint("min_percentage >= 0 AND min_percentage <= 100", name="ck_grade_min_pct"),
        CheckConstraint("max_percentage >= min_percentage AND max_percentage <= 100", name="ck_grade_max_pct"),
        CheckConstraint("is_passing IN (0,1)", name="ck_grade_is_passing"),
        UniqueConstraint("scale_id", "grade_label", name="uq_scale_grade_label"),
        Index("ix_grade_boundaries_scale", "scale_id"),
    )
    boundary_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scale_id: Mapped[int] = mapped_column(ForeignKey("grading_scales.scale_id", ondelete="RESTRICT"), nullable=False)
    grade_label: Mapped[str] = mapped_column(String(20), nullable=False)
    min_percentage: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    max_percentage: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    is_passing: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    gpa_points: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))


class Exam(Base):
    __tablename__ = "exams"
    __table_args__ = (
        CheckConstraint("exam_type IN ('MIDTERM','FINAL','QUIZ','ASSIGNMENT','PRACTICAL','OTHER')", name="ck_exam_type"),
        CheckConstraint("max_marks > 0 AND max_marks <= 10000", name="ck_exam_max_marks"),
        CheckConstraint("passing_marks >= 0 AND passing_marks <= max_marks", name="ck_exam_pass_marks"),
        CheckConstraint("weight_percent IS NULL OR (weight_percent >= 0 AND weight_percent <= 100)", name="ck_exam_weight"),
        CheckConstraint("status IN ('DRAFT','OPEN','REVIEW','PUBLISHED','ARCHIVED')", name="ck_exam_status"),
        Index("ix_exams_offering_date", "offering_id", "exam_date"),
    )
    exam_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offering_id: Mapped[int] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"), nullable=False)
    academic_year_id: Mapped[int | None] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    grading_scale_id: Mapped[int] = mapped_column(ForeignKey("grading_scales.scale_id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    exam_type: Mapped[str] = mapped_column(String(20), nullable=False)
    exam_date: Mapped[str] = mapped_column(String(10), nullable=False)
    max_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    passing_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    weight_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    published_at: Mapped[str | None] = mapped_column(String)
    published_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )


class ExamCandidate(Base):
    __tablename__ = "exam_candidates"
    __table_args__ = (
        UniqueConstraint("exam_id", "enrollment_id", name="uq_exam_candidate"),
        Index("ix_exam_candidates_enrollment", "enrollment_id"),
    )
    candidate_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey("exams.exam_id", ondelete="RESTRICT"), nullable=False)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT"), nullable=False
    )
    is_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    registered_at: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


class ExamResult(Base):
    __tablename__ = "exam_results"
    __table_args__ = (
        CheckConstraint("obtained_marks IS NULL OR obtained_marks >= 0", name="ck_result_marks_nonneg"),
        CheckConstraint("percentage IS NULL OR (percentage >= 0 AND percentage <= 100)", name="ck_result_pct"),
        CheckConstraint("attendance_status IN ('PRESENT','ABSENT','INCOMPLETE')", name="ck_result_attendance_status"),
        CheckConstraint("passed IS NULL OR passed IN (0,1)", name="ck_result_passed"),
        CheckConstraint("status IN ('DRAFT','ENTERED','VERIFIED','PUBLISHED')", name="ck_result_status"),
        UniqueConstraint("exam_id", "enrollment_id", name="uq_exam_result"),
        Index("ix_exam_results_enrollment", "enrollment_id"),
    )
    result_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey("exams.exam_id", ondelete="RESTRICT"), nullable=False)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT"), nullable=False
    )
    obtained_marks: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    percentage: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    grade: Mapped[str | None] = mapped_column(String(20))
    attendance_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PRESENT")
    passed: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ENTERED")
    entered_by: Mapped[str | None] = mapped_column(String(120))
    entered_at: Mapped[str] = mapped_column(String, nullable=False)
    verified_by: Mapped[str | None] = mapped_column(String(120))
    verified_at: Mapped[str | None] = mapped_column(String)
    published_at: Mapped[str | None] = mapped_column(String)
    remarks: Mapped[str | None] = mapped_column(Text)


class ResultAdjustment(Base):
    __tablename__ = "result_adjustments"
    __table_args__ = (
        CheckConstraint("length(trim(reason)) > 0", name="ck_result_adj_reason"),
        Index("ix_result_adjustments_result", "result_id"),
    )
    adjustment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    result_id: Mapped[int] = mapped_column(ForeignKey("exam_results.result_id", ondelete="RESTRICT"), nullable=False)
    old_marks: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    new_marks: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    old_grade: Mapped[str | None] = mapped_column(String(20))
    new_grade: Mapped[str | None] = mapped_column(String(20))
    old_status: Mapped[str | None] = mapped_column(String(20))
    new_status: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    adjusted_by: Mapped[str] = mapped_column(String(120), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(120))
    adjusted_at: Mapped[str] = mapped_column(String, nullable=False)


class CertificateTemplate(Base):
    __tablename__ = "certificate_templates"
    __table_args__ = (
        CheckConstraint("is_default IN (0,1)", name="ck_cert_tpl_default"),
        CheckConstraint("is_active IN (0,1)", name="ck_cert_tpl_active"),
    )
    template_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    title_text: Mapped[str] = mapped_column(String(200), nullable=False)
    body_template: Mapped[str] = mapped_column(Text, nullable=False)
    footer_text: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Certificate(Base):
    __tablename__ = "certificates"
    __table_args__ = (
        CheckConstraint("status IN ('ISSUED','REVOKED')", name="ck_certificate_status"),
        CheckConstraint("length(trim(certificate_no)) > 0", name="ck_certificate_no"),
        CheckConstraint(
            "status <> 'REVOKED' OR (revoke_reason IS NOT NULL AND length(trim(revoke_reason)) > 0)",
            name="ck_certificate_revoke_reason",
        ),
        Index(
            "uq_active_certificate_no",
            "certificate_no",
            unique=True,
            sqlite_where=text("status = 'ISSUED'"),
        ),
        Index("ix_certificates_student", "student_id"),
        Index("ix_certificates_enrollment", "enrollment_id"),
    )
    certificate_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    certificate_no: Mapped[str] = mapped_column(String(64), nullable=False)
    template_id: Mapped[int] = mapped_column(
        ForeignKey("certificate_templates.template_id", ondelete="RESTRICT"), nullable=False
    )
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id", ondelete="RESTRICT"), nullable=False)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT"), nullable=False
    )
    offering_id: Mapped[int | None] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"))
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.program_id", ondelete="RESTRICT"), nullable=False)
    completion_date: Mapped[str] = mapped_column(String(10), nullable=False)
    final_result_text: Mapped[str] = mapped_column(String(120), nullable=False)
    final_percentage: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    final_grade: Mapped[str | None] = mapped_column(String(20))
    issue_date: Mapped[str] = mapped_column(String(10), nullable=False)
    issued_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    issued_by: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ISSUED")
    revoked_at: Mapped[str | None] = mapped_column(String)
    revoked_by: Mapped[str | None] = mapped_column(String(120))
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class CertificateReprint(Base):
    __tablename__ = "certificate_reprints"
    __table_args__ = (Index("ix_certificate_reprints_cert", "certificate_id"),)
    reprint_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    certificate_id: Mapped[int] = mapped_column(
        ForeignKey("certificates.certificate_id", ondelete="RESTRICT"), nullable=False
    )
    reprinted_at: Mapped[str] = mapped_column(String, nullable=False)
    reprinted_by: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)


class StudentQrToken(Base):
    __tablename__ = "student_qr_tokens"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','REVOKED')", name="ck_qr_token_status"),
        Index(
            "uq_active_student_qr",
            "student_id",
            unique=True,
            sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_qr_tokens_value", "token_value"),
    )
    token_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id", ondelete="RESTRICT"), nullable=False)
    token_value: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    issued_at: Mapped[str] = mapped_column(String, nullable=False)
    issued_by: Mapped[str] = mapped_column(String(120), nullable=False)
    revoked_at: Mapped[str | None] = mapped_column(String)
    revoked_reason: Mapped[str | None] = mapped_column(Text)


class AttendanceCorrection(Base):
    __tablename__ = "attendance_corrections"
    __table_args__ = (
        CheckConstraint("attendance_kind IN ('STUDENT','TEACHER')", name="ck_att_corr_kind"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_att_corr_reason"),
        Index("ix_att_corr_lookup", "attendance_kind", "attendance_id"),
    )
    correction_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attendance_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    attendance_id: Mapped[int] = mapped_column(Integer, nullable=False)
    old_status: Mapped[str] = mapped_column(String(24), nullable=False)
    new_status: Mapped[str] = mapped_column(String(24), nullable=False)
    old_remarks: Mapped[str | None] = mapped_column(Text)
    new_remarks: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    corrected_by: Mapped[str] = mapped_column(String(120), nullable=False)
    corrected_at: Mapped[str] = mapped_column(String, nullable=False)
