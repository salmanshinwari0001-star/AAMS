"""Tests for monthly financial closing, closed-month protection, corrections,
reversals, authorized reopen and the audit trail.
"""
from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import administrator_service as admins
from app import finance_service as fin
from app.administrator_service import AdministrationError
from app.finance_models import (
    FinancialClose,
    FinancialCloseSnapshot,
    FinancialCorrection,
    FinancialPeriod,
    FinancialPeriodReopen,
)
from app.models import AuditLog

PASSWORD = "Correct-Horse-1"


def setup_admin(username="director", password=PASSWORD):
    admins.create_administrator(username, password)
    return username


def setup_period(start="2026-01-01", end="2026-01-31"):
    return fin.create_financial_period(start, end)


def setup_account():
    return fin.create_financial_account("Cash box", "CASH", "1000", "2026-01-01")


def setup_category():
    return fin.create_expense_category("RENT", "Rent")


def closed_january_with_activity():
    """Create and close January 2026 with one income and one expense."""
    admin_name = setup_admin()
    account = setup_account()
    category = setup_category()
    period = setup_period()
    income_id = fin.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")
    expense_id = fin.create_expense(category, "40.00", "2026-01-10", "January rent", actor="tester")
    fin.submit_period_for_review(period, "tester")
    fin.close_financial_period(period, 1, admin_name)
    return {
        "admin_name": admin_name, "account": account, "category": category,
        "period": period, "income": income_id, "expense": expense_id,
    }


def audit_actions():
    with fin.SessionLocal() as db:
        return [(row.action, row.actor, row.action_date, row.changed_fields)
                for row in db.scalars(select(AuditLog).order_by(AuditLog.log_id)).all()]


def test_month_close_creates_hashed_snapshot_and_legacy_row():
    admin_name = setup_admin()
    account = setup_account()
    category = setup_category()
    period = setup_period()
    fin.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")
    fin.create_expense(category, "40.00", "2026-01-10", "January rent", actor="tester")
    fin.submit_period_for_review(period, "tester")
    snapshot_id = fin.close_financial_period(period, 1, admin_name)

    with fin.SessionLocal() as db:
        snapshot = db.get(FinancialCloseSnapshot, snapshot_id)
        period_row = db.get(FinancialPeriod, period)
        legacy = db.scalar(select(FinancialClose).where(FinancialClose.period_id == period))
        assert snapshot.generation == 1
        assert snapshot.other_income_minor == 10000
        assert snapshot.expenses_minor == 4000
        assert snapshot.profit_loss_minor == 6000
        assert snapshot.cash_minor == 110000  # opening 1000 + unpaid expense leaves cash 1100
        assert len(snapshot.source_hash) == 64
        assert period_row.status == "CLOSED" and period_row.closed_at == snapshot.closed_at
        assert legacy is not None and legacy.source_hash == snapshot.source_hash
    summary = fin.financial_summary("2026-01-01", "2026-01-31")
    assert summary["other_income_minor"] == 10000
    assert summary["expenses_minor"] == 4000
    assert summary["profit_loss_minor"] == 6000
    assert summary["cash_bank_balance_minor"] == 110000
    actions = {action for action, *_ in audit_actions()}
    assert "CLOSE_FINANCIAL_PERIOD" in actions


def test_close_snapshot_receivable_uses_net_due_less_collected_allocation():
    from datetime import date, datetime
    from decimal import Decimal
    from app import fee_service as fees
    from app.fee_models import MonthlyFeeCharge, Payment, PaymentAllocation, StudentFeeAssignment
    from app.student_service import save_student

    setup_admin()
    account = setup_account()
    period = setup_period()
    student_id, _ = save_student({"first_name": "Receivable", "father_name": "Student", "admission_date": "2026-01-01"})
    year = fees.create_academic_year("AY-REC", date(2026, 1, 1), date(2026, 12, 31))
    plan = fees.create_fee_plan(year, "Receivable plan")
    fees.add_fee_component(plan, "Tuition", "100.00")
    assignment_id = fees.assign_plan(student_id, plan, 1, 1)
    fees.generate_monthly_charges(assignment_id, 2026)
    with fees.SessionLocal.begin() as db:
        charge = db.scalar(select(MonthlyFeeCharge).where(
            MonthlyFeeCharge.student_fee_assignment_id == assignment_id,
            MonthlyFeeCharge.billing_month == 1))
        # One actual receipt of 50 AFN, only 40 allocated; 10 AFN waived.
        payment = Payment(receipt_no="REC-PARTIAL", student_id=student_id,
                          paid_at=datetime(2026, 1, 15, 10), amount_received=Decimal("50.00"),
                          payment_method="CASH", is_void=False)
        db.add(payment); db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, monthly_fee_charge_id=charge.id,
                                 allocated_amount=Decimal("40.00"), created_at=datetime(2026, 1, 15, 10)))
        payment_id = payment.id
        charge_id = charge.id
    from app.fee_models import FeeAdjustment
    with fees.SessionLocal.begin() as db:
        db.add(FeeAdjustment(student_fee_assignment_id=assignment_id, monthly_fee_charge_id=charge_id,
            adjustment_type="DISCOUNT", amount=Decimal("10.00"), reason="approved student discount",
            approved_by="director", created_at=datetime(2026, 1, 15, 10)))
    fin.record_fee_payment_movement(payment_id, account, "director")
    # Cashflow snapshot includes the real 50 AFN receipt, while receivable uses
    # the 40 AFN actually applied to the 100 AFN charge after 10 AFN discount.
    fin.submit_period_for_review(period, "director")
    snapshot_id = fin.close_financial_period(period, 1, "director")
    with fin.SessionLocal() as db:
        snapshot = db.get(FinancialCloseSnapshot, snapshot_id)
        assert snapshot.fee_income_minor == 5000
        assert snapshot.receivable_minor == 5000


def test_close_snapshot_payable_includes_unpaid_approved_teacher_salary():
    from datetime import date
    from app.academic_models import Teacher
    from app.finance_models import TeacherSalary

    setup_admin()
    period = setup_period()
    with fin.SessionLocal.begin() as db:
        teacher = Teacher(teacher_code="PAY-CLOSE-1", first_name="Payable", joining_date="2026-01-01",
                          status="Active", created_at="2026-01-01T00:00:00", updated_at="2026-01-01T00:00:00")
        db.add(teacher); db.flush()
        salary = TeacherSalary(teacher_id=teacher.teacher_id, period_id=period,
            commission_basis_points=1000, gross_commission_minor=9000, fine_minor=0,
            adjustment_minor=0, net_salary_minor=9000, status="APPROVED",
            calculated_at="2026-01-20T10:00:00")
        db.add(salary)
    fin.submit_period_for_review(period, "director")
    snapshot_id = fin.close_financial_period(period, 1, "director")
    with fin.SessionLocal() as db:
        snapshot = db.get(FinancialCloseSnapshot, snapshot_id)
        assert snapshot.salary_minor == 9000
        assert snapshot.payable_minor == 9000


def test_close_requires_review_status_and_valid_administrator():
    setup_admin()
    account = setup_account()
    period = setup_period()
    fin.record_other_income("Donation", "10.00", "2026-01-05T10:00:00", account, "tester")
    with pytest.raises(fin.FinanceError):
        fin.close_financial_period(period, 1, "tester")
    fin.submit_period_for_review(period, "tester")
    with pytest.raises(fin.FinanceError):
        fin.close_financial_period(period, 999, "tester")
    fin.close_financial_period(period, 1, "tester")
    with pytest.raises(fin.FinanceError):
        fin.close_financial_period(period, 1, "tester")


def test_closed_month_blocks_direct_changes_at_service_and_database_layers():
    ctx = closed_january_with_activity()
    period = ctx["period"]
    account = ctx["account"]
    category = ctx["category"]

    # Service-level guards reject backdated financial operations.
    with pytest.raises(fin.FinanceError):
        fin.create_expense(category, "5.00", "2026-01-20", "Late expense", actor="tester")
    with pytest.raises(fin.FinanceError):
        fin.record_other_income("Donation", "5.00", "2026-01-20T10:00:00", account, "tester")
    with pytest.raises(fin.FinanceError):
        fin.record_expense_payment(ctx["expense"], account, "5.00", "2026-01-20T10:00:00", "CASH", "tester")

    # Database-level guards reject direct SQL changes in a closed month.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("INSERT INTO expenses(category_id, incurred_on, description, amount_minor, status, created_at) VALUES (:c, '2026-01-15', 'Direct insert', 100, 'APPROVED', '2026-01-15T10:00:00')"), {"c": category})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE expenses SET description='edited' WHERE expense_id=:e"), {"e": ctx["expense"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM expenses WHERE expense_id=:e"), {"e": ctx["expense"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE other_income SET amount_minor=99999 WHERE income_id=:i"), {"i": ctx["income"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("INSERT INTO other_income(category, amount_minor, received_at, account_id, status, created_at) VALUES ('Late', 100, '2026-01-15T10:00:00', :a, 'CONFIRMED', '2026-01-15T10:00:00')"), {"a": account})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_periods SET period_end='2026-02-28' WHERE period_id=:p"), {"p": period})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM financial_periods WHERE period_id=:p"), {"p": period})
    # Even a raw status change back to OPEN is rejected without an authorized reopen record.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_periods SET status='OPEN' WHERE period_id=:p"), {"p": period})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_periods SET reopen_count=1 WHERE period_id=:p"), {"p": period})
    with fin.SessionLocal() as db:
        row = db.get(FinancialPeriod, period)
        assert row.status == "CLOSED" and row.reopen_count == 0


def test_closed_month_blocks_new_allocations_and_adjustments_against_its_records():
    """New allocations or discounts cannot silently alter closed-period receipts or charges."""
    from app import fee_service as fees
    from app.fee_models import MonthlyFeeCharge, Payment
    from app.student_service import save_student

    admin_name = setup_admin()
    account = setup_account()
    period = setup_period()
    student_id, _ = save_student({"first_name": "Closed", "father_name": "Student", "admission_date": "2026-01-01"})
    year = fees.create_academic_year("AY-2026", date(2026, 1, 1), date(2027, 1, 1))
    plan = fees.create_fee_plan(year, "Standard")
    fees.add_fee_component(plan, "Tuition", "100.00")
    assignment = fees.assign_plan(student_id, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)
    with fees.SessionLocal.begin() as db:
        charge = db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
        charge_id = charge.id
        # A receipt dated inside January, recorded while January is still open.
        payment = Payment(
            receipt_no="CLOSED-JAN-1", student_id=student_id, paid_at=date(2026, 1, 5),
            amount_received=10, payment_method="CASH", is_void=False,
        )
        db.add(payment)
        db.flush()
        payment_id = payment.id
    fin.record_fee_payment_movement(payment_id, account, "tester")
    fin.submit_period_for_review(period, "tester")
    fin.close_financial_period(period, 1, admin_name)
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("INSERT INTO payment_allocations(payment_id, monthly_fee_charge_id, allocated_amount, created_at) VALUES (:p, :c, 5, '2026-01-06T10:00:00')"), {"p": payment_id, "c": charge_id})
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("INSERT INTO fee_adjustments(student_fee_assignment_id, monthly_fee_charge_id, adjustment_type, amount, reason, approved_by, created_at) VALUES (:a, :c, 'DISCOUNT', 5, 'late discount', 'admin', '2026-02-06T10:00:00')"), {"a": assignment, "c": charge_id})


def test_reopen_requires_credentials_reason_and_records_audit_history():
    ctx = closed_january_with_activity()
    period = ctx["period"]

    with pytest.raises(fin.FinanceError):
        fin.reopen_financial_period(period, ctx["admin_name"], PASSWORD, "   ")
    with pytest.raises(AdministrationError):
        fin.reopen_financial_period(period, ctx["admin_name"], "wrong-password", "fix mistake")
    with pytest.raises(AdministrationError):
        fin.reopen_financial_period(period, "someone-else", PASSWORD, "fix mistake")

    actions = [row for row in audit_actions() if row[0] == "REOPEN_FINANCIAL_PERIOD_FAILED"]
    assert actions and all(row[1] in {"director", "someone-else"} and row[2] for row in actions)

    generation = fin.reopen_financial_period(period, ctx["admin_name"], PASSWORD, "Correcting January rent entry")
    assert generation == 1
    with fin.SessionLocal() as db:
        row = db.get(FinancialPeriod, period)
        reopen = db.scalar(select(FinancialPeriodReopen).where(FinancialPeriodReopen.period_id == period))
        assert row.status == "OPEN" and row.reopen_count == 1 and row.reopened_at
        assert reopen.generation == 1
        assert reopen.admin_id == 1
        assert reopen.reason == "Correcting January rent entry"
        assert reopen.reopened_at
    reopened_audit = [row for row in audit_actions() if row[0] == "REOPEN_FINANCIAL_PERIOD"]
    assert reopened_audit
    _action, actor, action_date, detail = reopened_audit[-1]
    assert actor == "director" and action_date
    assert "Correcting January rent entry" in detail
    assert PASSWORD not in detail
    # Audit rows never contain the plaintext password.
    with fin.SessionLocal() as db:
        stored_hash = db.execute(text("SELECT password_hash FROM administrator_accounts WHERE admin_id=1")).scalar_one()
        assert PASSWORD not in stored_hash and stored_hash.startswith("pbkdf2_sha256$")
    assert all(PASSWORD not in str(row) for row in audit_actions())


def test_reopened_month_accepts_correction_and_recloses_as_generation_two():
    ctx = closed_january_with_activity()
    period, category = ctx["period"], ctx["category"]
    original_close = fin.financial_summary("2026-01-01", "2026-01-31")

    fin.reopen_financial_period(period, ctx["admin_name"], PASSWORD, "Record missed January bill")
    fin.create_expense(category, "15.00", "2026-01-25", "Missed bill", actor="director")
    fin.submit_period_for_review(period, "director")
    fin.close_financial_period(period, 1, "director")

    snapshots = fin.list_period_snapshots(period)
    assert [snap.generation for snap in snapshots] == [1, 2]
    assert snapshots[0].expenses_minor == 4000 and snapshots[0].source_hash != snapshots[1].source_hash
    assert snapshots[1].expenses_minor == 5500
    assert snapshots[1].profit_loss_minor == 4500
    with fin.SessionLocal() as db:
        legacy = db.scalar(select(FinancialClose).where(FinancialClose.period_id == period))
        assert legacy.source_hash == snapshots[0].source_hash  # legacy evidence remains immutable gen 1
        row = db.get(FinancialPeriod, period)
        assert row.status == "CLOSED" and row.reopen_count == 1
    # The closed January report now reflects the re-closed generation, not the old snapshot.
    assert fin.financial_summary("2026-01-01", "2026-01-31")["expenses_minor"] == 5500
    assert original_close["expenses_minor"] == 4000


def test_adjustment_and_reversal_corrections_posted_in_open_period():
    ctx = closed_january_with_activity()
    admin_name = ctx["admin_name"]
    february = setup_period("2026-02-01", "2026-02-28")

    adjustment_id = fin.post_financial_correction(
        "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-10.00",
        correction_type="ADJUSTMENT", reason="Income overstated by 10 AFN",
        approved_by="Accountant", posted_on="2026-02-10",
        username=admin_name, password=PASSWORD,
    )
    reversal_id = fin.reverse_financial_transaction(
        "EXPENSE", ctx["expense"], "EXPENSES", reason="Expense recorded in wrong month",
        approved_by="Accountant", posted_on="2026-02-11", username=admin_name, password=PASSWORD,
    )
    with fin.SessionLocal() as db:
        adjustment = db.get(FinancialCorrection, adjustment_id)
        reversal = db.get(FinancialCorrection, reversal_id)
        assert adjustment.correction_type == "ADJUSTMENT"
        assert adjustment.ledger == "OTHER_INCOME" and adjustment.amount_minor == -1000
        assert adjustment.closed_period_id == ctx["period"]
        assert adjustment.posting_period_id == february
        assert adjustment.posted_on == "2026-02-10"
        assert adjustment.approved_by == "Accountant" and adjustment.admin_id == 1
        assert adjustment.reason and adjustment.created_at
        assert reversal.correction_type == "REVERSAL"
        assert reversal.ledger == "EXPENSES" and reversal.amount_minor == -4000

    # The closed month's report does not change; the open month records the correction.
    january = fin.financial_summary("2026-01-01", "2026-01-31")
    assert january["other_income_minor"] == 10000
    assert january["expenses_minor"] == 4000
    assert january["profit_loss_minor"] == 6000
    feb = fin.financial_summary("2026-02-01", "2026-02-28")
    assert feb["other_income_minor"] == -1000
    assert feb["expenses_minor"] == -4000
    assert feb["profit_loss_minor"] == 3000
    # Only the income adjustment moves cash; the accrual expense reversal does not.
    assert feb["cash_bank_balance_minor"] == 110000 - 1000

    corrections = fin.list_period_corrections(ctx["period"])
    assert {c.correction_id for c in corrections} == {adjustment_id, reversal_id}
    actions = [row for row in audit_actions() if row[0] in {"POST_FINANCIAL_ADJUSTMENT", "POST_FINANCIAL_REVERSAL"}]
    assert len(actions) == 2
    for _action, actor, action_date, detail in actions:
        assert actor == "director" and action_date and "Accountant" not in (actor or "")
        assert "pul" in detail


def test_correction_validation_rules():
    ctx = closed_january_with_activity()
    income, expense = ctx["income"], ctx["expense"]
    february = setup_period("2026-02-01", "2026-02-28")

    # Needs a documented reason, approver, non-zero two-decimal amount.
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "-10", reason="", approved_by="A", posted_on="2026-02-10")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "-10", reason="x", approved_by="", posted_on="2026-02-10")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "0", reason="x", approved_by="A", posted_on="2026-02-10")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "-1.001", reason="x", approved_by="A", posted_on="2026-02-10")
    # Ledger must match the target record type.
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "EXPENSES", "-10", reason="x", approved_by="A", posted_on="2026-02-10")
    # Posting date must be in an open period; the closed month is protected.
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "-10", reason="x", approved_by="A", posted_on="2026-01-20")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("OTHER_INCOME", income, "OTHER_INCOME", "-10", reason="x", approved_by="A", posted_on="2026-03-10")
    # A closed-period target requires an actual closed period.
    open_expense = fin.create_expense(ctx["category"], "5.00", "2026-02-03", "Open period expense", actor="tester")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("EXPENSE", open_expense, "EXPENSES", "-5", reason="x", approved_by="A", posted_on="2026-02-10")
    # Reversal must cancel the exact original amount and only once.
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("EXPENSE", expense, "EXPENSES", "-39.00", correction_type="REVERSAL", reason="x", approved_by="A", posted_on="2026-02-10")
    fin.post_financial_correction("EXPENSE", expense, "EXPENSES", "-40.00", correction_type="REVERSAL", reason="x", approved_by="A", posted_on="2026-02-10")
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction("EXPENSE", expense, "EXPENSES", "-40.00", correction_type="REVERSAL", reason="x", approved_by="A", posted_on="2026-02-11")
    # Corrections must come after the closed period, never inside it.
    with fin.SessionLocal() as db:
        assert db.get(FinancialPeriod, february).status == "OPEN"
        assert db.query(FinancialCorrection).count() == 1


def test_commitments_are_immutable_at_database_and_audit_layers():
    ctx = closed_january_with_activity()
    setup_period("2026-02-01", "2026-02-28")
    fin.post_financial_correction(
        "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-10.00",
        correction_type="ADJUSTMENT", reason="overstated", approved_by="Accountant",
        posted_on="2026-02-10", username=ctx["admin_name"], password=PASSWORD,
    )
    with fin.SessionLocal() as db:
        correction_id = db.scalar(select(FinancialCorrection.correction_id))
        reopen_id = db.scalar(select(FinancialPeriodReopen.reopen_id))
        snapshot_id = db.scalar(select(FinancialCloseSnapshot.snapshot_id))
    assert correction_id and snapshot_id and reopen_id is None
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_corrections SET amount_minor=1 WHERE correction_id=:c"), {"c": correction_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM financial_corrections WHERE correction_id=:c"), {"c": correction_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_close_snapshots SET profit_loss_minor=1 WHERE snapshot_id=:s"), {"s": snapshot_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM financial_close_snapshots WHERE snapshot_id=:s"), {"s": snapshot_id})
    # Reopen a period, then verify its history is immutable too.
    fin.reopen_financial_period(ctx["period"], ctx["admin_name"], PASSWORD, "audit immutability check")
    with fin.SessionLocal() as db:
        reopen_id = db.scalar(select(FinancialPeriodReopen.reopen_id))
    assert reopen_id
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE financial_period_reopens SET reason='changed' WHERE reopen_id=:r"), {"r": reopen_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM financial_period_reopens WHERE reopen_id=:r"), {"r": reopen_id})
    # A raw correction insert into a closed posting period is rejected at the database boundary.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO financial_corrections(correction_type, target_type, target_id, ledger,
            amount_minor, closed_period_id, posting_period_id, posted_on, reason, approved_by, created_at)
            VALUES ('ADJUSTMENT','OTHER_INCOME',:i,'OTHER_INCOME',-500,1,1,'2026-01-20','raw','x','2026-02-10T00:00:00')"""), {"i": ctx["income"]})
    # Audit log remains append-only.
    with fin.SessionLocal() as db:
        log_id = db.scalar(select(AuditLog.log_id))
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE student_audit_logs SET action='changed' WHERE log_id=:l"), {"l": log_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM student_audit_logs WHERE log_id=:l"), {"l": log_id})


def test_close_financial_period_authorized_uses_credentials():
    admin_name = setup_admin()
    account = setup_account()
    period = setup_period()
    fin.record_other_income("Donation", "25.00", "2026-01-05T10:00:00", account, "tester")
    fin.submit_period_for_review(period, "tester")
    with pytest.raises(AdministrationError):
        fin.close_financial_period_authorized(period, admin_name, "wrong-password")
    snapshot_id = fin.close_financial_period_authorized(period, admin_name, PASSWORD)
    with fin.SessionLocal() as db:
        snapshot = db.get(FinancialCloseSnapshot, snapshot_id)
        assert snapshot.other_income_minor == 2500
        assert db.get(FinancialPeriod, period).status == "CLOSED"
    close_audit = [row for row in audit_actions() if row[0] == "CLOSE_FINANCIAL_PERIOD"]
    assert close_audit and close_audit[-1][1] == admin_name and close_audit[-1][2]


def test_administrator_password_hashing_and_lockout():
    assert admins.hash_password(PASSWORD) != admins.hash_password(PASSWORD)
    with pytest.raises(AdministrationError):
        admins.hash_password("short")
    admin_name = setup_admin()
    with pytest.raises(AdministrationError):
        admins.create_administrator("second", PASSWORD)
    identity = admins.authenticate_administrator(admin_name, PASSWORD)
    assert identity.admin_id == 1 and identity.username == admin_name
    with fin.SessionLocal() as db:
        stored = db.get(admins.Administrator, 1).password_hash
        assert stored.startswith("pbkdf2_sha256$") and PASSWORD not in stored
    for _ in range(admins.MAX_FAILED_ATTEMPTS):
        with pytest.raises(AdministrationError):
            admins.authenticate_administrator(admin_name, "wrong-password")
    with pytest.raises(AdministrationError):
        admins.authenticate_administrator(admin_name, PASSWORD)
    with fin.SessionLocal() as db:
        row = db.get(admins.Administrator, 1)
        assert row.failed_attempts >= admins.MAX_FAILED_ATTEMPTS and row.locked_until
    failed_logs = [row for row in audit_actions() if row[0].endswith("_AUTH_FAILED")]
    assert failed_logs and all(PASSWORD not in str(row) for row in failed_logs)

    # Reset lockout state for the password-change flow, which re-verifies credentials.
    with fin.SessionLocal.begin() as db:
        row = db.get(admins.Administrator, 1)
        row.failed_attempts = 0
        row.locked_until = None
    with pytest.raises(AdministrationError):
        admins.change_administrator_password("wrong-current", "New-Password-2")
    admins.change_administrator_password(PASSWORD, "New-Password-2")
    with pytest.raises(AdministrationError):
        admins.authenticate_administrator(admin_name, PASSWORD)
    assert admins.authenticate_administrator(admin_name, "New-Password-2").admin_id == 1
    actions = [row[0] for row in audit_actions()]
    assert "CHANGE_ADMINISTRATOR_PASSWORD_FAILED" in actions
    assert "CHANGE_ADMINISTRATOR_PASSWORD" in actions


def test_full_monthly_closing_workflow_trace_has_user_date_and_audit():
    """End-to-end: close Jan, correct in Feb, reopen Jan with approval, re-close."""
    ctx = closed_january_with_activity()
    febraury = setup_period("2026-02-01", "2026-02-28")
    assert febraury
    fin.post_financial_correction(
        "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-5.00",
        correction_type="ADJUSTMENT", reason="Small overstatement", approved_by="Accountant",
        posted_on="2026-02-05", username=ctx["admin_name"], password=PASSWORD,
    )
    fin.reopen_financial_period(ctx["period"], ctx["admin_name"], PASSWORD, "Approved January correction")
    fin.create_expense(ctx["category"], "10.00", "2026-01-28", "Late January invoice", actor="director")
    fin.submit_period_for_review(ctx["period"], "director")
    fin.close_financial_period(ctx["period"], 1, "director")

    with fin.SessionLocal() as db:
        reopens = db.scalars(select(FinancialPeriodReopen)).all()
        snapshots = db.scalars(select(FinancialCloseSnapshot).order_by(FinancialCloseSnapshot.generation)).all()
        corrections = db.scalars(select(FinancialCorrection)).all()
        logs = db.scalars(select(AuditLog).where(AuditLog.action.like("%FINANCIAL%") | AuditLog.action.like("%CLOSE%") | AuditLog.action.like("%REOPEN%"))).all()
    assert len(reopens) == 1 and reopens[0].admin_id == 1 and reopens[0].generation == 1
    assert [s.generation for s in snapshots] == [1, 2]
    assert snapshots[0].expenses_minor == 4000 and snapshots[1].expenses_minor == 5000
    assert all(c.closed_period_id == ctx["period"] and c.posting_period_id == febraury for c in corrections)
    # Every change has a recorded actor (username or approving person) and a timestamp.
    assert logs
    for log in logs:
        assert log.actor and log.action_date and log.changed_fields
    # January's closed snapshot is unchanged by the February adjustment.
    assert fin.financial_summary("2026-01-01", "2026-01-31")["expenses_minor"] == 5000
    assert fin.financial_summary("2026-02-01", "2026-02-28")["other_income_minor"] == -500

def test_multiple_reopen_cycles_increment_generation_and_keep_all_evidence():
    ctx = closed_january_with_activity()
    period = ctx["period"]
    assert fin.reopen_financial_period(period, ctx["admin_name"], PASSWORD, "first reopen") == 1
    fin.submit_period_for_review(period, "director")
    fin.close_financial_period(period, 1, "director")
    assert fin.reopen_financial_period(period, ctx["admin_name"], PASSWORD, "second reopen") == 2
    fin.create_expense(ctx["category"], "2.50", "2026-01-30", "Second-cycle fix", actor="director")
    fin.submit_period_for_review(period, "director")
    fin.close_financial_period(period, 1, "director")

    snapshots = fin.list_period_snapshots(period)
    reopens = fin.list_period_reopens(period)
    assert [snapshot.generation for snapshot in snapshots] == [1, 2, 3]
    assert [reopen.generation for reopen in reopens] == [1, 2]
    assert reopens[0].reason == "first reopen" and reopens[1].reason == "second reopen"
    assert snapshots[0].expenses_minor == 4000
    assert snapshots[1].expenses_minor == 4000
    assert snapshots[2].expenses_minor == 4250
    with fin.SessionLocal() as db:
        row = db.get(FinancialPeriod, period)
        assert row.status == "CLOSED" and row.reopen_count == 2
        legacy = db.scalar(select(FinancialClose).where(FinancialClose.period_id == period))
        assert legacy.source_hash == snapshots[0].source_hash
    # Reopen audit entries carry a user, timestamp and reason for both cycles.
    reopen_logs = [row for row in audit_actions() if row[0] == "REOPEN_FINANCIAL_PERIOD"]
    assert len(reopen_logs) == 2
    assert all(row[1] == "director" and row[2] for row in reopen_logs)
    assert "first reopen" in reopen_logs[0][3] and "second reopen" in reopen_logs[1][3]


def test_reopen_rejects_open_or_review_periods_and_double_close_uses_new_generation_only():
    admin_name = setup_admin()
    account = setup_account()
    period = setup_period()
    fin.record_other_income("Donation", "10.00", "2026-01-05T10:00:00", account, "tester")
    with pytest.raises(fin.FinanceError):
        fin.reopen_financial_period(period, admin_name, PASSWORD, "not closed yet")
    fin.submit_period_for_review(period, "tester")
    with pytest.raises(fin.FinanceError):
        fin.reopen_financial_period(period, admin_name, PASSWORD, "still in review")
    fin.close_financial_period(period, 1, admin_name)
    # Direct second close without reopen is rejected, even when under review again.
    with pytest.raises(fin.FinanceError):
        fin.close_financial_period(period, 1, admin_name)
    fin.reopen_financial_period(period, admin_name, PASSWORD, "approved adjustment")
    # Reopen twice in a row is rejected because the status is already OPEN.
    with pytest.raises(fin.FinanceError):
        fin.reopen_financial_period(period, admin_name, PASSWORD, "duplicate reopen")
    fin.submit_period_for_review(period, "tester")
    snapshot_id = fin.close_financial_period(period, 1, admin_name)
    with fin.SessionLocal() as db:
        snapshot = db.get(FinancialCloseSnapshot, snapshot_id)
        assert snapshot.generation == 2
        assert db.query(FinancialCloseSnapshot).filter_by(period_id=period).count() == 2


def test_correction_authorization_failure_is_audited_and_has_no_effect():
    ctx = closed_january_with_activity()
    setup_period("2026-02-01", "2026-02-28")
    before = fin.financial_summary("2026-02-01", "2026-02-28")
    with pytest.raises(AdministrationError):
        fin.post_financial_correction(
            "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-10.00", reason="Overstated",
            approved_by="Accountant", posted_on="2026-02-10",
            username=ctx["admin_name"], password="wrong-password",
        )
    assert fin.financial_summary("2026-02-01", "2026-02-28") == before
    with fin.SessionLocal() as db:
        assert db.query(FinancialCorrection).count() == 0
    failed = [row for row in audit_actions() if row[0] == "POST_FINANCIAL_CORRECTION_FAILED"]
    assert failed and failed[-1][1] == "director"
    # A correction explicitly approved without credentials is still recorded with the approving name.
    correction_id = fin.post_financial_correction(
        "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-1.00", reason="Manual",
        approved_by="Accountant", posted_on="2026-02-10",
    )
    with fin.SessionLocal() as db:
        correction = db.get(FinancialCorrection, correction_id)
        assert correction.admin_id is None and correction.approved_by == "Accountant"
    log = [row for row in audit_actions() if row[0] == "POST_FINANCIAL_ADJUSTMENT"][-1]
    assert log[1] == "Accountant" and log[2]

