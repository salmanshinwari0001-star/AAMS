"""Phase 3 comprehensive tests: Afghan Solar Hijri calendar, fees, payments, credits,
adjustments, accounting reconciliation, OPEN->REVIEW->APPROVED->CLOSED closing,
13 traceable reports, v12->v13 migration, and UI password-prompt security."""
from __future__ import annotations

import ast
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app import administrator_service as admins
from app import calendar_utils
from app import course_service as cs
from app import fee_service as fees
from app import finance_reports as reports
from app import finance_service as fin
from app import payroll_service as payroll
from app import teacher_service as ts
from app.academic_models import OfferingFeePlan
from app.fee_models import (
    MonthlyFeeCharge,
    Payment,
    PaymentAllocation,
    StudentFeeAssignment,
)
from app.finance_models import (
    CashMovement,
    FinancialCloseSnapshot,
    FinancialPeriod,
)
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database
from app.models import AuditLog
from app.student_service import save_student


# --------------------------------------------------------------------------- 1. Solar Hijri Calendar
def test_solar_hijri_round_trip_and_leap_year_boundaries():
    # Exact Nowruz boundaries (Jalali leap years 1399 and 1403 have 30 Esfand/Hoot days).
    assert calendar_utils.gregorian_to_solar_hijri(date(2024, 3, 19)) == (1402, 12, 29)
    assert calendar_utils.gregorian_to_solar_hijri(date(2024, 3, 20)) == (1403, 1, 1)
    assert calendar_utils.gregorian_to_solar_hijri(date(2025, 3, 20)) == (1403, 12, 30)
    assert calendar_utils.gregorian_to_solar_hijri(date(2025, 3, 21)) == (1404, 1, 1)
    assert calendar_utils.gregorian_to_solar_hijri(date(2026, 3, 20)) == (1404, 12, 29)
    assert calendar_utils.gregorian_to_solar_hijri(date(2026, 3, 21)) == (1405, 1, 1)

    assert calendar_utils.is_solar_hijri_leap_year(1399) is True
    assert calendar_utils.is_solar_hijri_leap_year(1403) is True
    assert calendar_utils.is_solar_hijri_leap_year(1402) is False
    assert calendar_utils.is_solar_hijri_leap_year(1404) is False
    assert calendar_utils.solar_hijri_month_days(1403, 12) == 30
    assert calendar_utils.solar_hijri_month_days(1404, 12) == 29

    # Round-trip every single day across 10 years (2018-01-01 .. 2027-12-31).
    cursor = date(2018, 1, 1)
    end = date(2027, 12, 31)
    while cursor <= end:
        sy, sm, sd = calendar_utils.gregorian_to_solar_hijri(cursor)
        assert calendar_utils.solar_hijri_to_gregorian(sy, sm, sd) == cursor
        cursor += timedelta(days=1)

    assert calendar_utils.solar_hijri_month_name(1, "en") == "Hamal"
    assert calendar_utils.solar_hijri_month_name(1, "fa") == "حمل"
    assert calendar_utils.solar_hijri_month_name(1, "ps") == "وری"
    start_g, end_g = calendar_utils.solar_hijri_year_bounds(1404)
    assert start_g == date(2025, 3, 21)
    assert end_g == date(2026, 3, 20)
    dual = calendar_utils.format_dual_date("2026-03-21T09:15:00")
    assert "2026-03-21" in dual and "1405-01-01" in dual and "SH" in dual


# --------------------------------------------------------------------------- 2. Fees, Credits, Duplicate Refs & Void
def _setup_student_with_two_charges(code_suffix: str, monthly_amount: str = "1000.00"):
    sid, _ = save_student({
        "first_name": f"Ahm<{code_suffix}>",
        "last_name": "Kareem",
        "father_name": "Noor",
        "admission_date": "2026-01-01",
    })
    ay = fees.create_academic_year(f"AY-{code_suffix}", date(2026, 1, 1), date(2026, 12, 31), True)
    plan = fees.create_fee_plan(ay, f"Plan {code_suffix}")
    fees.add_fee_component(plan, "Tuition", monthly_amount, "MONTHLY")
    assignment = fees.assign_plan(sid, plan, 1, 2)
    assert fees.generate_monthly_charges(assignment, 2026) == 2
    rows = [r for r in fees.monthly_ledger()["rows"] if r["student_id"] == sid]
    rows.sort(key=lambda r: (r["year"], r["month"]))
    return sid, ay, assignment, rows[0]["charge_id"], rows[1]["charge_id"]


def test_payments_credits_adjustments_duplicate_ref_and_void_reconciliation():
    cash_id = fin.create_financial_account("Main Cash", "CASH", "0.00", "2026-01-01")
    bank_id = fin.create_financial_account("Azizi Bank", "BANK", "0.00", "2026-01-01")
    sid, ay, assignment, c1, c2 = _setup_student_with_two_charges("P3A", "1000.00")

    # Apply discount, waiver, and scholarship (all supported after Migration 13).
    fees.add_adjustment(assignment, "100.00", "Sibling discount", "DISCOUNT", c1, "Director")
    fees.add_adjustment(assignment, "50.00", "Late-join waiver", "WAIVER", c1, "Director")
    fees.add_adjustment(assignment, "200.00", "Merit scholarship", "SCHOLARSHIP", c2, "Director")
    # Net due: c1 = 850.00, c2 = 800.00.

    # Partial payment + second payment across both charges + atomic CashMovement.
    p1, _ = fees.record_payment(
        sid, "350.00", {c1: "350.00"}, "CASH",
        reference_no="", account_id=cash_id, paid_at=datetime(2026, 1, 5, 10, 0),
    )
    p2, _ = fees.record_payment(
        sid, "700.00", {c1: "500.00", c2: "200.00"}, "BANK",
        reference_no="BNK-1001", account_id=bank_id, paid_at=datetime(2026, 1, 6, 11, 0),
    )
    # Duplicate (method, reference_no) is blocked (case/whitespace insensitive).
    with pytest.raises(fees.FeeError, match="[Dd]uplicate"):
        fees.record_payment(
            sid, "100.00", {c2: "100.00"}, "BANK",
            reference_no="  bnk-1001  ", account_id=bank_id, paid_at=datetime(2026, 1, 7, 10, 0),
        )
    # Same ref allowed on a DIFFERENT method.
    p3_credit, _ = fees.record_payment(
        sid, "600.00", {}, "MOBILE",
        reference_no="BNK-1001", account_id=bank_id, allow_unallocated=True,
        paid_at=datetime(2026, 1, 8, 12, 0),
    )
    assert fees.student_unapplied_credit(sid) == Decimal("600.00")

    # Allocate unallocated advance credit to charge 2 -> exact zero balance!
    fees.allocate_payment_credit(p3_credit, {c2: "600.00"})
    assert fees.student_unapplied_credit(sid) == Decimal("0.00")
    ledger = fees.monthly_ledger(academic_year_id=ay)
    stu_rows = [r for r in ledger["rows"] if r["student_id"] == sid]
    assert sum((r["balance"] for r in stu_rows), Decimal("0.00")) == Decimal("0.00")
    assert all(r["status"] == "Paid" for r in stu_rows)
    assert stu_rows[0]["solar_hijri_due"]

    # Receipt HTML escapes untrusted characters in student name.
    html = fees.format_payment_receipt_html(fees.payment_receipt(p2))
    assert "<P3A>" not in html and "&lt;P3A&gt;" in html

    # Void p1 -> CashMovement voided + AuditLog written + c1 balance reopens by 350.00.
    fees.void_payment(p1, actor="cashier", reason="Entered in error")
    with fees.SessionLocal() as db:
        pay = db.get(Payment, p1)
        assert pay.is_void is True
        mov = db.scalar(select(CashMovement).where(CashMovement.source_type == "PAYMENT", CashMovement.source_id == str(p1)))
        assert mov.status == "VOID"
        aud = db.scalar(select(AuditLog).where(AuditLog.action_type == "FEE_VOID", AuditLog.entity_id == str(p1)))
        assert aud is not None
    assert sum((r["balance"] for r in fees.monthly_ledger()["rows"] if r["student_id"] == sid), Decimal("0.00")) == Decimal("350.00")

    # Reusing a reference number after the previous receipt was voided is permitted.
    p_reuse, _ = fees.record_payment(
        sid, "100.00", {c1: "100.00"}, "CASH",
        reference_no="CASH-DUP", account_id=cash_id, paid_at=datetime(2026, 1, 9, 10, 0),
    )
    fees.void_payment(p_reuse, actor="cashier", reason="Retry")
    p_reuse2, _ = fees.record_payment(
        sid, "100.00", {c1: "100.00"}, "CASH",
        reference_no="CASH-DUP", account_id=cash_id, paid_at=datetime(2026, 1, 9, 11, 0),
    )
    assert p_reuse2 != p_reuse

    # Fee dashboard summary reconciles with ledger.
    dash = fees.fee_dashboard_summary(academic_year_id=ay)
    assert dash["outstanding_balance"] == Decimal("250.00")
    assert dash["unallocated_credit"] == Decimal("0.00")
    assert dash["student_count"] == 1
    assert dash["charge_count"] == 2


# --------------------------------------------------------------------------- 3. Full Reconciliation & 13 Reports
def test_full_accounting_reconciliation_and_all_13_reports(tmp_path):
    admin_id = admins.create_administrator("director", "StrongPass!9")
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    cash_id = fin.create_financial_account("Cash Box", "CASH", "500.00", "2026-01-01")
    bank_id = fin.create_financial_account("Bank Main", "BANK", "1000.00", "2026-01-01")
    cat_id = fin.create_expense_category("UTIL", "Utilities")

    # Course + teacher with 20% commission rate.
    pcat_id = cs.create_program_category("P3CAT", "Languages")
    prog_id = cs.create_program("ENG", "English", pcat_id)
    crs_id = cs.create_course(prog_id, "E1", "Level 1", 6, "MONTH")
    lvl_id = cs.create_level(crs_id, "Level 1", 1)
    shift_id = cs.create_shift("Morning")
    term_id = cs.create_term("Term 1", "2026-01-01", "2026-06-30")
    off_id = cs.create_offering(crs_id, lvl_id, shift_id, term_id, "E1M", "A", "B1", "2026-01-01", "2026-06-30")
    teacher_id, _ = ts.create_teacher({
        "first_name": "Salma", "joining_date": "2026-01-01", "commission_percent": "20",
    })
    ts.assign_teacher(off_id, teacher_id, "2026-01-01")

    ay = fees.create_academic_year("1404", date(2026, 1, 1), date(2026, 12, 31), True)
    plan = fees.create_fee_plan(ay, "Standard")
    fees.add_fee_component(plan, "Tuition", "1000.00", "MONTHLY")
    with fees.SessionLocal.begin() as db:
        db.add(OfferingFeePlan(
            offering_id=off_id,
            valid_from="2026-01-01",
            fee_plan_id=plan,
            approved_by="Director",
            approved_at="2026-01-01T00:00:00",
        ))
    sid, _ = save_student({"first_name": "Zara", "father_name": "Omid", "admission_date": "2026-01-01"})
    enrollment_id = cs.enroll_student_in_offering(sid, off_id, "2026-01-01")
    with fees.SessionLocal() as db:
        assignment = db.scalar(select(StudentFeeAssignment.id).where(StudentFeeAssignment.enrollment_id == enrollment_id))
    fees.generate_monthly_charges(assignment, 2026)
    with fees.SessionLocal() as db:
        charge_id = db.scalar(
            select(MonthlyFeeCharge.id).where(
                MonthlyFeeCharge.student_fee_assignment_id == assignment,
                MonthlyFeeCharge.billing_month == 1,
            )
        )

    # Discount 100 AFN -> net due 900 AFN.
    fees.add_adjustment(assignment, "100.00", "Early bird", "DISCOUNT", charge_id, "Director")
    # Cash payment 500 AFN (allocated to charge) + Bank payment 600 AFN (400 allocated + 200 advance credit).
    p_cash, _ = fees.record_payment(
        sid, "500.00", {charge_id: "500.00"}, "CASH",
        account_id=cash_id, paid_at=datetime(2026, 1, 5, 10, 0),
    )
    _p_bank, _ = fees.record_payment(
        sid, "600.00", {charge_id: "400.00"}, "BANK",
        reference_no="TRF-900", account_id=bank_id, allow_unallocated=True,
        paid_at=datetime(2026, 1, 6, 10, 0),
    )
    with fees.SessionLocal() as db:
        cash_alloc_id = db.scalar(select(PaymentAllocation.id).where(PaymentAllocation.payment_id == p_cash))

    # Other income 300 AFN into Cash; Approved expense 250 AFN (only 150 paid from Cash).
    fin.record_other_income("Books", "300.00", "2026-01-07T09:00:00", cash_id, "cashier", "Workbook sale")
    exp_id = fin.create_expense(cat_id, "250.00", "2026-01-08", "Electricity bill", actor="cashier", status="APPROVED")
    fin.record_expense_payment(exp_id, cash_id, "150.00", "2026-01-09T10:00:00", "CASH", actor="cashier")

    # Transfer 200 AFN CASH -> BANK (MUST NOT affect net cash movement or P&L!).
    fin.transfer_between_accounts(cash_id, bank_id, "200.00", "2026-01-10T10:00:00", actor="cashier")

    # Refund 100 AFN from cash payment (paid from Cash).
    ref_id = fin.request_refund(p_cash, "100.00", "Partial refund", "cashier")
    fin.approve_refund(ref_id, cash_id, admin_id, "2026-01-12T10:00:00", [(cash_alloc_id, "100.00")], "director")

    # Teacher salary: (500 + 400 - 100) * 20% = 800 * 0.20 = 160 AFN (16000 pul); pay 100 AFN from Bank.
    sal_id = payroll.calculate_salary(teacher_id, period_id, "payroll")
    payroll.approve_salary(sal_id, admin_id, "director")
    payroll.record_salary_payment(sal_id, bank_id, "100.00", "2026-01-20T10:00:00", "BANK", "SAL-RCP-1", actor="director")

    # Exact hand-calculated reconciliation (in pul = AFN * 100):
    summary = fin.financial_summary("2026-01-01", "2026-01-31")
    assert summary["total_charges_minor"] == 100000
    assert summary["total_discounts_minor"] == 10000
    assert summary["cash_collected_minor"] == 50000
    assert summary["bank_collected_minor"] == 60000
    assert summary["other_method_collected_minor"] == 0
    assert summary["unallocated_credit_minor"] == 20000
    assert summary["fee_income_minor"] == 110000
    assert summary["other_income_minor"] == 30000
    assert summary["refunds_minor"] == 10000
    assert summary["expenses_minor"] == 25000
    assert summary["salary_recognized_minor"] == 16000
    assert summary["salary_paid_minor"] == 10000
    # Net cash movement (excl. transfers): (500+600+300) - (150+100+100) = 1400 - 350 = 1050 AFN.
    assert summary["net_cash_movement_minor"] == 105000
    # Cash + Bank balance: opening (500+1000) + net_cash_movement (1050) = 2550 AFN (clearly != profit!).
    assert summary["cash_bank_balance_minor"] == 255000
    # Profit/Loss = fee_income(1100) + other_income(300) - refunds(100) - expenses(250) - salary_recognized(160) = 890 AFN.
    assert summary["profit_loss_minor"] == 89000
    assert summary["cash_bank_balance_minor"] != summary["profit_loss_minor"]

    # Every single one of the 13 reports executes and reconciles cleanly.
    codes = [code for code, _ in reports.REPORT_DEFINITIONS]
    assert len(codes) == 13
    for code in codes:
        if code == "DAILY_COLLECTION":
            rep = reports.build_report(code, target_date="2026-01-05")
            assert "500.00" in rep["totals"]
        elif code in ("CASH_ACCOUNT_STATEMENT",):
            rep = reports.build_report(code, start_date="2026-01-01", end_date="2026-01-31")
            # Cash: 500 + 500 + 300 - 150 - 200 - 100 = 850.00
            assert rep["totals"][-1] == "850.00"
        elif code in ("BANK_ACCOUNT_STATEMENT",):
            rep = reports.build_report(code, start_date="2026-01-01", end_date="2026-01-31")
            # Bank: 1000 + 600 + 200 - 100 = 1700.00
            assert rep["totals"][-1] == "1,700.00"
        elif code == "INCOME_EXPENSE_SUMMARY":
            rep = reports.build_report(code, start_date="2026-01-01", end_date="2026-01-31")
            assert rep["totals"][1] == "890.00"
        elif code in ("MONTHLY_COLLECTION", "EXPENSES"):
            rep = reports.build_report(code, start_date="2026-01-01", end_date="2026-01-31")
            assert len(rep["rows"]) >= 1
        elif code in ("DISCOUNTS_WAIVERS", "REFUNDS", "FINANCIAL_AUDIT_REPORT"):
            # Recorded with live created_at / action_date timestamps rather than historical billing month.
            rep = reports.build_report(code, start_date="2026-01-01", end_date=date.today().isoformat())
            assert len(rep["rows"]) >= 1
        else:
            rep = reports.build_report(code)
            assert rep["title"] and rep["headers"]

    # Audit events logged for period & expense category creation.
    audit_rep = reports.build_report("FINANCIAL_AUDIT_REPORT", start_date="2026-01-01", end_date="2026-12-31")
    actions = {r[2] for r in audit_rep["rows"]}
    assert "CREATE_FINANCIAL_PERIOD" in actions
    assert "CREATE_EXPENSE_CATEGORY" in actions

    # CSV export neutralizes formula injection.
    unsafe = {"title": "=SUM(A1)", "headers": ["Name"], "rows": [["=CMD()"], ["+1+1"]], "totals": [], "formula": "x", "as_of": "today"}
    out = reports.export_csv(unsafe, str(tmp_path / "safe.csv"))
    content = Path(out).read_text(encoding="utf-8-sig")
    assert "'=SUM(A1)" in content and "'=CMD()" in content and "'+1+1" in content


# --------------------------------------------------------------------------- 4. OPEN -> REVIEW -> APPROVED -> CLOSED
def test_period_workflow_freezes_and_return_to_open_and_corrections():
    admin_id = admins.create_administrator("director", "StrongPass!9")
    p1 = fin.create_financial_period("2026-01-01", "2026-01-31")
    fin.create_financial_period("2026-02-01", "2026-02-28")
    cash_id = fin.create_financial_account("Cash", "CASH", "500.00", "2026-01-01")
    bank_id = fin.create_financial_account("Bank", "BANK", "500.00", "2026-01-01")
    cat_id = fin.create_expense_category("OPS", "Operations")
    sid, _, _assignment, c1, _ = _setup_student_with_two_charges("LCK", "500.00")

    fin.submit_period_for_review(p1, "accountant")
    # REVIEW blocks ordinary writes across both fee_service and finance_service!
    with pytest.raises(fees.FeeError, match="REVIEW|closed|locked"):
        fees.record_payment(sid, "500.00", {c1: "500.00"}, "CASH", account_id=cash_id, paid_at=datetime(2026, 1, 10, 9, 0))
    with pytest.raises(fin.FinanceError, match="REVIEW"):
        fin.record_other_income("Fee", "10.00", "2026-01-10T09:00:00", cash_id, "accountant")
    with pytest.raises(fin.FinanceError, match="REVIEW"):
        fin.create_expense(cat_id, "10.00", "2026-01-10", "Paper", actor="accountant")
    with pytest.raises(fin.FinanceError, match="REVIEW"):
        fin.transfer_between_accounts(cash_id, bank_id, "10.00", "2026-01-10T09:00:00", actor="accountant")

    # Approve REVIEW -> APPROVED (records approver & timestamp; still frozen!).
    fin.approve_financial_period_authorized(p1, "director", "StrongPass!9")
    with fees.SessionLocal() as db:
        per = db.get(FinancialPeriod, p1)
        assert per.status == "APPROVED" and per.approved_by_admin_id == admin_id and per.approved_at
    with pytest.raises(fin.FinanceError, match="APPROVED"):
        fin.record_other_income("Fee", "10.00", "2026-01-10T09:00:00", cash_id, "accountant")

    # Return APPROVED -> OPEN requires reason and re-enables posting.
    with pytest.raises(fin.FinanceError, match="reason"):
        fin.return_period_to_open(p1, "   ", username="director", password="StrongPass!9")
    fin.return_period_to_open(p1, "Found missed January receipt", username="director", password="StrongPass!9")
    pay_id, _ = fees.record_payment(sid, "500.00", {c1: "500.00"}, "BANK", account_id=bank_id, paid_at=datetime(2026, 1, 15, 9, 0))
    inc_id = fin.record_other_income("Bank interest", "100.00", "2026-01-16T09:00:00", bank_id, "accountant")

    # Full path: OPEN -> REVIEW -> APPROVED -> CLOSED.
    fin.submit_period_for_review(p1, "accountant")
    fin.approve_financial_period_authorized(p1, "director", "StrongPass!9")
    fin.close_financial_period_authorized(p1, "director", "StrongPass!9")
    with fees.SessionLocal() as db:
        snap1 = db.scalar(select(FinancialCloseSnapshot).where(FinancialCloseSnapshot.period_id == p1, FinancialCloseSnapshot.generation == 1))
        assert snap1 is not None and snap1.bank_minor == 110000

    # Voiding a payment in a CLOSED period is rejected.
    with pytest.raises(fees.FeeError, match="CLOSED"):
        fees.void_payment(pay_id, actor="director", reason="Too late")

    # Post bank-side correction in February targeting January bank income; Feb summary picks it up.
    fin.post_financial_correction(
        "OTHER_INCOME", inc_id, "OTHER_INCOME", "50.00",
        correction_type="ADJUSTMENT", reason="Bank interest understated",
        approved_by="director", posted_on="2026-02-05",
        username="director", password="StrongPass!9",
    )
    feb_summary = fin.financial_summary("2026-02-01", "2026-02-28")
    assert feb_summary["other_income_minor"] == 5000
    assert feb_summary["profit_loss_minor"] == 5000
    assert feb_summary["cash_bank_balance_minor"] == 165000
    # Reopen January, add a genuine January restatement, re-review/re-approve/re-close -> preserves gen 1!
    fin.reopen_financial_period(p1, "director", "StrongPass!9", "Authorized restatement")
    fin.record_other_income("Bank rebate", "25.00", "2026-01-20T09:00:00", bank_id, "director")
    fin.submit_period_for_review(p1, "accountant")
    fin.approve_financial_period(p1, admin_id, "director")
    fin.close_financial_period(p1, admin_id, "director")
    with fees.SessionLocal() as db:
        snaps = list(db.scalars(select(FinancialCloseSnapshot).where(FinancialCloseSnapshot.period_id == p1).order_by(FinancialCloseSnapshot.generation)))
        assert len(snaps) == 2
        assert snaps[0].generation == 1 and snaps[0].bank_minor == 110000
        assert snaps[0].source_hash != snaps[1].source_hash
        assert snaps[1].bank_minor == 112500 and snaps[1].cash_minor == 50000


# --------------------------------------------------------------------------- 5. Migration v12 -> v13 Integrity
def test_migration_v12_to_v13_preserves_data_and_enforces_new_constraints():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine, target_version=12) == 12
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(text(
                "INSERT INTO administrator_accounts(admin_id, username, password_hash, created_at, password_changed_at, failed_attempts) "
                "VALUES (1, 'admin', 'pbkdf2_sha256$200000$aa$bb', '2026-01-01', '2026-01-01', 0)"
            ))
            conn.execute(text(
                "INSERT INTO financial_periods(period_id, period_start, period_end, status, reopen_count, closed_at) "
                "VALUES (1, '2026-01-01', '2026-01-31', 'CLOSED', 0, '2026-02-01T00:00:00Z')"
            ))
            conn.execute(text(
                "INSERT INTO financial_close_snapshots(period_id, generation, admin_id, closed_at, fee_income_minor, "
                "refunds_minor, other_income_minor, expenses_minor, salary_minor, receivable_minor, payable_minor, "
                "cash_minor, bank_minor, profit_loss_minor, source_hash) "
                "VALUES (1, 1, 1, '2026-02-01T00:00:00Z', 1000, 0, 0, 0, 0, 0, 0, 1000, 0, 1000, 'hash1')"
            ))
            conn.execute(text(
                "INSERT INTO students(student_id, student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
                "VALUES (1, 'ADE-2026-0001', 'Ali', 'Reza', '2026-01-01', 'Active', 'x', 'x')"
            ))
            conn.execute(text("INSERT INTO academic_years(id, name, start_date, end_date, months_count, is_active, created_at) VALUES (1, '1404', '2026-01-01', '2026-12-31', 10, 1, '2026-01-01T00:00:00')"))
            conn.execute(text("INSERT INTO fee_plans(id, academic_year_id, name, currency_code, version_no, is_active, created_at) VALUES (1, 1, 'Base', 'AFN', 1, 1, '2026-01-01T00:00:00')"))
            conn.execute(text(
                "INSERT INTO student_fee_assignments(id, student_id, fee_plan_id, academic_year_id, start_month, end_month, is_active, assigned_at) "
                "VALUES (1, 1, 1, 1, 1, 10, 1, '2026-01-01T00:00:00')"
            ))
            conn.execute(text(
                "INSERT INTO fee_adjustments(id, student_fee_assignment_id, adjustment_type, amount, reason, created_at) "
                "VALUES (1, 1, 'DISCOUNT', 50, 'Legacy discount', '2026-01-01T00:00:00')"
            ))
            conn.execute(text(
                "INSERT INTO payments(id, student_id, receipt_no, paid_at, amount_received, payment_method, reference_no, is_void) "
                "VALUES (1, 1, 'RCP-1', '2026-01-05T10:00:00', 100, 'BANK', 'REF-1', 0)"
            ))

        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 13
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 13
        with engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            p_cols = {c["name"] for c in inspect(conn).get_columns("payments")}
            assert "account_id" in p_cols
            fp_cols = {c["name"] for c in inspect(conn).get_columns("financial_periods")}
            assert {"approved_by_admin_id", "approved_at"} <= fp_cols
            assert conn.execute(text("SELECT status FROM financial_periods WHERE period_id=1")).scalar_one() == "CLOSED"
            assert conn.execute(text("SELECT reason FROM fee_adjustments WHERE id=1")).scalar_one() == "Legacy discount"
            # New CHECK values work.
            conn.execute(text("INSERT INTO financial_periods(period_start, period_end, status) VALUES ('2026-02-01', '2026-02-28', 'APPROVED')"))
            conn.execute(text(
                "INSERT INTO fee_adjustments(student_fee_assignment_id, adjustment_type, amount, reason, created_at) "
                "VALUES (1, 'SCHOLARSHIP', 20, 'Merit', '2026-02-01T00:00:00')"
            ))
            # Partial unique index rejects duplicate active (method, reference_no).
            with pytest.raises(IntegrityError):
                conn.execute(text(
                    "INSERT INTO payments(student_id, receipt_no, paid_at, amount_received, payment_method, reference_no, is_void) "
                    "VALUES (1, 'RCP-2', '2026-01-06T10:00:00', 100, 'BANK', 'REF-1', 0)"
                ))
    finally:
        engine.dispose()


# --------------------------------------------------------------------------- 6. Static Password-Prompt Security
def test_ui_password_prompts_mask_input():
    """Every QInputDialog.getText asking for a password must pass echo=QLineEdit.Password."""
    offenders = []
    for path in Path("app/ui").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "getText"):
                continue
            source = ast.get_source_segment(path.read_text(encoding="utf-8"), node) or ""
            if "password" in source.lower() and "Password" not in source:
                offenders.append(f"{path}:{node.lineno}: {source}")
    assert offenders == [], f"Unmasked password prompt(s): {offenders}"
