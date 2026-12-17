"""Teacher management reports: data accuracy and CSV/PDF export."""
import csv
from datetime import date, datetime

import pytest

from app import administrator_service as admins
from app import course_service as cs
from app import fee_service as fees
from app import finance_service as fin
from app import payroll_service as payroll
from app import teacher_reports as reports
from app import teacher_service as ts
from app.academic_models import OfferingFeePlan

PASSWORD = "Correct-Horse-1"


def _setup():
    category = cs.create_program_category("REPCAT", "Reports Category")
    program = cs.create_program("REPPRG", "Reports Program", category)
    course = cs.create_course(program, "REPCRS", "Reports Course")
    level = cs.create_level(course, "Report Level", 1)
    shift = cs.create_shift("Report Shift")
    term = cs.create_term("Report Term", "2026-01-01", "2026-12-31")
    offering = cs.create_offering(course, level, shift, term, "REPCLS", "A", "B1",
                                  "2026-01-01", "2026-12-31")
    year = fees.create_academic_year("AY-REP", date(2026, 1, 1), date(2026, 12, 31))
    plan = fees.create_fee_plan(year, "Report Plan")
    fees.add_fee_component(plan, "Tuition", "1000.00")
    teacher_id, teacher_code = ts.create_teacher({
        "first_name": "Report", "last_name": "Teacher", "father_name": "Ali",
        "phone": "0700000009", "joining_date": "2026-01-01", "commission_percent": "25",
    })
    ts.assign_teacher(offering, teacher_id, "2026-01-01", commission_percent="30")
    ts.add_qualification(teacher_id, "BSc Mathematics", institution="Nangarhar University",
                         start_year=2015, end_year=2019)
    ts.record_attendance(teacher_id, "2026-01-06", "ABSENT")
    leave_id = ts.request_leave(teacher_id, "SICK", "2026-01-20", "2026-01-21", "Flu")
    ts.decide_leave(leave_id, "APPROVED", "Director")
    from app import student_service
    student_id, _ = student_service.save_student(
        {"first_name": "Report", "father_name": "Student", "admission_date": "2026-01-01"})
    with fees.SessionLocal() as db:
        db.add(OfferingFeePlan(offering_id=offering, valid_from="2026-01-01", fee_plan_id=plan,
                               approved_by="Administrator", approved_at=datetime.now().isoformat()))
        db.commit()
    enrollment = cs.enroll_student_in_offering(student_id, offering, "2026-01-01")
    from app.fee_models import (
        MonthlyFeeCharge,
        Payment,
        PaymentAllocation,
        StudentFeeAssignment,
    )
    with fees.SessionLocal() as db:
        assignment = db.scalar(
            StudentFeeAssignment.__table__.select().with_only_columns(StudentFeeAssignment.id)
            .where(StudentFeeAssignment.enrollment_id == enrollment))
    fees.generate_monthly_charges(assignment, 2026)
    with fees.SessionLocal() as db:
        charge_id = db.scalar(
            MonthlyFeeCharge.__table__.select().with_only_columns(MonthlyFeeCharge.id)
            .where(MonthlyFeeCharge.student_fee_assignment_id == assignment,
                   MonthlyFeeCharge.billing_month == 1))
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    with fees.SessionLocal() as db:
        payment = Payment(receipt_no="REP-1", student_id=student_id,
                          paid_at=datetime(2026, 1, 15, 10, 0), amount_received="1000.00",
                          payment_method="CASH", is_void=False)
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, monthly_fee_charge_id=charge_id,
                                 allocated_amount="1000.00", created_at=datetime(2026, 1, 15, 10, 0)))
        db.commit()
    admins.create_administrator("director", PASSWORD)
    admin_id = admins.authenticate_administrator("director", PASSWORD).admin_id
    salary_id = payroll.calculate_salary(teacher_id, period_id, "tester")
    payroll.approve_salary(salary_id, admin_id, "tester")
    account = fin.create_financial_account("Report cash", "CASH", "5000", "2026-01-01")
    payroll.record_salary_payment(salary_id, account, "100.00", "2026-01-20T10:00:00",
                                  "CASH", "REP-SAL-1", "tester")
    return {
        "teacher_id": teacher_id, "teacher_code": teacher_code, "offering": offering,
        "period_id": period_id, "salary_id": salary_id, "student_id": student_id,
        "enrollment": enrollment,
    }


def test_report_definitions_cover_every_builder_once():
    codes = [code for code, _ in reports.REPORT_DEFINITIONS]
    assert len(codes) == len(set(codes)) == 15
    assert set(codes) == set(reports.REPORT_BUILDERS)
    for code, title in reports.REPORT_DEFINITIONS:
        assert title and title[0].isupper()
    with pytest.raises(reports.ReportError):
        reports.build_report("NOPE")


def test_all_reports_build_with_expected_columns_and_rows():
    data = _setup()
    period_reports = {"MONTHLY_COMMISSION", "SALARY_REGISTER", "SALARY_PAYMENTS",
                      "OUTSTANDING_SALARIES", "PAYROLL_SUMMARY"}
    teacher_reports_codes = {"TEACHER_PROFILE"}
    counts = {}
    for code, _ in reports.REPORT_DEFINITIONS:
        kwargs = {}
        if code in period_reports:
            kwargs["period_id"] = data["period_id"]
        if code in teacher_reports_codes:
            kwargs["teacher_id"] = data["teacher_id"]
        report = reports.build_report(code, **kwargs)
        assert report["title"] and report["headers"], code
        assert all(len(row) == len(report["headers"]) for row in report["rows"]), code
        counts[code] = len(report["rows"])
        if report.get("totals"):
            # Attendance uses a variable-length "Total records: N" summary row.
            assert len(report["totals"]) <= len(report["headers"]), code
            assert report["totals"][0].strip(), code
    assert counts["TEACHER_DIRECTORY"] == 1
    assert counts["TEACHER_PROFILE"] > 10
    assert counts["TEACHER_ASSIGNMENTS"] == 1
    assert counts["COMMISSION_RATES"] == 1
    assert counts["TEACHER_ATTENDANCE"] >= 1
    assert counts["TEACHER_LEAVES"] == 1
    assert counts["MONTHLY_COMMISSION"] == 1
    assert counts["SALARY_REGISTER"] == 1
    assert counts["SALARY_PAYMENTS"] == 1
    assert counts["OUTSTANDING_SALARIES"] == 1
    assert counts["QUALIFICATIONS_DOCUMENTS"] >= 1
    assert counts["PAYROLL_SUMMARY"] >= 1


def test_unknown_parameters_and_missing_period_raise_report_error():
    with pytest.raises(reports.ReportError):
        reports.build_report("MONTHLY_COMMISSION", nope=1)
    with pytest.raises(reports.ReportError):
        reports.build_report("SALARY_REGISTER", period_id=9999)
    with pytest.raises(reports.ReportError):
        reports.build_report("TEACHER_PROFILE", teacher_id=9999)
    with pytest.raises(reports.ReportError):
        reports.build_report("TEACHER_DIRECTORY", period_id=1)


def test_financial_figures_are_accurate_and_traceable():
    data = _setup()
    commission = reports.build_report("MONTHLY_COMMISSION", period_id=data["period_id"])
    row = commission["rows"][0]
    headers = commission["headers"]
    values = dict(zip(headers, row, strict=True))
    assert values["Teacher code"] == data["teacher_code"]
    assert values["Received base (AFN)"] == "1,000.00"
    assert values["Refund base (AFN)"] == "0.00"
    # 30% override on 1,000 AFN received
    assert values["Gross commission (AFN)"] == "300.00"
    assert values["Net salary (AFN)"] == "300.00"
    assert values["Status"] == "PARTIALLY_PAID"
    assert commission["totals"][-2] == "300.00"
    register = reports.build_report("SALARY_REGISTER", period_id=data["period_id"])
    assert register["rows"][0][2] == "Report Teacher"
    assert register["rows"][0][3] == "300.00" and register["rows"][0][6] == "100.00"
    payments = reports.build_report("SALARY_PAYMENTS", period_id=data["period_id"])
    assert payments["rows"][0][0] == "REP-SAL-1"
    assert payments["rows"][0][6] == "100.00" and payments["rows"][0][7] == "CONFIRMED"
    assert payments["totals"][6] == "100.00"
    outstanding = reports.build_report("OUTSTANDING_SALARIES", period_id=data["period_id"])
    assert outstanding["rows"][0][5] == "200.00"
    assert outstanding["totals"][5] == "200.00"
    summary = reports.build_report("PAYROLL_SUMMARY", period_id=data["period_id"])
    headers = summary["headers"]
    values = dict(zip(headers, summary["rows"][0], strict=True))
    assert values["Partially paid"] == "1" and values["Paid"] == "0"
    assert values["Net total (AFN)"] == "300.00"
    assert values["Paid total (AFN)"] == "100.00"
    assert values["Outstanding (AFN)"] == "200.00"


def test_csv_export_is_excel_friendly_utf8_with_header_and_totals(tmp_path):
    data = _setup()
    report = reports.build_report("TEACHER_DIRECTORY")
    target = tmp_path / "teachers.csv"
    reports.export_csv(report, str(target))
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    with open(target, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    assert rows[0][0] == report["title"]
    assert rows[0][1].startswith("as of ")
    assert rows[1] == report["headers"]
    assert len(rows) == 2 + len(report["rows"]) + (1 if report["totals"] else 0)
    assert rows[2][0] == data["teacher_code"]
    # Totals row is exported too
    commission = reports.build_report("MONTHLY_COMMISSION", period_id=data["period_id"])
    target2 = tmp_path / "commission.csv"
    reports.export_csv(commission, str(target2))
    with open(target2, newline="", encoding="utf-8-sig") as handle:
        commission_rows = list(csv.reader(handle))
    assert len(commission_rows) == 5
    assert commission_rows[1][0].startswith("Calculation formula:")
    assert "300.00" in commission_rows[-1]


def test_csv_export_escapes_commas_and_quotes(tmp_path):
    report = {"title": "T", "headers": ["A", "B"], "rows": [["x,y", 'say "hi"']], "totals": []}
    target = tmp_path / "quoted.csv"
    reports.export_csv(report, str(target))
    with open(target, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    assert rows[2] == ["x,y", 'say "hi"']


def test_pdf_export_produces_a_real_pdf(tmp_path):
    pytest.importorskip("PySide6.QtGui")
    data_setup = _setup()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    assert app is not None
    report = reports.build_report("TEACHER_DIRECTORY")
    target = tmp_path / "teachers.pdf"
    reports.export_pdf(report, str(target))
    data = target.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(data) > 1000
    report = reports.build_report("PAYROLL_SUMMARY", period_id=data_setup["period_id"])
    target2 = tmp_path / "summary.pdf"
    reports.export_pdf(report, str(target2))
    assert target2.read_bytes().startswith(b"%PDF")
