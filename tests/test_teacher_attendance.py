"""Tests for upgraded teacher attendance: bulk roll call, delete, breakdown, matrix, alerts, leave overlap."""
from datetime import date, timedelta

import pytest

from app import teacher_service as ts


def _make_teacher(first_name: str, joining_date: str = "2026-01-01") -> int:
    tid, _ = ts.create_teacher({
        "first_name": first_name,
        "father_name": "Karim",
        "joining_date": joining_date,
    })
    return tid


def test_teacher_bulk_roll_call_roster_delete_and_status_filter():
    t1 = _make_teacher("Noor")
    t2 = _make_teacher("Ahmad")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    with pytest.raises(ts.TeacherError, match="future"):
        ts.record_bulk_attendance([{"teacher_id": t1, "status": "PRESENT"}], tomorrow)
    with pytest.raises(ts.TeacherError, match="Duplicate"):
        ts.record_bulk_attendance([
            {"teacher_id": t1, "status": "PRESENT"},
            {"teacher_id": t1, "status": "ABSENT"},
        ], "2026-02-01")

    roster_before = ts.teacher_attendance_roster_for_date("2026-02-01")
    assert len(roster_before) == 2
    assert all(r["attendance"] is None for r in roster_before)

    saved = ts.record_bulk_attendance([
        {"teacher_id": t1, "status": "PRESENT", "remarks": "On time"},
        {"teacher_id": t2, "status": "LATE", "remarks": "Traffic"},
    ], "2026-02-01", actor="Admin")
    assert saved == 2

    only_late = ts.list_attendance(start_date="2026-02-01", end_date="2026-02-01", status="LATE")
    assert len(only_late) == 1
    assert only_late[0].teacher_id == t2

    ts.delete_attendance(only_late[0].attendance_id, actor="Admin", reason="Mistake")
    assert ts.list_attendance(teacher_id=t2, start_date="2026-02-01", end_date="2026-02-01") == []


def test_teacher_breakdown_matrix_alerts_and_leave_overlap():
    t1 = _make_teacher("Salim")
    t2 = _make_teacher("Wahid")
    ts.record_attendance(t1, "2026-03-01", "PRESENT")
    ts.record_attendance(t1, "2026-03-02", "LATE")
    ts.record_attendance(t2, "2026-03-01", "UNAPPROVED_ABSENCE")
    ts.record_attendance(t2, "2026-03-02", "UNAPPROVED_ABSENCE")
    ts.record_attendance(t2, "2026-03-03", "UNAPPROVED_ABSENCE")

    breakdown = {r["teacher"].teacher_id: r for r in ts.teacher_attendance_breakdown("2026-03-01", "2026-03-31")}
    assert breakdown[t1]["RATE_PERCENT"] == 100.0
    assert breakdown[t2]["RATE_PERCENT"] == 0.0

    matrix = ts.teacher_monthly_matrix(2026, 3)
    assert len(matrix["days"]) == 31
    by_tid = {r["teacher"].teacher_id: r for r in matrix["rows"]}
    assert by_tid[t1]["codes"][:2] == ["P", "L"]
    assert by_tid[t2]["codes"][:3] == ["UA", "UA", "UA"]

    alerts = ts.teacher_low_attendance_alerts(threshold_percent=75.0, min_unapproved=3, start_date="2026-03-01", end_date="2026-03-31")
    assert len(alerts) == 1
    assert alerts[0]["teacher"].teacher_id == t2
    assert set(alerts[0]["alert_reasons"]) == {"LOW_RATE", "UNAPPROVED_LIMIT"}

    leave_id = ts.request_leave(t1, "SICK", "2026-04-01", "2026-04-03", "Fever")
    with pytest.raises(ts.TeacherError, match="overlap"):
        ts.request_leave(t1, "EMERGENCY", "2026-04-02", "2026-04-05", "Trip")
    ts.decide_leave(leave_id, "APPROVED", "Director", "Get well")
    assert len(ts.list_attendance(teacher_id=t1, start_date="2026-04-01", end_date="2026-04-03", status="APPROVED_LEAVE")) == 3
