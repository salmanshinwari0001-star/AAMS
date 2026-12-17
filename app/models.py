"""Normalized SQLAlchemy models for the initial student module."""
from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import relationship as orm_relationship

from app.database import Base


class Student(Base):
    __tablename__ = "students"
    __table_args__ = (
        CheckConstraint("length(trim(first_name)) > 0", name="ck_student_first_name"),
        CheckConstraint("length(trim(father_name)) > 0", name="ck_student_father_name"),
        CheckConstraint("status IN ('Active','Inactive')", name="ck_student_status"),
        Index("ix_students_student_code", "student_code"),
    )
    student_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_code: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    first_name: Mapped[str] = mapped_column(String, nullable=False)
    last_name: Mapped[str | None] = mapped_column(String)
    father_name: Mapped[str] = mapped_column(String, nullable=False)
    grandfather_name: Mapped[str | None] = mapped_column(String)
    date_of_birth: Mapped[str | None] = mapped_column(String)
    gender: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    province: Mapped[str | None] = mapped_column(String)
    district: Mapped[str | None] = mapped_column(String)
    address: Mapped[str | None] = mapped_column(Text)
    admission_date: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="Active")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    guardians: Mapped[list["StudentGuardian"]] = orm_relationship(back_populates="student", cascade="all, delete-orphan")
    photos: Mapped[list["StudentPhoto"]] = orm_relationship(back_populates="student", cascade="all, delete-orphan")
    enrollments: Mapped[list["Enrollment"]] = orm_relationship(back_populates="student", cascade="all, delete-orphan")

class Guardian(Base):
    __tablename__ = "guardians"
    guardian_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    phone_primary: Mapped[str] = mapped_column(String, nullable=False)
    phone_secondary: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    occupation: Mapped[str | None] = mapped_column(String)
    address: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    links: Mapped[list["StudentGuardian"]] = orm_relationship(back_populates="guardian")

class StudentGuardian(Base):
    __tablename__ = "student_guardians"
    __table_args__ = (CheckConstraint("is_primary IN (0,1)", name="ck_guardian_primary"), Index("uq_one_primary_guardian", "student_id", unique=True, sqlite_where=text("is_primary = 1")), Index("ix_guardian_links_guardian", "guardian_id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id"), primary_key=True)
    guardian_id: Mapped[int] = mapped_column(ForeignKey("guardians.guardian_id"), primary_key=True)
    relationship: Mapped[str | None] = mapped_column(String)
    is_primary: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    student: Mapped[Student] = orm_relationship(back_populates="guardians")
    guardian: Mapped[Guardian] = orm_relationship(back_populates="links")

class StudentPhoto(Base):
    __tablename__ = "student_photos"
    __table_args__ = (CheckConstraint("is_current IN (0,1)", name="ck_photo_current"), Index("uq_one_current_photo", "student_id", unique=True, sqlite_where=text("is_current = 1")), Index("ix_photos_student", "student_id"))
    photo_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id"), nullable=False)
    photo_path: Mapped[str] = mapped_column(Text, nullable=False)
    photo_type: Mapped[str | None] = mapped_column(String)
    is_current: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploaded_at: Mapped[str] = mapped_column(String, nullable=False)
    student: Mapped[Student] = orm_relationship(back_populates="photos")

class Program(Base):
    __tablename__ = "programs"
    __table_args__ = (CheckConstraint("duration_months IS NULL OR duration_months > 0", name="ck_program_duration"), CheckConstraint("is_active IN (0,1)", name="ck_program_active"))
    program_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    program_code: Mapped[str | None] = mapped_column(String(40), unique=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("program_categories.category_id", ondelete="RESTRICT"))
    program_name: Mapped[str] = mapped_column(String, nullable=False)
    plan_name: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    duration_months: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enrollments: Mapped[list["Enrollment"]] = orm_relationship(back_populates="program")

class Enrollment(Base):
    __tablename__ = "student_enrollments"
    __table_args__ = (
        CheckConstraint(
            "enrollment_status IN ('Active','Completed','Withdrawn','Transferred')",
            name="ck_enrollment_status",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="ck_enrollment_dates"),
        Index("ix_enrollments_student", "student_id"),
        Index("ix_enrollments_program", "program_id"),
        Index("ix_enrollments_class", "class_id"),
        Index("ix_enrollments_academic_year", "academic_year_id"),
    )
    enrollment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id"), nullable=False)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.program_id"), nullable=False)
    class_id: Mapped[int | None] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"))
    academic_year_id: Mapped[int | None] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    transferred_from_enrollment_id: Mapped[int | None] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT")
    )
    start_date: Mapped[str] = mapped_column(String, nullable=False)
    end_date: Mapped[str | None] = mapped_column(String)
    enrollment_status: Mapped[str] = mapped_column(String, nullable=False, default="Active")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str | None] = mapped_column(String)
    student: Mapped[Student] = orm_relationship(back_populates="enrollments")
    program: Mapped[Program] = orm_relationship(back_populates="enrollments")

class VoiceSession(Base):
    __tablename__ = "voice_sessions"
    session_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.student_id"))
    audio_path: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String)
    transcript: Mapped[str | None] = mapped_column(Text)
    session_status: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    extractions: Mapped[list["AIExtraction"]] = orm_relationship(back_populates="session", cascade="all, delete-orphan")

class AIExtraction(Base):
    __tablename__ = "ai_extractions"
    __table_args__ = (CheckConstraint("confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)", name="ck_extraction_confidence"), CheckConstraint("review_status IN ('Pending','Approved','Rejected')", name="ck_extraction_review"))
    extraction_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("voice_sessions.session_id"), nullable=False)
    extracted_data: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[float | None] = mapped_column(Float)
    review_status: Mapped[str] = mapped_column(String, nullable=False, default="Pending")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    session: Mapped[VoiceSession] = orm_relationship(back_populates="extractions")

class AuditLog(Base):
    __tablename__ = "student_audit_logs"
    __table_args__ = (
        Index("ix_audit_student_date", "student_id", "action_date"),
        Index("ix_audit_admin_date", "administrator_id", "action_date"),
        Index("ix_audit_action_type", "action_type"),
        Index("ix_audit_entity", "entity_type", "entity_id"),
    )
    log_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.student_id"))
    administrator_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String, nullable=False)
    action_type: Mapped[str | None] = mapped_column(String(80))
    entity_type: Mapped[str | None] = mapped_column(String(80))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    changed_fields: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(String(20))
    source_module: Mapped[str | None] = mapped_column(String(80))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    action_date: Mapped[str] = mapped_column(String, nullable=False)
    actor: Mapped[str | None] = mapped_column(String)

class AppSetting(Base):
    """Key/value UI settings (language, theme) persisted per installation."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
