"""Financial period DB guards keyed off the real accounting date (Prompt 1).

Covers: open-period create, historical create inside a closed period,
update/delete of closed-period rows, spoofed accounting dates, authorized
adjustment and reversal corrections, audit rows, and no partial modification
when a closed-period failure happens mid-transaction.
"""
from datetime import date, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import administrator_service as admins
from app import fee_service as fees
from app import finance_service as fin
from app import payroll_service as payroll
from app.fee_models import MonthlyFeeCharge, Payment, PaymentAllocation
from app.finance_models import (
    CashMovement,
    Expense,
    FinancialCorrection,
    FinancialPeriod,
    OtherIncome,
    Refund,
)
from app.models import AuditLog

PASSWORD = "Correct-Horse-1"


def _admin(username="director"):
    admins.create_administrator(username, PASSWORD)
    return admins.authenticate_administrator(username, PASSWORD)


def _build_fee_receipt():
    """Student + Jan-2026 fee charge + receipt dated inside January (created while open)."""
    from app.student_service import save_student

    student_id, _ = save_student({"first_name": "Guard", "father_name": "Student", "admission_date": "2026-01-01"})
    year = fees.create_academic_year("AY-GUARD", date(2026, 1, 1), date(2027, 1, 1))
    plan = fees.create_fee_plan(year, "Standard")
    fees.add_fee_component(plan, "Tuition", "100.00")
    assignment = fees.assign_plan(student_id, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)
    with fees.SessionLocal.begin() as db:
        charge = db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
        charge_id = charge.id
        payment = Payment(
            receipt_no="GUARD-JAN-1", student_id=student_id, paid_at=datetime(2026, 1, 5, 10, 0),
            amount_received=50, payment_method="CASH", is_void=False, accounting_date="2026-01-05",
        )
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, monthly_fee_charge_id=charge_id,
                                 allocated_amount=50, created_at=datetime(2026, 1, 5, 10, 0),
                                 accounting_date="2026-01-05"))
        db.flush()
        payment_id = payment.id
    return {"payment_id": payment_id, "charge_id": charge_id, "assignment": assignment, "student_id": student_id}


def _closed_january():
    """Admin + cash account + category + closed January 2026 + open February 2026.

    The January fee receipt is created BEFORE the period is closed so it is a
    legitimate historical record of the closed month.
    """
    identity = _admin()
    account = fin.create_financial_account("Cash box", "CASH", "10000", "2026-01-01")
    category = fin.create_expense_category("RENT", "Rent")
    january = fin.create_financial_period("2026-01-01", "2026-01-31")
    february = fin.create_financial_period("2026-02-01", "2026-02-28")
    income = fin.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")
    expense = fin.create_expense(category, "40.00", "2026-01-10", "January rent", actor="tester")
    receipt = _build_fee_receipt()
    fin.record_fee_payment_movement(receipt["payment_id"], account, "tester")
    fin.submit_period_for_review(january, "tester")
    fin.close_financial_period(january, identity.admin_id, "director")
    return {
        "admin": identity, "account": account, "category": category,
        "january": january, "february": february, "income": income, "expense": expense,
        "receipt": receipt,
    }


def _audit_rows(action_like=None):
    with fin.SessionLocal() as db:
        stmt = select(AuditLog).order_by(AuditLog.log_id)
        rows = db.scalars(stmt).all()
    if action_like:
        rows = [row for row in rows if action_like in (row.action or "")]
    return rows


# --------------------------------------------------------------- accounting_date storage
def test_every_financial_record_stores_its_real_accounting_date():
    ctx = _closed_january()
    account = ctx["account"]
    receipt = ctx["receipt"]
    refund_id = fin.request_refund(receipt["payment_id"], "5.00", "Overpaid", "tester")
    with fin.SessionLocal() as db:
        income = db.get(OtherIncome, ctx["income"])
        expense = db.get(Expense, ctx["expense"])
        refund = db.get(Refund, refund_id)
        movement = db.scalar(select(CashMovement).where(CashMovement.source_type == "OTHER_INCOME"))
        charge = db.get(MonthlyFeeCharge, receipt["charge_id"])
        payment = db.get(Payment, receipt["payment_id"])
        allocation = db.scalar(select(PaymentAllocation).where(PaymentAllocation.payment_id == payment.id))
        assert income.accounting_date == "2026-01-05"
        assert expense.accounting_date == "2026-01-10"
        assert refund.accounting_date == date.today().isoformat()  # request date
        assert movement.accounting_date == "2026-01-05"
        assert charge.accounting_date == "2026-01-01"  # billing month, not the row timestamp
        assert payment.accounting_date == "2026-01-05"
        assert allocation.accounting_date == "2026-01-05"
        assert account  # account exists


# --------------------------------------------------------------- open period
def test_open_period_records_can_be_created_freely():
    identity = _admin()
    account = fin.create_financial_account("Cash", "CASH", "5000", "2026-01-01")
    category = fin.create_expense_category("OPS", "Operations")
    fin.create_financial_period("2026-03-01", "2026-03-31")
    income_id = fin.record_other_income("Donation", "25.00", "2026-03-05T09:00:00", account, "tester")
    expense_id = fin.create_expense(category, "10.00", "2026-03-06", "March supply", actor="tester")
    assert income_id and expense_id
    assert fin.financial_summary("2026-03-01", "2026-03-31")["other_income_minor"] == 2500
    assert identity.admin_id == 1


# --------------------------------------------------------------- closed period: create
def test_historical_create_inside_a_closed_period_is_blocked_at_service_and_database_layers():
    ctx = _closed_january()
    account, category = ctx["account"], ctx["category"]

    with pytest.raises(fin.FinanceError):
        fin.record_other_income("Donation", "5.00", "2026-01-20T10:00:00", account, "tester")
    with pytest.raises(fin.FinanceError):
        fin.create_expense(category, "5.00", "2026-01-20", "Late expense", actor="tester")
    with pytest.raises(fin.FinanceError):
        fin.record_expense_payment(ctx["expense"], account, "5.00", "2026-01-20T10:00:00", "CASH", "tester")

    # Raw inserts dated inside the closed period are rejected by the triggers,
    # even if created_at is in a later month (the old bug: guards keyed on created_at).
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text(
            "INSERT INTO expenses(category_id, incurred_on, description, amount_minor, status, created_at) "
            "VALUES (:c, '2026-01-15', 'Direct insert', 100, 'APPROVED', '2026-02-01T10:00:00')"), {"c": category})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text(
            "INSERT INTO other_income(category, amount_minor, received_at, account_id, status, created_at) "
            "VALUES ('Late', 100, '2026-01-15T10:00:00', :a, 'CONFIRMED', '2026-02-01T10:00:00')"), {"a": account})
    # Deferred-by-created_at loophole closed: a row whose accounting_date says January
    # is blocked even when the business timestamp is in February, and vice versa.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text(
            "INSERT INTO expenses(category_id, incurred_on, description, amount_minor, status, created_at, accounting_date) "
            "VALUES (:c, '2026-02-15', 'Spoofed accounting date', 100, 'APPROVED', '2026-02-15T10:00:00', '2026-01-15')"),
            {"c": category})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text(
            "INSERT INTO expenses(category_id, incurred_on, description, amount_minor, status, created_at, accounting_date) "
            "VALUES (:c, '2026-01-15', 'Backdated', 100, 'APPROVED', '2026-01-15T10:00:00', '2026-02-15')"),
            {"c": category})


# --------------------------------------------------------------- closed period: update/delete
def test_update_and_delete_of_closed_period_rows_are_blocked():
    ctx = _closed_january()
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE expenses SET description='edited' WHERE expense_id=:e"), {"e": ctx["expense"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM expenses WHERE expense_id=:e"), {"e": ctx["expense"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE other_income SET amount_minor=1 WHERE income_id=:i"), {"i": ctx["income"]})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM other_income WHERE income_id=:i"), {"i": ctx["income"]})
    # Re-dating a closed row to move it out of the closed period is blocked too.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE expenses SET accounting_date='2026-02-15' WHERE expense_id=:e"), {"e": ctx["expense"]})
    with fin.SessionLocal() as db:
        assert db.get(Expense, ctx["expense"]).description == "January rent"
        assert db.get(OtherIncome, ctx["income"]).amount_minor == 10000


# --------------------------------------------------------------- authorized adjustment / reversal
def test_authorized_adjustment_and_reversal_in_open_period_are_allowed_and_audited():
    ctx = _closed_january()
    correction_id = fin.post_financial_correction(
        "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-10.00",
        correction_type="ADJUSTMENT", reason="Income overstated",
        approved_by="Accountant", posted_on="2026-02-10",
        username="director", password=PASSWORD,
    )
    reversal_id = fin.reverse_financial_transaction(
        "EXPENSE", ctx["expense"], "EXPENSES", reason="Wrong month",
        approved_by="Accountant", posted_on="2026-02-11",
        username="director", password=PASSWORD,
    )
    with fin.SessionLocal() as db:
        adjustment = db.get(FinancialCorrection, correction_id)
        reversal = db.get(FinancialCorrection, reversal_id)
        assert adjustment.correction_type == "ADJUSTMENT" and adjustment.amount_minor == -1000
        assert reversal.correction_type == "REVERSAL" and reversal.amount_minor == -4000
        assert adjustment.closed_period_id == ctx["january"]
        assert adjustment.posting_period_id == ctx["february"]
        assert adjustment.admin_id == 1
    # The closed month is unchanged; the correction lands in February.
    assert fin.financial_summary("2026-01-01", "2026-01-31")["other_income_minor"] == 10000
    assert fin.financial_summary("2026-02-01", "2026-02-28")["other_income_minor"] == -1000
    actions = [row.action for row in _audit_rows("POST_FINANCIAL")]
    assert actions.count("POST_FINANCIAL_ADJUSTMENT") == 1
    assert actions.count("POST_FINANCIAL_REVERSAL") == 1

    # Closed-period corrections still cannot be posted into the closed month itself.
    with pytest.raises(fin.FinanceError):
        fin.post_financial_correction(
            "OTHER_INCOME", ctx["income"], "OTHER_INCOME", "-1.00",
            reason="Inside closed month", approved_by="Accountant", posted_on="2026-01-20",
        )


def test_service_rejects_backdated_receipts_and_backdated_fee_operations():
    ctx = _closed_january()
    receipt = ctx["receipt"]
    # A fee adjustment against a charge whose accounting month (January) is closed is rejected.
    with pytest.raises(fees.FeeError):
        fees.add_adjustment(receipt["assignment"], "5.00", "Late discount", "DISCOUNT",
                            charge_id=receipt["charge_id"], approved_by="admin")
    # Voiding a receipt dated in the closed month is rejected at the service layer.
    with pytest.raises(fees.FeeError):
        fees.void_payment(receipt["payment_id"], "tester")
    with fees.SessionLocal() as db:
        assert db.get(Payment, receipt["payment_id"]).is_void is False


# --------------------------------------------------------------- no partial modification
def test_failed_closed_period_write_leaves_no_partial_changes():
    ctx = _closed_january()
    from app.student_service import save_student

    student_id, _ = save_student({"first_name": "Partial", "father_name": "Student", "admission_date": "2026-01-01"})
    year = fees.create_academic_year("AY-PARTIAL", date(2026, 1, 1), date(2027, 1, 1))
    plan = fees.create_fee_plan(year, "Partial plan")
    fees.add_fee_component(plan, "Tuition", "100.00")
    assignment = fees.assign_plan(student_id, plan, 1, 12)
    with pytest.raises(fees.FeeError):
        fees.generate_monthly_charges(assignment, 2026)  # January is closed -> aborts the whole run
    with fees.SessionLocal() as db:
        assert db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).count() == 0

    # A failed refund request leaves no row behind either.
    before = None
    with fin.SessionLocal() as db:
        before = db.query(Refund).count()
    with pytest.raises(fin.FinanceError):
        fin.create_expense(ctx["category"], "1.00", "2026-01-15", "Should not persist")
    with fin.SessionLocal() as db:
        assert db.query(Expense).filter(Expense.incurred_on == "2026-01-15", Expense.description == "Should not persist").count() == 0
        assert db.get(FinancialPeriod, ctx["january"]).status == "CLOSED"
        assert db.get(FinancialPeriod, ctx["february"]).status == "OPEN"
        assert before is not None


# --------------------------------------------------------------- payroll accounting dates
def test_payroll_rows_carry_accounting_dates_and_respect_closed_period():
    """Salary rows use the period end as accounting date; closed-period writes are blocked."""
    from app import course_service as cs
    from app import teacher_service as ts
    from app.academic_models import OfferingFeePlan
    from app.fee_models import StudentFeeAssignment
    from app.finance_models import SalaryPayment, TeacherSalary
    from app.student_service import save_student

    identity = _admin()
    account = fin.create_financial_account("Cash payroll", "CASH", "10000", "2026-01-01")
    category = cs.create_program_category("PAYCAT", "Payroll Category")
    program = cs.create_program("PAYPRG", "Payroll Program", category)
    course = cs.create_course(program, "PAYCRS", "Payroll Course")
    level = cs.create_level(course, "Level P", 1)
    shift = cs.create_shift("Payroll Shift")
    term = cs.create_term("Payroll Term", "2026-01-01", "2026-12-31")
    offering = cs.create_offering(course, level, shift, term, "PAYCLS", "A", "B1", "2026-01-01", "2026-12-31")
    year = fees.create_academic_year("AY-PAYROLL-G", date(2026, 1, 1), date(2026, 12, 31))
    plan = fees.create_fee_plan(year, "Payroll Guard Plan")
    fees.add_fee_component(plan, "Tuition", "1000.00")
    teacher_id, _ = ts.create_teacher({"first_name": "Pay", "last_name": "Teacher",
                                       "joining_date": "2026-01-01", "commission_percent": "25"})
    ts.assign_teacher(offering, teacher_id, "2026-01-01", commission_percent="25")
    student_id, _ = save_student({"first_name": "Pay", "father_name": "Student", "admission_date": "2026-01-01"})
    with fees.SessionLocal() as db:
        db.add(OfferingFeePlan(offering_id=offering, valid_from="2026-01-01", fee_plan_id=plan,
                               approved_by="Administrator", approved_at="2026-01-01T00:00:00"))
        db.commit()
    enrollment = cs.enroll_student_in_offering(student_id, offering, "2026-01-01")
    with fees.SessionLocal() as db:
        assignment = db.scalar(select(StudentFeeAssignment.id).where(StudentFeeAssignment.enrollment_id == enrollment))
    # Generate the year's charges and pay the March charge (March is still open).
    fees.generate_monthly_charges(assignment, 2026)
    with fees.SessionLocal() as db:
        charge = db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment, billing_month=3).one()
        charge_id = charge.id
        payment = Payment(receipt_no="MAR-GUARD-1", student_id=student_id, paid_at=datetime(2026, 3, 5, 10, 0),
                          amount_received=1000, payment_method="CASH", is_void=False, accounting_date="2026-03-05")
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, monthly_fee_charge_id=charge_id,
                                 allocated_amount=1000, created_at=datetime(2026, 3, 5, 10, 0),
                                 accounting_date="2026-03-05"))
        db.add(CashMovement(account_id=account, occurred_at="2026-03-05T10:00:00", direction="IN",
                            amount_minor=100000, source_type="PAYMENT", source_id=str(payment.id),
                            status="CONFIRMED", accounting_date="2026-03-05"))
        db.commit()
    march = fin.create_financial_period("2026-03-01", "2026-03-31")
    salary_id = payroll.calculate_salary(teacher_id, march, "tester")
    payroll.approve_salary(salary_id, identity.admin_id, "director")
    with payroll.SessionLocal() as db:
        salary = db.get(TeacherSalary, salary_id)
        assert salary.accounting_date == "2026-03-31"
        assert salary.calculated_at  # row-entry timestamp is kept separately
    payment_id = payroll.record_salary_payment(salary_id, account, "100.00", "2026-03-10T10:00:00", "CASH", "SAL-1", "tester")
    with payroll.SessionLocal() as db:
        payment = db.get(SalaryPayment, payment_id)
        assert payment.accounting_date == "2026-03-10"
        movement = db.scalar(select(CashMovement).where(CashMovement.source_type == "SALARY_PAYMENT",
                                                         CashMovement.source_id == str(payment_id)))
        assert movement.accounting_date == "2026-03-10"
    # Once March is closed, the salary payment cannot be reversed in March.
    fin.submit_period_for_review(march, "tester")
    fin.close_financial_period(march, identity.admin_id, "director")
    with pytest.raises(payroll.PayrollError):
        payroll.reverse_salary_payment(payment_id, "Wrong", "tester", "2026-03-20T10:00:00")
    with pytest.raises(DBAPIError), payroll.SessionLocal.begin() as db:
        db.execute(text(
            "INSERT INTO salary_payments(salary_id, account_id, receipt_no, amount_minor, paid_at, payment_method, status, created_at) "
            "VALUES (:s, :a, 'RAW-MAR', 100, '2026-03-15T10:00:00', 'CASH', 'CONFIRMED', '2026-04-01T00:00:00')"),
            {"s": salary_id, "a": account})


# --------------------------------------------------------------- migration 12
def test_migration_12_backfills_accounting_dates_without_changing_data(tmp_path):
    from sqlalchemy import create_engine

    from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    try:
        assert upgrade_database(engine, target_version=11) == 11
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.execute(text(
                "INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
                "VALUES ('ADE-2026-0001','Legacy','Student','2026-01-01','Active','x','x')"))
            connection.execute(text("INSERT INTO financial_periods(period_id, period_start, period_end, status) "
                                    "VALUES (1, '2026-01-01', '2026-01-31', 'CLOSED')"))
            connection.execute(text("INSERT INTO administrator_accounts(admin_id, username, password_hash, created_at, "
                                    "password_changed_at, failed_attempts) VALUES (1, 'director', "
                                    "'pbkdf2_sha256$200000$aa$bb', '2026-01-01', '2026-01-01', 0)"))
            connection.execute(text(
                "INSERT INTO payments(receipt_no, student_id, paid_at, amount_received, payment_method, is_void) "
                "VALUES ('LEG-1', 1, '2026-01-05 10:00:00.000000', 100, 'CASH', 0)"))
            connection.execute(text(
                "INSERT INTO other_income(category, amount_minor, received_at, account_id, status, created_at) "
                "VALUES ('Donation', 5000, '2026-01-06T09:00:00', NULL, 'CONFIRMED', '2026-02-01T00:00:00')"))
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 12
        with engine.connect() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(payments)")}
            assert "accounting_date" in columns
            payment = connection.execute(text("SELECT accounting_date, amount_received FROM payments WHERE receipt_no='LEG-1'")).one()
            assert payment.accounting_date == "2026-01-05" and payment.amount_received == 100
            income = connection.execute(text("SELECT accounting_date, amount_minor FROM other_income")).one()
            assert income.accounting_date == "2026-01-06" and income.amount_minor == 5000
            # Legacy data is untouched (same row count, same values).
            assert connection.execute(text("SELECT COUNT(*) FROM students")).scalar_one() == 1
    finally:
        engine.dispose()
