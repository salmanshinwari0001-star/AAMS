"""Regression tests for accounting-date-aware financial-period guards."""
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import administrator_service as admins
from app import fee_service as fees
from app import finance_service as fin
from app import payroll_service
from app.academic_models import Teacher
from app.fee_models import (
    FeeAdjustment,
    FeeComponent,
    MonthlyFeeCharge,
    Payment,
    PaymentAllocation,
    StudentFeeAssignment,
)
from app.finance_models import (
    CashMovement,
    FinancialCorrection,
    Refund,
    RefundAllocation,
    TeacherSalary,
    TeacherSalaryAdjustment,
)
from app.models import AuditLog
from app.student_service import save_student

PASSWORD = "Correct-Horse-1"


def _administrator():
    return admins.create_administrator("director", PASSWORD)


def _close(period_id):
    fin.submit_period_for_review(period_id, "tester")
    return fin.close_financial_period(period_id, 1, "tester")


def _fee_setup(label="Student", component_count=1, generate=True):
    student_id, _ = save_student({
        "first_name": label,
        "father_name": "Period Test",
        "admission_date": "2026-01-01",
    })
    year_id = fees.create_academic_year(
        f"AY-{label}", date(2026, 1, 1), date(2027, 1, 1),
    )
    plan_id = fees.create_fee_plan(year_id, f"Plan {label}")
    for index in range(component_count):
        fees.add_fee_component(plan_id, f"Component {index + 1}", "100.00")
    assignment_id = fees.assign_plan(student_id, plan_id, 1, 1)
    if generate:
        fees.generate_monthly_charges(assignment_id, 2026)
    with fees.SessionLocal() as db:
        charge_ids = list(db.scalars(select(MonthlyFeeCharge.id).where(
            MonthlyFeeCharge.student_fee_assignment_id == assignment_id,
        ).order_by(MonthlyFeeCharge.id)).all())
    return student_id, assignment_id, plan_id, year_id, charge_ids


def _new_teacher(code: str) -> int:
    with fin.SessionLocal.begin() as db:
        teacher = Teacher(
            teacher_code=code,
            first_name=code,
            joining_date="2026-01-01",
            status="Active",
            commission_basis_points=0,
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        db.add(teacher)
        db.flush()
        return teacher.teacher_id


def test_charges_and_fee_adjustments_use_accounting_dates_not_created_at():
    _administrator()
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    _student_id, assignment_id, _plan_id, _year_id, charge_ids = _fee_setup("January")
    assert len(charge_ids) == 1  # a transaction dated in the open period succeeds
    charge_id = charge_ids[0]
    _close(period_id)

    # The issue timestamp may be in February; a January due date is still closed.
    other_student, other_assignment, other_plan, year_id, _ = _fee_setup("Backdated", generate=False)
    with fees.SessionLocal() as db:
        other_component_id = db.scalar(select(FeeComponent.id).where(FeeComponent.fee_plan_id == other_plan))
    with pytest.raises(fees.FeeError, match="closed"):
        fees.generate_monthly_charges(other_assignment, 2026)
    with fees.SessionLocal() as db:
        assert db.scalar(select(MonthlyFeeCharge.id).where(
            MonthlyFeeCharge.student_fee_assignment_id == other_assignment,
        )) is None

    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO monthly_fee_charges(
            student_fee_assignment_id, fee_component_id, academic_year_id, billing_year,
            billing_month, due_date, amount_due, created_at)
            VALUES (:assignment, :component, :year, 2026, 1, '2026-01-10', 100, '2026-02-15T10:00:00')"""), {
                "assignment": other_assignment, "component": other_component_id, "year": year_id,
            })

    with pytest.raises(fees.FeeError, match="closed"):
        fees.add_adjustment(assignment_id, "5.00", "January discount", "DISCOUNT", charge_id, "Director")
    with fees.SessionLocal() as db:
        assert db.scalar(select(FeeAdjustment.id)) is None
        assert db.get(StudentFeeAssignment, other_assignment).student_id == other_student
        assert db.get(MonthlyFeeCharge, charge_id).student_fee_assignment_id == assignment_id

    # A fee adjustment created now cannot silently modify a closed charge's
    # historic receivable, even though its own created_at is outside January.
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO fee_adjustments(
            student_fee_assignment_id, monthly_fee_charge_id, adjustment_type, amount,
            reason, approved_by, created_at)
            VALUES (:assignment, :charge, 'DISCOUNT', 5, 'late discount', 'director',
                    '2026-02-15T10:00:00')"""), {
                "assignment": assignment_id, "charge": charge_id,
            })
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("UPDATE monthly_fee_charges SET amount_due=1 WHERE id=:id"), {"id": charge_id})
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM monthly_fee_charges WHERE id=:id"), {"id": charge_id})
    with pytest.raises(fin.FinanceError, match="closed"):
        fin.create_financial_account("Historical account", "CASH", "10", "2026-01-15")
    with fees.SessionLocal() as db:
        assert db.scalar(select(FeeAdjustment.id)) is None


def test_payment_and_allocation_guards_inherit_payment_paid_at_and_service_prechecks(monkeypatch):
    _administrator()
    account_id = fin.create_financial_account("Cash box", "CASH", "0", "2026-01-01")
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    student_id, _assignment, _plan, _year, charge_ids = _fee_setup("Payment", component_count=2)
    charge_id, second_charge_id = charge_ids

    with fees.SessionLocal.begin() as db:
        payment = Payment(
            receipt_no="JAN-RECEIPT-1", student_id=student_id,
            paid_at=datetime(2026, 1, 5, 10, 0), amount_received=Decimal("100.00"),
            payment_method="CASH", is_void=False,
        )
        db.add(payment)
        db.flush()
        allocation = PaymentAllocation(
            payment_id=payment.id, monthly_fee_charge_id=charge_id,
            allocated_amount=Decimal("10.00"), created_at=datetime(2026, 1, 6, 10, 0),
        )
        db.add(allocation)
        db.flush()
        payment_id, allocation_id = payment.id, allocation.id

    fin.record_fee_payment_movement(payment_id, account_id, "tester")
    _close(period_id)

    # New allocation metadata is in a later month, but the parent receipt's
    # accounting date belongs to the closed January period.
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO payment_allocations(
            payment_id, monthly_fee_charge_id, allocated_amount, created_at)
            VALUES (:payment, :charge, 1, '2026-02-10T10:00:00')"""), {
                "payment": payment_id, "charge": second_charge_id,
            })
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO payments(
            receipt_no, student_id, paid_at, amount_received, payment_method, is_void)
            VALUES ('JAN-RECEIPT-2', :student, '2026-01-15T10:00:00', 1, 'CASH', 0)"""), {
                "student": student_id,
            })
    # SQLite date() normalizes offsets to UTC; period membership must instead
    # use the accounting calendar date written on the transaction.
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO payments(
            receipt_no, student_id, paid_at, amount_received, payment_method, is_void)
            VALUES ('JAN-RECEIPT-OFFSET', :student, '2026-01-31T23:30:00-05:00', 1, 'CASH', 0)"""), {
                "student": student_id,
            })

    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("UPDATE payment_allocations SET allocated_amount=9 WHERE id=:id"), {
            "id": allocation_id,
        })
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM payment_allocations WHERE id=:id"), {"id": allocation_id})
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("UPDATE payments SET is_void=1 WHERE id=:id"), {"id": payment_id})
    with pytest.raises(DBAPIError), fees.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM payments WHERE id=:id"), {"id": payment_id})

    # Service operations fail before writing any rows; database triggers remain
    # the final backstop if a caller bypasses the service.
    monkeypatch.setattr(fees, "_now", lambda: datetime(2026, 1, 16, 10, 0))
    with pytest.raises(fees.FeeError, match="closed"):
        fees.record_payment(student_id, "1.00", {second_charge_id: "1.00"})
    with pytest.raises(fees.FeeError, match="closed"):
        fees.void_payment(payment_id, "late void")
    with fees.SessionLocal() as db:
        assert db.scalar(select(Payment.id).where(Payment.id == payment_id)) == payment_id
        assert db.get(Payment, payment_id).is_void is False
        assert db.scalar(select(PaymentAllocation.id)) == allocation_id
        assert db.scalar(select(Payment.id).where(Payment.receipt_no == "JAN-RECEIPT-2")) is None


def test_salary_accounting_period_comes_from_period_id_and_guards_details():
    _administrator()
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    teacher_id = _new_teacher("PERIOD-TEACHER-1")
    draft_teacher_id = _new_teacher("PERIOD-TEACHER-2")
    late_insert_teacher_id = _new_teacher("PERIOD-TEACHER-3")
    with fin.SessionLocal.begin() as db:
        recognized = TeacherSalary(
            teacher_id=teacher_id, period_id=period_id, commission_basis_points=0,
            gross_commission_minor=1234, fine_minor=0, adjustment_minor=0,
            net_salary_minor=1234, status="APPROVED", calculated_at="2026-02-15T10:00:00",
        )
        draft = TeacherSalary(
            teacher_id=draft_teacher_id, period_id=period_id, commission_basis_points=0,
            gross_commission_minor=0, fine_minor=0, adjustment_minor=0,
            net_salary_minor=0, status="DRAFT", calculated_at="2026-02-15T10:00:00",
        )
        db.add_all([recognized, draft])
        db.flush()
        recognized_salary_id = recognized.salary_id
        adjustment = TeacherSalaryAdjustment(
            salary_id=draft.salary_id, adjustment_type="BONUS", amount_minor=100,
            reason="Pending payroll correction", status="PENDING",
            requested_at="2026-02-15T10:00:00", requested_by="tester",
        )
        db.add(adjustment)
        db.flush()
        salary_id, adjustment_id = draft.salary_id, adjustment.adjustment_id

    _close(period_id)
    assert fin.financial_summary("2026-01-01", "2026-01-31")["salary_recognized_minor"] == 1234

    # A late calculation timestamp must not make a closed-period salary mutable.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE teacher_salaries SET gross_commission_minor=1 WHERE salary_id=:id"), {
            "id": salary_id,
        })
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM teacher_salaries WHERE salary_id=:id"), {"id": salary_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE teacher_salary_adjustments SET reason='rewritten' WHERE adjustment_id=:id"), {
            "id": adjustment_id,
        })
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO teacher_salaries(
            teacher_id, period_id, commission_basis_points, gross_commission_minor, fine_minor,
            adjustment_minor, net_salary_minor, status, calculated_at)
            VALUES (:teacher, :period, 0, 1, 0, 0, 1, 'DRAFT', '2026-02-15T10:00:00')"""), {
                "teacher": late_insert_teacher_id, "period": period_id,
            })
    with pytest.raises(payroll_service.PayrollError, match="closed"):
        payroll_service.calculate_salary(teacher_id, period_id)

    february = fin.create_financial_period("2026-02-01", "2026-02-28")
    correction_id = fin.post_financial_correction(
        "TEACHER_SALARY", recognized_salary_id, "SALARY", "-1.00", reason="Salary overstatement",
        approved_by="Accountant", posted_on="2026-02-10",
        username="director", password=PASSWORD,
    )
    with fin.SessionLocal() as db:
        correction = db.get(FinancialCorrection, correction_id)
        assert correction.closed_period_id == period_id
        assert correction.posting_period_id == february
        assert correction.posted_on == "2026-02-10"
        logs = db.scalars(select(AuditLog).where(
            AuditLog.action == "POST_FINANCIAL_ADJUSTMENT",
        )).all()
        assert any("Salary overstatement" in (row.changed_fields or "") for row in logs)

    # A raw correction row without an authenticated administrator id is denied
    # at SQLite as well as by the service API.
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO financial_corrections(
            correction_type, target_type, target_id, ledger, amount_minor,
            closed_period_id, posting_period_id, posted_on, reason, approved_by,
            admin_id, created_at)
            VALUES ('ADJUSTMENT', 'TEACHER_SALARY', :target, 'SALARY', 1,
                    :closed, :posting, '2026-02-10', 'unauthorized', 'Tester', NULL,
                    '2026-02-10T10:00:00')"""), {
                "target": recognized_salary_id, "closed": period_id, "posting": february,
            })
    with fin.SessionLocal() as db:
        assert db.scalar(select(FinancialCorrection.correction_id)) == correction_id


def test_paid_refunds_use_paid_at_and_pending_requests_do_not_post():
    admin_id = _administrator()
    account_id = fin.create_financial_account("Refund cash", "CASH", "0", "2026-01-01")
    period_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    student_id, _assignment, _plan, _year, charge_ids = _fee_setup("Refund")
    charge_id = charge_ids[0]
    monkeypatch_time = datetime(2026, 1, 5, 10, 0)
    original_now = fees._now
    fees._now = lambda: monkeypatch_time
    try:
        payment_id, _receipt = fees.record_payment(student_id, "100.00", {charge_id: "100.00"})
    finally:
        fees._now = original_now
    with fees.SessionLocal() as db:
        allocation_id = db.scalar(select(PaymentAllocation.id).where(
            PaymentAllocation.payment_id == payment_id,
        ))
    fin.record_fee_payment_movement(payment_id, account_id, "tester")

    refund_id = fin.request_refund(payment_id, "10.00", "Approved January refund", "tester")
    pending_refund_id = fin.request_refund(payment_id, "5.00", "Second refund request", "tester")
    fin.approve_refund(
        refund_id, account_id, admin_id, "2026-01-20T10:00:00",
        [(allocation_id, "10.00")], "director",
    )
    _close(period_id)

    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO refund_allocations(refund_id, payment_allocation_id, amount_minor)
            VALUES (:refund, :allocation, 1)"""), {
                "refund": refund_id, "allocation": allocation_id,
            })
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE refund_allocations SET amount_minor=9 WHERE refund_id=:id"), {
            "id": refund_id,
        })
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM refund_allocations WHERE refund_id=:id"), {"id": refund_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("UPDATE fee_refunds SET amount_minor=1 WHERE refund_id=:id"), {"id": refund_id})
    with pytest.raises(DBAPIError), fin.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM fee_refunds WHERE refund_id=:id"), {"id": refund_id})

    with pytest.raises(fin.FinanceError, match="closed"):
        fin.approve_refund(
            pending_refund_id, account_id, admin_id, "2026-01-21T10:00:00",
            [(allocation_id, "5.00")], "director",
        )
    with fin.SessionLocal() as db:
        assert db.get(Refund, refund_id).status == "PAID"
        assert db.get(Refund, pending_refund_id).status == "PENDING"
        assert db.scalar(select(RefundAllocation.refund_allocation_id)) is not None
        assert db.scalar(select(CashMovement.movement_id).where(
            CashMovement.source_type == "REFUND", CashMovement.source_id == str(refund_id),
        )) is not None
        assert db.scalar(select(RefundAllocation.refund_allocation_id).where(
            RefundAllocation.refund_id == pending_refund_id,
        )) is None


def test_financial_correction_and_audit_roll_back_together(monkeypatch):
    _administrator()
    account_id = fin.create_financial_account("Correction cash", "CASH", "100.00", "2026-01-01")
    january_id = fin.create_financial_period("2026-01-01", "2026-01-31")
    income_id = fin.record_other_income(
        "Donation", "10.00", "2026-01-05T10:00:00", account_id, "tester",
    )
    _close(january_id)
    fin.create_financial_period("2026-02-01", "2026-02-28")

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit persistence failed")

    monkeypatch.setattr(fin, "_audit", fail_audit)
    with pytest.raises(RuntimeError, match="audit persistence failed"):
        fin.post_financial_correction(
            "OTHER_INCOME", income_id, "OTHER_INCOME", "-1.00",
            reason="Test atomic rollback", approved_by="Accountant",
            posted_on="2026-02-10", username="director", password=PASSWORD,
        )

    with fin.SessionLocal() as db:
        assert db.scalar(select(FinancialCorrection.correction_id)) is None
        assert db.scalar(select(AuditLog.log_id).where(
            AuditLog.action == "POST_FINANCIAL_ADJUSTMENT",
        )) is None
