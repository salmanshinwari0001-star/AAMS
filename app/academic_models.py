"""Academic catalog, teacher, assignment, attendance and admin tables.

These additive tables implement the first reviewed database-architecture slice.
Existing Student/Program/Enrollment models are retained for compatibility; they
are not silently renamed or migrated by this module.
"""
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


class Administrator(Base):
    __tablename__ = "administrator_accounts"
    __table_args__ = (
        CheckConstraint("admin_id = 1", name="ck_single_administrator_id"),
        CheckConstraint("failed_attempts >= 0", name="ck_admin_failed_attempts"),
        CheckConstraint("length(trim(username)) > 0", name="ck_admin_username"),
        CheckConstraint("length(password_hash) >= 20", name="ck_admin_password_hash"),
        CheckConstraint("is_active IN (0,1)", name="ck_admin_is_active"),
        CheckConstraint("session_timeout_minutes BETWEEN 1 AND 240", name="ck_admin_session_timeout"),
    )
    admin_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    password_changed_at: Mapped[str] = mapped_column(String, nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[str | None] = mapped_column(String)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    last_login_at: Mapped[str | None] = mapped_column(String)
    session_timeout_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default="15")


class BackupRecord(Base):
    __tablename__ = "backup_history"
    __table_args__ = (
        CheckConstraint("action IN ('BACKUP','RESTORE')", name="ck_backup_history_action"),
        CheckConstraint("status IN ('SUCCESS','FAILED','ROLLED_BACK')", name="ck_backup_history_status"),
        CheckConstraint("size_bytes >= 0", name="ck_backup_history_size"),
        CheckConstraint("file_count >= 0", name="ck_backup_history_files"),
        Index("ix_backup_history_created", "created_at"),
    )
    backup_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    archive_path: Mapped[str] = mapped_column(Text, nullable=False)
    archive_sha256: Mapped[str | None] = mapped_column(String(64))
    schema_version: Mapped[int | None] = mapped_column(Integer)
    app_version: Mapped[str | None] = mapped_column(String(32))
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    administrator_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Teacher(Base):
    __tablename__ = "teachers"
    __table_args__ = (
        CheckConstraint("status IN ('Active','Inactive')", name="ck_teacher_status"),
        CheckConstraint("commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000", name="ck_teacher_commission_rate"),
        CheckConstraint("gender IS NULL OR gender IN ('Male','Female','Other')", name="ck_teacher_gender"),
        CheckConstraint("employment_type IS NULL OR employment_type IN ('FULL_TIME','PART_TIME','CONTRACT','VOLUNTEER')", name="ck_teacher_employment_type"),
        CheckConstraint("salary_type IN ('COMMISSION','FIXED','HYBRID')", name="ck_teacher_salary_type"),
        Index("ix_teachers_name", "first_name", "father_name"),
        Index("ix_teachers_phone", "phone"),
    )
    teacher_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str | None] = mapped_column(String(100))
    father_name: Mapped[str | None] = mapped_column(String(100))
    specialty: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(40))
    address: Mapped[str | None] = mapped_column(Text)
    joining_date: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="Active")
    commission_basis_points: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    # Extended profile fields added by schema migration 9 (all optional).
    gender: Mapped[str | None] = mapped_column(String(20))
    date_of_birth: Mapped[str | None] = mapped_column(String(10))
    email: Mapped[str | None] = mapped_column(String(254))
    national_id: Mapped[str | None] = mapped_column(String(40))
    province: Mapped[str | None] = mapped_column(String(100))
    district: Mapped[str | None] = mapped_column(String(100))
    education_level: Mapped[str | None] = mapped_column(String(100))
    employment_type: Mapped[str | None] = mapped_column(String(20))
    emergency_contact_name: Mapped[str | None] = mapped_column(String(120))
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(40))
    notes: Mapped[str | None] = mapped_column(Text)
    # Phase 2 additions (schema v12): optional photo under DATA_DIR/photos/teachers/ and salary type.
    photo_path: Mapped[str | None] = mapped_column(Text)
    salary_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="COMMISSION", server_default="COMMISSION"
    )


class TeacherCommissionRate(Base):
    """Effective-dated history of a teacher's default commission percentage."""
    __tablename__ = "teacher_commission_rates"
    __table_args__ = (
        CheckConstraint("commission_basis_points BETWEEN 0 AND 10000", name="ck_commission_rate_bps"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_commission_rate_dates"),
        CheckConstraint("length(trim(created_by)) > 0", name="ck_commission_rate_created_by"),
        UniqueConstraint("teacher_id", "effective_from", name="uq_teacher_commission_rate_start"),
        Index("ix_teacher_commission_rate_teacher", "teacher_id", "effective_from"),
    )
    rate_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    commission_basis_points: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[str] = mapped_column(String(10), nullable=False)
    effective_to: Mapped[str | None] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class TeacherQualification(Base):
    __tablename__ = "teacher_qualifications"
    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="ck_teacher_qualification_title"),
        CheckConstraint("start_year IS NULL OR start_year BETWEEN 1900 AND 2100", name="ck_teacher_qualification_start_year"),
        CheckConstraint("end_year IS NULL OR end_year BETWEEN 1900 AND 2100", name="ck_teacher_qualification_end_year"),
        CheckConstraint("start_year IS NULL OR end_year IS NULL OR end_year >= start_year", name="ck_teacher_qualification_years"),
        Index("ix_teacher_qualifications_teacher", "teacher_id"),
    )
    qualification_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    institution: Mapped[str | None] = mapped_column(String(200))
    field_of_study: Mapped[str | None] = mapped_column(String(200))
    level: Mapped[str | None] = mapped_column(String(80))
    start_year: Mapped[int | None] = mapped_column(Integer)
    end_year: Mapped[int | None] = mapped_column(Integer)
    grade: Mapped[str | None] = mapped_column(String(40))
    certificate_no: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class TeacherDocument(Base):
    __tablename__ = "teacher_documents"
    __table_args__ = (
        CheckConstraint("document_type IN ('NATIONAL_ID','EDUCATION','CONTRACT','CERTIFICATE','RESUME','OTHER')", name="ck_teacher_document_type"),
        CheckConstraint("length(trim(title)) > 0", name="ck_teacher_document_title"),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_teacher_document_size"),
        Index("ix_teacher_documents_teacher", "teacher_id"),
    )
    document_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    document_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    original_name: Mapped[str | None] = mapped_column(String(255))
    mime_type: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    file_hash: Mapped[str | None] = mapped_column(String(64))
    uploaded_at: Mapped[str] = mapped_column(String, nullable=False)
    uploaded_by: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)


class TeacherLeave(Base):
    __tablename__ = "teacher_leaves"
    __table_args__ = (
        CheckConstraint("leave_type IN ('ANNUAL','SICK','EMERGENCY','UNPAID','OTHER')", name="ck_teacher_leave_type"),
        CheckConstraint("end_date >= start_date", name="ck_teacher_leave_dates"),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CANCELLED')", name="ck_teacher_leave_status"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_teacher_leave_reason"),
        Index("ix_teacher_leaves_teacher", "teacher_id", "start_date"),
        Index("ix_teacher_leaves_status", "status"),
    )
    leave_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    leave_type: Mapped[str] = mapped_column(String(20), nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    requested_at: Mapped[str] = mapped_column(String, nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[str | None] = mapped_column(String)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decision_note: Mapped[str | None] = mapped_column(Text)


class ProgramCategory(Base):
    __tablename__ = "program_categories"
    __table_args__ = (CheckConstraint("is_active IN (0,1)", name="ck_program_category_active"),)
    category_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Course(Base):
    __tablename__ = "courses"
    __table_args__ = (
        CheckConstraint("duration_months IS NULL OR duration_months > 0", name="ck_course_duration"),
        CheckConstraint("duration_value IS NULL OR duration_value > 0", name="ck_course_duration_value"),
        CheckConstraint("duration_unit IS NULL OR duration_unit IN ('DAY','WEEK','MONTH')", name="ck_course_duration_unit"),
        CheckConstraint("is_active IN (0,1)", name="ck_course_active"),
        UniqueConstraint("program_id", "course_name", name="uq_course_program_name"),
        Index("ix_courses_program", "program_id"),
    )
    course_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.program_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    course_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    course_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    duration_months: Mapped[int | None] = mapped_column(Integer)
    duration_value: Mapped[int | None] = mapped_column(Integer)
    duration_unit: Mapped[str | None] = mapped_column(String(8))
    learning_objectives: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Level(Base):
    __tablename__ = "course_levels"
    __table_args__ = (
        CheckConstraint("sequence_no > 0", name="ck_level_sequence"),
        CheckConstraint("is_active IN (0,1)", name="ck_level_active"),
        UniqueConstraint("course_id", "level_name", name="uq_level_course_name"),
        UniqueConstraint("course_id", "sequence_no", name="uq_level_course_sequence"),
    )
    level_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.course_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    level_name: Mapped[str] = mapped_column(String(80), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Shift(Base):
    __tablename__ = "shifts"
    __table_args__ = (CheckConstraint("is_active IN (0,1)", name="ck_shift_active"),)
    shift_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shift_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    start_time: Mapped[str | None] = mapped_column(String(5))
    end_time: Mapped[str | None] = mapped_column(String(5))
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class AcademicTerm(Base):
    __tablename__ = "academic_terms"
    __table_args__ = (CheckConstraint("end_date >= start_date", name="ck_term_dates"),)
    term_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ClassOffering(Base):
    __tablename__ = "class_offerings"
    __table_args__ = (
        CheckConstraint("capacity IS NULL OR capacity > 0", name="ck_class_capacity"),
        CheckConstraint("is_active IN (0,1)", name="ck_class_active"),
        CheckConstraint("end_date IS NULL OR start_date IS NULL OR end_date >= start_date", name="ck_offering_dates"),
        CheckConstraint("section_name IS NULL OR length(trim(section_name)) > 0", name="ck_offering_section_name"),
        UniqueConstraint("course_id", "level_id", "shift_id", "term_id", "class_code", name="uq_class_offering"),
        Index("ix_class_course_term", "course_id", "term_id"),
    )
    class_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.course_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    level_id: Mapped[int] = mapped_column(ForeignKey("course_levels.level_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    shift_id: Mapped[int] = mapped_column(ForeignKey("shifts.shift_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    term_id: Mapped[int] = mapped_column(ForeignKey("academic_terms.term_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    class_code: Mapped[str] = mapped_column(String(40), nullable=False)
    section_name: Mapped[str | None] = mapped_column(String(100))
    batch_name: Mapped[str | None] = mapped_column(String(100))
    start_date: Mapped[str | None] = mapped_column(String(10))
    end_date: Mapped[str | None] = mapped_column(String(10))
    capacity: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Classroom(Base):
    __tablename__ = "classrooms"
    __table_args__ = (CheckConstraint("capacity IS NULL OR capacity > 0", name="ck_room_capacity"), CheckConstraint("is_active IN (0,1)", name="ck_room_active"))
    room_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    room_name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    location: Mapped[str | None] = mapped_column(String(200))
    capacity: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class OfferingSchedule(Base):
    __tablename__ = "offering_schedules"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_schedule_weekday"),
        CheckConstraint("start_time < end_time", name="ck_schedule_times"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="ck_schedule_dates"),
        CheckConstraint("status IN ('Active','Inactive')", name="ck_schedule_status"),
        Index("ix_schedule_offering_day", "offering_id", "weekday", "valid_from", "valid_to"),
        Index("ix_schedule_room_day", "room_id", "weekday", "valid_from", "valid_to"),
    )
    schedule_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offering_id: Mapped[int] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"), nullable=False)
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)
    end_time: Mapped[str] = mapped_column(String(5), nullable=False)
    valid_from: Mapped[str] = mapped_column(String(10), nullable=False)
    valid_to: Mapped[str | None] = mapped_column(String(10))
    room_id: Mapped[int | None] = mapped_column(ForeignKey("classrooms.room_id", ondelete="RESTRICT"))
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kabul")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="Active")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class OfferingTeacherAssignment(Base):
    __tablename__ = "offering_teacher_assignments"
    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="ck_offering_teacher_dates"),
        CheckConstraint("status IN ('Active','Inactive')", name="ck_offering_teacher_status"),
        CheckConstraint("length(trim(confirmed_by)) > 0", name="ck_offering_teacher_confirmed_by"),
        CheckConstraint(
            "commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000",
            name="ck_offering_teacher_commission_override",
        ),
        UniqueConstraint("offering_id", "teacher_id", "valid_from", name="uq_offering_teacher_assignment_start"),
        Index("ix_offering_teacher_teacher_dates", "teacher_id", "valid_from", "valid_to"),
        Index("ix_offering_teacher_offering", "offering_id", "status"),
    )
    assignment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offering_id: Mapped[int] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"), nullable=False)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    valid_from: Mapped[str] = mapped_column(String(10), nullable=False)
    valid_to: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="Active")
    confirmed_at: Mapped[str] = mapped_column(String, nullable=False)
    confirmed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    override_reason: Mapped[str | None] = mapped_column(Text)
    # Per-assignment commission override in basis points (0..10000); NULL uses
    # the teacher's effective default rate for the transaction date.
    commission_basis_points: Mapped[int | None] = mapped_column(Integer)


class OfferingFeePlan(Base):
    __tablename__ = "offering_fee_plans"
    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="ck_offering_fee_dates"),
        UniqueConstraint("offering_id", "valid_from", name="uq_offering_fee_version_start"),
        Index("ix_offering_fee_plan", "fee_plan_id"),
    )
    offering_id: Mapped[int] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"), primary_key=True)
    valid_from: Mapped[str] = mapped_column(String(10), primary_key=True)
    valid_to: Mapped[str | None] = mapped_column(String(10))
    fee_plan_id: Mapped[int] = mapped_column(ForeignKey("fee_plans.id", ondelete="RESTRICT"), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(100), nullable=False)
    approved_at: Mapped[str] = mapped_column(String, nullable=False)


class TeacherAssignment(Base):
    __tablename__ = "teacher_assignments"
    __table_args__ = (
        CheckConstraint("assigned_to IS NULL OR assigned_to >= assigned_from", name="ck_teacher_assignment_dates"),
        CheckConstraint("commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000", name="ck_teacher_commission_rate"),
        UniqueConstraint("enrollment_id", "teacher_id", "assigned_from", name="uq_teacher_assignment_start"),
        Index("ix_teacher_assignments_teacher_dates", "teacher_id", "assigned_from", "assigned_to"),
        Index("ix_teacher_assignments_enrollment", "enrollment_id"),
    )
    assignment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    assigned_from: Mapped[str] = mapped_column(String(10), nullable=False)
    assigned_to: Mapped[str | None] = mapped_column(String(10))
    commission_basis_points: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    ended_reason: Mapped[str | None] = mapped_column(Text)


class StudentAttendance(Base):
    __tablename__ = "student_attendance"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PRESENT','ABSENT','LATE','EXCUSED','APPROVED_LEAVE','UNAPPROVED_ABSENCE')",
            name="ck_student_attendance_status",
        ),
        CheckConstraint("source IN ('MANUAL','QR')", name="ck_student_attendance_source"),
        UniqueConstraint("enrollment_id", "attendance_date", name="uq_student_attendance_day"),
        Index("ix_student_attendance_date", "attendance_date"),
    )
    attendance_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    attendance_date: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="MANUAL", server_default="MANUAL")
    recorded_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    recorded_by: Mapped[str | None] = mapped_column(String(120))
    correction_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str | None] = mapped_column(String)


class StudentLeave(Base):
    __tablename__ = "student_leaves"
    __table_args__ = (
        CheckConstraint("leave_type IN ('ANNUAL','SICK','EMERGENCY','UNPAID','OTHER')", name="ck_student_leave_type"),
        CheckConstraint("end_date >= start_date", name="ck_student_leave_dates"),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CANCELLED')", name="ck_student_leave_status"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_student_leave_reason"),
        Index("ix_student_leaves_enrollment", "enrollment_id", "start_date"),
        Index("ix_student_leaves_status", "status"),
    )
    leave_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(
        ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
    )
    leave_type: Mapped[str] = mapped_column(String(20), nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    requested_at: Mapped[str] = mapped_column(String, nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[str | None] = mapped_column(String)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decision_note: Mapped[str | None] = mapped_column(Text)


class TeacherAttendance(Base):
    __tablename__ = "teacher_attendance"
    __table_args__ = (
        CheckConstraint("status IN ('PRESENT','ABSENT','LATE','APPROVED_LEAVE','UNAPPROVED_ABSENCE')", name="ck_teacher_attendance_status"),
        UniqueConstraint("teacher_id", "attendance_date", name="uq_teacher_attendance_day"),
        Index("ix_teacher_attendance_date", "attendance_date"),
    )
    attendance_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    offering_id: Mapped[int | None] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"))
    attendance_date: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text)
    recorded_by_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT")
    )
    recorded_by: Mapped[str | None] = mapped_column(String(120))
    correction_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str | None] = mapped_column(String)


class AttendancePolicy(Base):
    __tablename__ = "attendance_policies"
    __table_args__ = (
        CheckConstraint("unapproved_absence_fine_minor >= 0", name="ck_policy_absence_fine"),
        CheckConstraint("late_fine_minor >= 0", name="ck_policy_late_fine"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_policy_dates"),
        Index("uq_attendance_policy_start", "effective_from", unique=True),
    )
    policy_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    effective_from: Mapped[str] = mapped_column(String(10), nullable=False)
    effective_to: Mapped[str | None] = mapped_column(String(10))
    unapproved_absence_fine_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=5000)
    late_fine_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="AFN")
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT", onupdate="RESTRICT"))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
