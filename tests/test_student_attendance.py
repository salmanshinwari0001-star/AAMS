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
        sas.record_student_attendance(ctx["enrollment_id"], "2026-03-10", "INVALID_STATUS")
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


def test_student_leaves_overlap_approval_autofill_and_cancel():
    s1, prog, e1 = _setup_program_enrollment("Hina", "2026-01-01")
    assert s1 > 0
    # Pre-record day 2 as PRESENT; approving leave across days 1..3 must preserve day 2!
    sas.record_student_attendance(e1, "2026-02-02", "PRESENT", remarks="Attended")

    leave_id = sas.request_student_leave(e1, "SICK", "2026-02-01", "2026-02-03", "Flu", actor="Parent")
    with pytest.raises(sas.StudentAttendanceError, match="overlap"):
        sas.request_student_leave(e1, "EMERGENCY", "2026-02-02", "2026-02-04", "Travel")

    filled = sas.decide_student_leave(leave_id, "APPROVED", "Principal", "Approved sick leave")
    assert filled == 2  # days 1 and 3 only; day 2 stays PRESENT

    rows = {
        r["attendance"].attendance_date: r["attendance"].status
        for r in sas.list_student_attendance(enrollment_id=e1, start_date="2026-02-01", end_date="2026-02-03")
    }
    assert rows == {
        "2026-02-01": "APPROVED_LEAVE",
        "2026-02-02": "PRESENT",
        "2026-02-03": "APPROVED_LEAVE",
    }

    leave2 = sas.request_student_leave(e1, "ANNUAL", "2026-02-10", "2026-02-11", "Family visit")
    sas.cancel_student_leave(leave2, actor="Admin")
    assert [r["leave"].status for r in sas.list_student_leaves(program_id=prog, status="CANCELLED")] == ["CANCELLED"]


def test_student_monthly_matrix_search_alerts_and_daily_totals():
    s1, prog, e1 = _setup_program_enrollment("Mariam", "2026-01-01")
    _, _, e2 = _setup_program_enrollment("Omid", "2026-01-01", program_id=prog)
    sas.record_student_attendance(e1, "2026-03-01", "PRESENT")
    sas.record_student_attendance(e1, "2026-03-02", "LATE")
    sas.record_student_attendance(e2, "2026-03-01", "UNAPPROVED_ABSENCE")
    sas.record_student_attendance(e2, "2026-03-02", "UNAPPROVED_ABSENCE")
    sas.record_student_attendance(e2, "2026-03-03", "UNAPPROVED_ABSENCE")

    # Search filter finds Mariam only
    filtered = sas.list_student_attendance(program_id=prog, query="Mariam")
    assert len(filtered) == 2
    assert all(r["student"].student_id == s1 for r in filtered)

    matrix = sas.student_monthly_matrix(2026, 3, program_id=prog)
    assert len(matrix["days"]) == 31
    assert len(matrix["rows"]) == 2
    assert matrix["daily_recorded"][0] == 2
    assert matrix["daily_present"][0] == 1
    by_name = {r["student"].first_name: r for r in matrix["rows"]}
    assert by_name["Mariam"]["codes"][:2] == ["P", "L"]
    assert by_name["Omid"]["codes"][:3] == ["UA", "UA", "UA"]

    alerts = sas.low_attendance_alerts(threshold_percent=75.0, min_unapproved=3, program_id=prog)
    assert len(alerts) == 1
    assert alerts[0]["student"].first_name == "Omid"
    assert set(alerts[0]["alert_reasons"]) == {"LOW_RATE", "UNAPPROVED_LIMIT"}

    totals = sas.daily_attendance_totals("2026-03-01", "2026-03-03", program_id=prog)
    assert [t["date"] for t in totals] == ["2026-03-01", "2026-03-02", "2026-03-03"]
    assert totals[0]["TOTAL"] == 2
    assert totals[2]["UNAPPROVED_ABSENCE"] == 1
