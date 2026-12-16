"""Tests for attendance policies CRUD, overlap validation and read-only fine previews."""
import pytest
from sqlalchemy import func, select

from app import attendance_policy_service as ps
from app import student_attendance_service as sas
from app import student_relations as sr
from app import teacher_service as ts
from app.fee_models import MonthlyFeeCharge
from app.student_service import save_student


def test_policy_crud_overlap_guard_and_effective_lookup():
    p1 = ps.create_policy("2026-01-01", 5000, late_fine_minor=1000, currency_code="AFN", effective_to="2026-06-30")
    assert p1 > 0
    with pytest.raises(ps.AttendancePolicyError, match="overlap"):
        ps.create_policy("2026-06-15", 8000, currency_code="AFN")
    with pytest.raises(ps.AttendancePolicyError, match="cannot be negative"):
        ps.create_policy("2026-07-01", -100, currency_code="AFN")
    with pytest.raises(ps.AttendancePolicyError, match="3-letter"):
        ps.create_policy("2026-07-01", 1000, currency_code="AF")

    p2 = ps.create_policy("2026-07-01", 7500, late_fine_minor=1500, currency_code="AFN")
    assert ps.get_effective_policy("2026-03-15").policy_id == p1
    assert ps.get_effective_policy("2026-08-01").policy_id == p2
    assert ps.get_effective_policy("2025-12-31") is None

    ps.update_policy(p2, late_fine_minor=2000)
    assert ps.get_effective_policy("2026-08-01").late_fine_minor == 2000
    ps.close_policy(p2, "2026-12-31")
    assert ps.get_effective_policy("2026-12-31").policy_id == p2
    assert ps.get_effective_policy("2026-12-31").effective_to == "2026-12-31"


def test_fine_preview_is_strictly_read_only_and_uses_dated_policies():
    ps.create_policy("2026-01-01", 5000, late_fine_minor=1000, currency_code="AFN", effective_to="2026-01-31")
    ps.create_policy("2026-02-01", 8000, late_fine_minor=2000, currency_code="AFN")

    sid, _ = save_student({"first_name": "Tariq", "father_name": "Nadir", "admission_date": "2026-01-01"})
    prog = sr.create_program("Math")
    enr = sr.enroll_student(sid, prog, "2026-01-01")
    sas.record_student_attendance(enr, "2026-01-10", "UNAPPROVED_ABSENCE")  # 50.00
    sas.record_student_attendance(enr, "2026-01-11", "LATE")                # 10.00
    sas.record_student_attendance(enr, "2026-02-05", "UNAPPROVED_ABSENCE")  # 80.00

    tid, _ = ts.create_teacher({"first_name": "Farhad", "father_name": "Zia", "joining_date": "2026-01-01"})
    ts.record_attendance(tid, "2026-02-02", "LATE")  # 20.00

    with ps.SessionLocal() as db:
        charges_before = db.scalar(select(func.count()).select_from(MonthlyFeeCharge))

    student_preview = ps.calculate_student_fines_preview("2026-01-01", "2026-02-28")
    assert student_preview["read_only_preview"] is True
    assert student_preview["totals_by_currency"] == {"AFN": 14000}
    assert len(student_preview["rows"]) == 1
    assert student_preview["rows"][0]["unapproved_absences"] == 2
    assert student_preview["rows"][0]["late_days"] == 1

    teacher_preview = ps.calculate_teacher_fines_preview("2026-01-01", "2026-02-28")
    assert teacher_preview["read_only_preview"] is True
    assert teacher_preview["totals_by_currency"] == {"AFN": 2000}

    with ps.SessionLocal() as db:
        charges_after = db.scalar(select(func.count()).select_from(MonthlyFeeCharge))
    assert charges_before == charges_after == 0
