from sqlalchemy import CheckConstraint, UniqueConstraint

from app.academic_models import (
    AcademicTerm,
    Administrator,
    AttendancePolicy,
    ClassOffering,
    Course,
    Level,
    StudentAttendance,
    Teacher,
    TeacherAssignment,
    TeacherAttendance,
)


def test_academic_schema_registers_new_entities():
    expected = {
        "administrator_accounts", "teachers", "courses", "course_levels",
        "shifts", "academic_terms", "class_offerings", "teacher_assignments",
        "student_attendance", "teacher_attendance", "attendance_policies",
    }
    from app.database import Base
    assert expected <= set(Base.metadata.tables)


def test_attendance_uniqueness_and_status_checks_are_database_constraints():
    for model, key in (
        (StudentAttendance, "uq_student_attendance_day"),
        (TeacherAttendance, "uq_teacher_attendance_day"),
    ):
        constraints = model.__table__.constraints
        assert any(isinstance(c, UniqueConstraint) and c.name == key for c in constraints)
        assert any(isinstance(c, CheckConstraint) and "status IN" in str(c.sqltext) for c in constraints)


def test_assignment_and_catalog_foreign_keys_are_declared():
    assert {fk.target_fullname for fk in TeacherAssignment.__table__.foreign_keys} == {
        "student_enrollments.enrollment_id", "teachers.teacher_id"
    }
    assert {fk.target_fullname for fk in ClassOffering.__table__.foreign_keys} == {
        "courses.course_id", "course_levels.level_id", "shifts.shift_id", "academic_terms.term_id"
    }
    assert "programs.program_id" in {fk.target_fullname for fk in Course.__table__.foreign_keys}
    assert "courses.course_id" in {fk.target_fullname for fk in Level.__table__.foreign_keys}
    assert "administrator_accounts.admin_id" in {fk.target_fullname for fk in AttendancePolicy.__table__.foreign_keys}


def test_optional_details_remain_nullable_and_sensitive_hash_is_required():
    assert Teacher.__table__.c.phone.nullable
    assert Teacher.__table__.c.specialty.nullable
    assert AcademicTerm.__table__.c.start_date.nullable is False
    assert Administrator.__table__.c.password_hash.nullable is False
