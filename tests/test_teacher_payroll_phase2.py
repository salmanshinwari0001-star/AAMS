"""Comprehensive Phase 2 tests: teacher management hardening, multi-teacher payroll, security, reports & v12 migration."""
from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal

import pytest
from PIL import Image
from sqlalchemy import create_engine, inspect, select, text

from app import administrator_service as admins
from app import course_service as cs
from app import fee_service as fees
from app import finance_service as fin
from app import payroll_service as payroll
from app import student_service
from app import teacher_reports as reports
from app import teacher_service as ts
from app.academic_models import OfferingFeePlan, TeacherAssignment
from app.finance_models import TeacherSalaryLine
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database

PASSWORD = "Strong-Phase2-Password!"


def _admin():
    admins.create_administrator("payroll_admin", PASSWORD)
    identity = admins.authenticate_administrator("payroll_admin", PASSWORD)
    return identity


def _period(start: str, end: str) -> int:
    return fin.create_financial_period(start, end)


def _account(balance: str = "100000") -> int:
    return fin.create_financial_account("Main Cash", "CASH", balance, date.today().isoformat())


def _offering_fixture(code_suffix: str = "1", monthly_fee: str = "1000.00"):
    cat = cs.create_program_category(f"P2CAT{code_suffix}", f"Category {code_suffix}")
    prg = cs.create_program(f"P2PRG{code_suffix}", f"Program {code_suffix}", cat)
    crs = cs.create_course(prg, f"P2CRS{code_suffix}", f"Course {code_suffix}")
    lvl = cs.create_level(crs, "Level 1", 1)
    shift = cs.create_shift(f"Shift {code_suffix}")
    term = cs.create_term(f"Term {code_suffix}", "2026-01-01", "2026-12-31")
    off = cs.create_offering(
        crs, lvl, shift, term, f"P2OFF{code_suffix}", "A", "B1", "2026-01-01", "2026-12-31"
    )
    year = fees.create_academic_year(f"AY-P2-{code_suffix}", date(2026, 1, 1), date(2026, 12, 31))
    plan = fees.create_fee_plan(year, f"Plan {code_suffix}")
    fees.add_fee_component(plan, "Tuition", monthly_fee)
    with fees.SessionLocal() as db:
        db.add(
            OfferingFeePlan(
                offering_id=off,
                valid_from="2026-01-01",
                fee_plan_id=plan,
                approved_by="Administrator",
                approved_at=datetime.now().isoformat(),
            )
        )
        db.commit()
    return crs, off, plan


def _enroll_and_charge(offering_id: int, first_name: str = "Ahmad", month: int = 1):
    student_id, _ = student_service.save_student(
        {"first_name": first_name, "father_name": "Father", "admission_date": "2026-01-01"}
    )
    enrollment_id = cs.enroll_student_in_offering(student_id, offering_id, "2026-01-01")
    with fees.SessionLocal() as db:
        from app.fee_models import StudentFeeAssignment

        sfa_id = db.scalar(
            select(StudentFeeAssignment.id).where(StudentFeeAssignment.enrollment_id == enrollment_id)
        )
    fees.generate_monthly_charges(sfa_id, 2026)
    with fees.SessionLocal() as db:
        from app.fee_models import MonthlyFeeCharge

        charge = db.scalar(
            select(MonthlyFeeCharge).where(
                MonthlyFeeCharge.student_fee_assignment_id == sfa_id,
                MonthlyFeeCharge.billing_month == month,
            )
        )
    return student_id, enrollment_id, charge.id


def _pay_charge(student_id: int, charge_id: int, amount: str, when: datetime):
    from app.fee_models import Payment, PaymentAllocation

    with fees.SessionLocal() as db:
        row = Payment(
            receipt_no=f"P2-{student_id}-{when.timestamp()}",
            student_id=student_id,
            paid_at=when,
            amount_received=Decimal(amount),
            payment_method="CASH",
            is_void=False,
        )
        db.add(row)
        db.flush()
        alloc = PaymentAllocation(
            payment_id=row.id,
            monthly_fee_charge_id=charge_id,
            allocated_amount=Decimal(amount),
            created_at=when,
        )
        db.add(alloc)
        db.flush()
        payment_id, alloc_id = row.id, alloc.id
        db.commit()
    return payment_id, alloc_id


def test_teacher_salary_type_and_national_id_masking():
    t_id, _ = ts.create_teacher({
        "first_name": "Karim",
        "last_name": "Noor",
        "joining_date": "2026-01-01",
        "national_id": "1398-0412-99881",
        "salary_type": "HYBRID",
        "commission_percent": "20",
    })
    teacher = ts.get_teacher(t_id)
    assert teacher.salary_type == "HYBRID"
    assert ts.mask_national_id(teacher.national_id).endswith("9881")
    assert "1398-0412" not in ts.mask_national_id(teacher.national_id)
    assert ts.mask_national_id("12") == "**"
    assert ts.mask_national_id(None) == ""

    ts.update_teacher(t_id, {"salary_type": "FIXED"})
    assert ts.get_teacher(t_id).salary_type == "FIXED"

    with pytest.raises(ValueError):
        ts.create_teacher({
            "first_name": "Bad",
            "joining_date": "2026-01-01",
            "salary_type": "HOURLY",
        })


def test_teacher_photo_lifecycle_and_safety(tmp_path):
    t_id, _ = ts.create_teacher({"first_name": "Photo", "joining_date": "2026-01-01"})
    img_path = tmp_path / "portrait.png"
    Image.new("RGB", (16, 16), (40, 120, 200)).save(img_path)

    saved = ts.set_teacher_photo(t_id, img_path)
    assert saved.is_file()
    assert ts.teacher_photo_path(t_id) == saved

    bad_file = tmp_path / "script.exe"
    bad_file.write_bytes(b"MZ")
    with pytest.raises(ts.TeacherError):
        ts.set_teacher_photo(t_id, bad_file)

    ts.clear_teacher_photo(t_id)
    assert ts.teacher_photo_path(t_id) is None
    assert not saved.exists()


def test_multi_offering_and_schedule_query():
    _c1, off1, _ = _offering_fixture("S1")
    _c2, off2, _ = _offering_fixture("S2")
    t_id, _ = ts.create_teacher({"first_name": "Sched", "joining_date": "2026-01-01", "commission_percent": "25"})
    ts.assign_teacher(off1, t_id, "2026-01-01")
    ts.assign_teacher(off2, t_id, "2026-01-01")
    r1 = cs.create_classroom("RM101", "Room 101")
    r2 = cs.create_classroom("RM202", "Room 202")
    cs.add_schedule(off1, 0, "08:00", "09:30", "2026-01-01", room_id=r1)
    cs.add_schedule(off2, 2, "10:00", "11:30", "2026-01-01", room_id=r2)

    sched = ts.teacher_schedule(t_id, on_date="2026-06-01")
    assert len(sched) == 2
    assert sched[0]["room_name"] == "Room 101"
    assert sched[1]["room_name"] == "Room 202"


def test_multi_teacher_split_future_rate_hike_and_update_guard():
    _crs, off, _ = _offering_fixture("MT")
    t1, _ = ts.create_teacher({"first_name": "T1", "joining_date": "2026-01-01", "commission_percent": "60"})
    t2, _ = ts.create_teacher({"first_name": "T2", "joining_date": "2026-01-01", "commission_percent": "40"})
    a1 = ts.assign_teacher(off, t1, "2026-01-01")
    ts.assign_teacher(off, t2, "2026-01-01")

    # Future rate hike that would push combined offering rate past 100% is rejected
    with pytest.raises(ts.TeacherError):
        ts.set_teacher_commission(t1, "70", effective_from="2026-06-01")

    # Individual override hike past 100% is rejected
    with pytest.raises(ts.TeacherError):
        ts.update_assignment_rate(a1, "65")

    # Paid fee splits 60% / 40% (never 100% to each)
    period_id = _period("2026-01-01", "2026-01-31")
    student_id, _, charge_id = _enroll_and_charge(off)
    _pay_charge(student_id, charge_id, "1000.00", datetime(2026, 1, 10, 9, 0))
    s1 = payroll.calculate_salary(t1, period_id)
    s2 = payroll.calculate_salary(t2, period_id)
    assert payroll.salary_detail(s1)["salary"].gross_commission_minor == 60000
    assert payroll.salary_detail(s2)["salary"].gross_commission_minor == 40000


def test_legacy_assignment_coexists_and_persists_legacy_fk():
    _crs, off, _ = _offering_fixture("LG")
    t_id, _ = ts.create_teacher({"first_name": "Legacy", "joining_date": "2026-01-01", "commission_percent": "25"})
    t_other, _ = ts.create_teacher({"first_name": "Other", "joining_date": "2026-01-01", "commission_percent": "80"})
    student_id, enrollment_id, charge_id = _enroll_and_charge(off)
    with fees.SessionLocal.begin() as db:
        leg = TeacherAssignment(
            teacher_id=t_id,
            enrollment_id=enrollment_id,
            assigned_from="2026-01-01",
            assigned_to=None,
            commission_basis_points=3000,
            created_at="2026-01-01T00:00:00+00:00",
        )
        db.add(leg)
        db.flush()
        legacy_id = leg.assignment_id

    # Combined 30% legacy + 80% new offering assignment = 110% -> blocked!
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(off, t_other, "2026-01-01")

    period_id = _period("2026-01-01", "2026-01-31")
    _pay_charge(student_id, charge_id, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(t_id, period_id)
    with fees.SessionLocal() as db:
        line = db.scalar(select(TeacherSalaryLine).where(TeacherSalaryLine.salary_id == salary_id))
        assert line is not None
        assert line.teacher_assignment_id is None
        assert line.legacy_assignment_id == legacy_id
        assert line.commission_minor == 30000


def test_unpaid_partial_payment_and_refund_deduction():
    _crs, off, _ = _offering_fixture("PR")
    t_id, _ = ts.create_teacher({"first_name": "Partial", "joining_date": "2026-01-01", "commission_percent": "30"})
    ts.assign_teacher(off, t_id, "2026-01-01")
    student_id, _, charge_id = _enroll_and_charge(off)
    period_id = _period("2026-01-01", "2026-01-31")
    admin = _admin()
    account_id = _account("50000")

    # Unpaid charge produces 0 commission
    preview0 = payroll.preview_salary(t_id, period_id)
    assert preview0["gross_commission_minor"] == 0

    # Partial payment of 400 AFN earns 30% = 120 AFN (12000 pul)
    pay_id, alloc_id = _pay_charge(student_id, charge_id, "400.00", datetime(2026, 1, 10, 9, 0))
    salary_id = payroll.calculate_salary(t_id, period_id)
    s = payroll.salary_detail(salary_id)["salary"]
    assert s.gross_commission_minor == 12000
    assert s.refund_deduction_minor == 0

    # Refund 100 AFN -> 30 AFN (3000 pul) deduction, net gross = 9000 pul
    refund_id = fin.request_refund(pay_id, "100.00", "Partial refund", "tester")
    fin.approve_refund(refund_id, account_id, admin.admin_id, "2026-01-20T10:00:00", [(alloc_id, "100.00")], "tester")
    payroll.calculate_salary(t_id, period_id)
    s_after = payroll.salary_detail(salary_id)["salary"]
    assert s_after.refund_deduction_minor == 3000
    assert s_after.gross_commission_minor == 9000
    assert s_after.net_salary_minor == 9000


def test_authorized_lifecycle_receipt_filters_and_reports(tmp_path):
    crs, off, _ = _offering_fixture("WF")
    t_id, t_code = ts.create_teacher({
        "first_name": "Zabi",
        "last_name": "Safi",
        "joining_date": "2026-01-01",
        "national_id": "1400-1111-4321",
        "commission_percent": "25",
    })
    ts.assign_teacher(off, t_id, "2026-01-01")
    student_id, _, charge_id = _enroll_and_charge(off)
    period_id = _period("2026-01-01", "2026-01-31")
    _pay_charge(student_id, charge_id, "1000.00", datetime(2026, 1, 12, 9, 0))
    account_id = _account("50000")
    admin = _admin()

    salary_id = payroll.calculate_salary(t_id, period_id)
    # Wrong password rejected
    admins.logout()
    with pytest.raises(admins.AdministrationError):
        payroll.approve_salary_authorized(salary_id, username=admin.username, password="wrong-password")

    # Approve via password credential
    payroll.approve_salary_authorized(salary_id, username=admin.username, password=PASSWORD)
    # Protected from silent overwrite
    with pytest.raises(payroll.PayrollError):
        payroll.calculate_salary(t_id, period_id)

    # Session enforcement guard rejects unauthenticated direct call
    admins.set_session_enforcement(True)
    try:
        with pytest.raises(admins.AdministrationError):
            payroll.record_salary_payment(
                salary_id, account_id, "100.00", "2026-01-25T10:00:00", "CASH", "RCP-FAIL"
            )
        # Authenticate & pay via authorized wrapper
        admins.login(admin.username, PASSWORD)
        pay_id = payroll.record_salary_payment_authorized(
            salary_id, account_id, "250.00", "2026-01-25T10:00:00", "CASH", "RCP-P2-1"
        )
    finally:
        admins.set_session_enforcement(False)

    # Receipt metadata + HTML XSS safety
    receipt = payroll.salary_receipt(pay_id)
    assert receipt["receipt_no"] == "RCP-P2-1"
    assert receipt["payment_amount_minor"] == 25000
    assert receipt["outstanding_minor"] == 0
    assert receipt["period_label"] == "2026-01-01 .. 2026-01-31"
    html = payroll.format_salary_receipt_html(receipt)
    assert "RCP-P2-1" in html and "250.00" in html

    # Filtered search by code, course, status
    found = payroll.list_salaries_filtered(
        period_id=period_id, teacher_query=t_code, course_id=crs, status="PAID"
    )
    assert [s.salary_id for s in found] == [salary_id]
    assert payroll.list_salaries_filtered(teacher_query="NO_MATCH") == []

    # Financial summary filters by FinancialPeriod overlap (not calculated_at)
    summary = fin.financial_summary("2026-01-01", "2026-01-31")
    assert summary["salary_recognized_minor"] == 25000
    summary_other = fin.financial_summary("2025-01-01", "2025-01-31")
    assert summary_other["salary_recognized_minor"] == 0

    # All 15 reports run cleanly; profile masks national_id; formula present; CSV injection escaped
    for code, _title in reports.REPORT_DEFINITIONS:
        kwargs = {}
        if code == "TEACHER_PROFILE":
            kwargs["teacher_id"] = t_id
        elif code == "MONTHLY_COMMISSION":
            kwargs["period_id"] = period_id
        rep = reports.build_report(code, **kwargs)
        assert rep["headers"]
        if code in ("MONTHLY_COMMISSION", "SALARY_REGISTER", "PAYROLL_SUMMARY"):
            assert rep.get("formula")
        if code == "TEACHER_PROFILE":
            joined = " ".join(" ".join(r) for r in rep["rows"])
            assert "1400-1111" not in joined
            assert "4321" in joined

    evil_csv = tmp_path / "safe.csv"
    reports.export_csv(
        {"title": "T", "headers": ["H"], "rows": [["=CMD()"], ["+SUM(1,2)"]], "totals": []},
        str(evil_csv),
    )
    with open(evil_csv, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert rows[2][0].startswith("'=")
    assert rows[3][0].startswith("'+")


def test_migration_v11_to_v12_preserves_data_and_is_idempotent():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine, target_version=11) == 11
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO teachers(teacher_id, teacher_code, first_name, joining_date, status, created_at, updated_at) "
                "VALUES (1, 'TCH-0001', 'Tariq', '2026-01-01', 'Active', 'x', 'x')"
            ))
            conn.execute(text(
                "INSERT INTO financial_periods(period_id, period_start, period_end, status) "
                "VALUES (1, '2026-01-01', '2026-01-31', 'OPEN')"
            ))
            conn.execute(text(
                "INSERT INTO teacher_salaries(salary_id, teacher_id, period_id, commission_basis_points, "
                "gross_commission_minor, fine_minor, adjustment_minor, net_salary_minor, status, calculated_at) "
                "VALUES (1, 1, 1, 2500, 10000, 0, 0, 10000, 'DRAFT', '2026-01-31T00:00:00')"
            ))

        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 14
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 14

        insp = inspect(engine)
        assert {"photo_path", "salary_type"} <= {c["name"] for c in insp.get_columns("teachers")}
        assert "refund_deduction_minor" in {c["name"] for c in insp.get_columns("teacher_salaries")}
        assert "legacy_assignment_id" in {c["name"] for c in insp.get_columns("teacher_salary_lines")}

        with engine.connect() as conn:
            row = conn.execute(text("SELECT salary_type FROM teachers WHERE teacher_id=1")).one()
            assert row.salary_type == "COMMISSION"
            sal = conn.execute(text("SELECT refund_deduction_minor, net_salary_minor FROM teacher_salaries WHERE salary_id=1")).one()
            assert tuple(sal) == (0, 10000)
    finally:
        engine.dispose()
