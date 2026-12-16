"""Tests for the student attendance service, roll call, summaries and CSV export."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import course_service as cs
from app import fee_service as fees
from app import student_attendance_service as sas
from app import student_relations as sr
from app.models import AuditLog
from app.student_service import save_student


def _setup_enrollment(start_date="2026-01-01", end_date=None):
    student_id, _ = save_student({
        "first_name": "Bilal", "last_name": "Ahmad", "father_name": "Karim",
        "admission_date": start_date,
    })
    cat = cs.create_program_category("STACAT", "Student Attendance Category")
    prog = cs.create_program("STAPRG", "English Program", cat)
    course = cs.create_course(prog, "STACRS", "English 1")
    level = cs.create_level(course, "Level 1", 1)
    shift = cs.create_shift("Morning SA")
    term = cs.create_term("Term 2026 SA", "2026-01-01", "2026-12-31")
    offering = cs.create_offering(course, level, shift, term, "SA-101", "A", "B1",
                                  "2026-01-01", "2026-12-31")
    ay = fees.create_academic_year("2026-SA", date(2026, 1, 1), date(2026, 12, 31), True)
    plan = fees.create_fee_plan(ay, "SA Tuition")
    cs.assign_offering_fee_plan(offering, plan, "2026-01-01", "admin")
    enrollment_id = cs.enroll_student_in_offering(student_id, offering, start_date)
    return {
        "student_id": student_id,
        "program_id": prog,
        "offering_id": offering,
        "enrollment_id": enrollment_id,
    }


def _setup_program_enrollment(first_name="Nadia", start_date="2026-01-01", program_id=None):
    student_id, _ = save_student({
        "first_name": first_name, "father_name": "Rahim", "admission_date": start_date,
    })
    if program_id is None:
        program_id = sr.create_program("Computer Basics")
    enrollment_id = sr.enroll_student(student_id, program_id, start_date)
    return student_id, program_id, enrollment_id


def test_record_update_and_delete_student_attendance_with_audit():
    ctx = _setup_enrollment()
    day = "2026-02-01"
    att_id = sas.record_student_attendance(ctx["enrollment_id"], day, "PRESENT", remarks="On time", actor="Teacher A")
    # Re-recording the same enrollment+date updates rather than duplicating.
    updated_id = sas.record_student_attendance(ctx["enrollment_id"], day, "LATE", remarks="10 min late", actor="Teacher A")
    assert updated_id == att_id

    rows = sas.list_student_attendance(offering_id=ctx["offering_id"], start_date="2026-02-01", end_date="2026-02-01")
    assert len(rows) == 1
    assert rows[0]["attendance"].status == "LATE"
    assert rows[0]["attendance"].remarks == "10 min late"

    sas.delete_student_attendance(att_id, actor="Admin", reason="Wrong date")
    assert sas.list_student_attendance(enrollment_id=ctx["enrollment_id"]) == []

    with sas.SessionLocal() as db:
        actions = [
            log.action for log in db.scalars(
                select(AuditLog).where(AuditLog.student_id == ctx["student_id"]).order_by(AuditLog.log_id)
            ).all()
        ]
    assert "RECORD_STUDENT_ATTENDANCE" in actions
    assert "UPDATE_STUDENT_ATTENDANCE" in actions
    assert "DELETE_STUDENT_ATTENDANCE" in actions


def test_student_attendance_validation_guards():
    ctx = _setup_enrollment(start_date="2026-03-10")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    with pytest.raises(sas.StudentAttendanceError, match="future"):
        sas.record_student_attendance(ctx["enrollment_id"], tomorrow, "PRESENT")
    with pytest.raises(sas.StudentAttendanceError, match="precede"):
        sas.record_student_attendance(ctx["enrollment_id"], "2026-03-09", "PRESENT")
    with pytest.raises(sas.StudentAttendanceError, match="valid attendance status"):
        sas.record_student_attendance(ctx["enrollment_id"], "2026-03-10", "EXCUSED")
    with pytest.raises(sas.StudentAttendanceError, match="YYYY-MM-DD"):
        sas.record_student_attendance(ctx["enrollment_id"], "10/03/2026", "PRESENT")
    with pytest.raises(sas.StudentAttendanceError, match="Enrollment not found"):
        sas.record_student_attendance(9999, "2026-03-10", "PRESENT")


def test_bulk_roll_call_roster_summary_and_breakdown():
    s1, prog, e1 = _setup_program_enrollment("Nadia", "2026-01-01")
    s2, _, e2 = _setup_program_enrollment("Sana", "2026-01-01", program_id=prog)
    assert s1 != s2

    roster = sas.attendance_roster_for_date("2026-01-05", program_id=prog)
    assert len(roster) == 2
    assert all(item["attendance"] is None for item in roster)

    saved = sas.record_bulk_attendance([
        {"enrollment_id": e1, "status": "PRESENT", "remarks": "Active"},
        {"enrollment_id": e2, "status": "ABSENT", "remarks": "Sick"},
    ], "2026-01-05")
    assert saved == 2

    sas.record_bulk_attendance([
        {"enrollment_id": e1, "status": "LATE", "remarks": ""},
        {"enrollment_id": e2, "status": "APPROVED_LEAVE", "remarks": "Family event"},
    ], "2026-01-06")

    roster_after = sas.attendance_roster_for_date("2026-01-05", program_id=prog)
    assert {r["student"].student_id: r["status"] for r in roster_after} == {s1: "PRESENT", s2: "ABSENT"}

    summary = sas.student_attendance_summary(program_id=prog, start_date="2026-01-01", end_date="2026-01-31")
    assert summary["TOTAL"] == 4
    assert summary["PRESENT"] == 1
    assert summary["LATE"] == 1
    assert summary["ABSENT"] == 1
    assert summary["APPROVED_LEAVE"] == 1
    assert summary["RATE_PERCENT"] == 50.0

    breakdown = sas.student_attendance_breakdown(program_id=prog, start_date="2026-01-01", end_date="2026-01-31")
    by_student = {row["student"].student_id: row for row in breakdown}
    assert by_student[s1]["RATE_PERCENT"] == 100.0
    assert by_student[s2]["RATE_PERCENT"] == 0.0
    assert by_student[s2]["APPROVED_LEAVE"] == 1


def test_bulk_roll_call_is_atomic_on_error():
    _, prog, e1 = _setup_program_enrollment("Farid", "2026-01-01")
    with pytest.raises(sas.StudentAttendanceError):
        sas.record_bulk_attendance([
            {"enrollment_id": e1, "status": "PRESENT"},
            {"enrollment_id": 99999, "status": "PRESENT"},
        ], "2026-01-10")
    assert sas.list_student_attendance(program_id=prog) == []


def test_bulk_roll_call_rejects_duplicate_enrollment():
    _, _, e1 = _setup_program_enrollment("Zara", "2026-01-01")
    with pytest.raises(sas.StudentAttendanceError, match="Duplicate"):
        sas.record_bulk_attendance([
            {"enrollment_id": e1, "status": "PRESENT"},
            {"enrollment_id": e1, "status": "ABSENT"},
        ], "2026-01-10")


def test_export_attendance_csv_neutralizes_formulas(tmp_path):
    target = tmp_path / "attendance.csv"
    sas.export_attendance_csv(
        ["Student", "Remarks"],
        [["Ali", "=cmd|' /C calc'!A0"], ["Bina", "-5"]],
        str(target),
    )
    content = target.read_text(encoding="utf-8-sig")
    assert "'=cmd|' /C calc'!A0" in content
    assert ",-5" in content
