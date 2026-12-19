"""Teacher commission salary: calculation, lifecycle, adjustments, payments, reversals."""
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from app import administrator_service as admins
from app import course_service as cs
from app import fee_service as fees
from app import finance_service as fin
from app import payroll_service as payroll
from app import teacher_service as ts
from app.academic_models import OfferingFeePlan
from app.finance_models import CashMovement
from app.models import AuditLog

PASSWORD = "Correct-Horse-1"
TODAY = date.today()


def _account(balance="5000"):
    return fin.create_financial_account("Payroll cash", "CASH", balance, TODAY.isoformat())


def _admin():
    admins.create_administrator("director", PASSWORD)
    identity = admins.authenticate_administrator("director", PASSWORD)
    return identity.admin_id


def _period(start, end):
    return fin.create_financial_period(start, end)


class Setup:
    """One offering, one enrolled student, one teacher with an active override."""

    def __init__(self, commission="25", override="30", monthly_fee="1000.00"):
        self.category = cs.create_program_category("PAYCAT", "Payroll Category")
        self.program = cs.create_program("PAYPRG", "Payroll Program", self.category)
        self.course = cs.create_course(self.program, "PAYCRS", "Payroll Course")
        level = cs.create_level(self.course, "Level P", 1)
        shift = cs.create_shift("Payroll Shift")
        term = cs.create_term("Payroll Term", "2026-01-01", "2026-12-31")
        self.offering = cs.create_offering(self.course, level, shift, term, "PAYCLS", "A", "B1",
                                           "2026-01-01", "2026-12-31")
        self.year = fees.create_academic_year("AY-PAY", date(2026, 1, 1), date(2026, 12, 31))
        self.plan = fees.create_fee_plan(self.year, "Payroll Plan")
        fees.add_fee_component(self.plan, "Tuition", monthly_fee)
        self.teacher_id, self.teacher_code = ts.create_teacher(
            {"first_name": "Pay", "last_name": "Teacher", "joining_date": "2026-01-01",
             "commission_percent": commission})
        if override is None:
            self.assignment = ts.assign_teacher(self.offering, self.teacher_id, "2026-01-01")
        else:
            self.assignment = ts.assign_teacher(self.offering, self.teacher_id, "2026-01-01",
                                                commission_percent=override)
        from app import student_service
        self.student_id, _ = student_service.save_student(
            {"first_name": "Pay", "father_name": "Student", "admission_date": "2026-01-01"})
        self.enrollment = self.enroll(self.student_id, "2026-01-01")
        with fees.SessionLocal() as db:
            from app.fee_models import StudentFeeAssignment
            self.fee_assignment = db.scalar(select(StudentFeeAssignment.id).where(
                StudentFeeAssignment.enrollment_id == self.enrollment))

    def enroll(self, student_id, start="2026-01-01", offering=None):
        offering = offering or self.offering
        with fees.SessionLocal() as db:
            db.add(OfferingFeePlan(offering_id=offering, valid_from="2026-01-01",
                                   fee_plan_id=self.plan, approved_by="Administrator",
                                   approved_at=datetime.now().isoformat()))
            db.commit()
        return cs.enroll_student_in_offering(student_id, offering, start)

    def fee_charge(self, student_id=None, enrollment=None):
        with fees.SessionLocal() as db:
            from app.fee_models import MonthlyFeeCharge, StudentFeeAssignment
            assignment = db.scalar(select(StudentFeeAssignment.id).where(
                StudentFeeAssignment.enrollment_id == (enrollment or self.enrollment)))
        fees.generate_monthly_charges(assignment, 2026)
        with fees.SessionLocal() as db:
            from app.fee_models import MonthlyFeeCharge, StudentFeeAssignment
            rows = db.scalars(select(MonthlyFeeCharge).join(
                StudentFeeAssignment, StudentFeeAssignment.id == MonthlyFeeCharge.student_fee_assignment_id
            ).where(StudentFeeAssignment.enrollment_id == (enrollment or self.enrollment),
                    MonthlyFeeCharge.billing_month == 1)).all()
            return {row.id: row for row in rows}


def _pay(setup, charges, amount, when):
    """Record a payment directly on a January 2026 charge (a period already open)."""
    from app.fee_models import Payment, PaymentAllocation
    with fees.SessionLocal() as db:
        row = Payment(receipt_no=f"R-{when.timestamp()}", student_id=setup.student_id,
                      paid_at=when, amount_received=Decimal(amount), payment_method="CASH",
                      is_void=False)
        db.add(row)
        db.flush()
        allocation_ids = []
        for charge_id, value in charges.items():
            allocation = PaymentAllocation(payment_id=row.id, monthly_fee_charge_id=charge_id,
                                           allocated_amount=Decimal(value), created_at=when)
            db.add(allocation)
            db.flush()
            allocation_ids.append(allocation.id)
        db.commit()
        return row.id, allocation_ids


def _refund(payment_id, allocation_ids, amount, paid_at, admin_id, account_id):
    allocations = [(allocation_ids[0], str(amount))]
    refund_id = fin.request_refund(payment_id, amount, "Fee refund", "tester")
    fin.approve_refund(refund_id, account_id, admin_id, paid_at.isoformat(), allocations, "tester")
    return refund_id


# ---------------------------------------------------------------- commission math
def test_commission_rounding_is_half_up_per_line_in_pul():
    assert payroll.commission_for(100000, 3000) == 30000
    assert payroll.commission_for(1, 5000) == 1  # 0.5 pul rounds up
    assert payroll.commission_for(1, 4000) == 0
    assert payroll.commission_for(1999, 2500) == 500  # 499.75 rounds up to 500
    assert payroll.commission_for(0, 3000) == 0
    assert payroll.commission_for(100000, 0) == 0


def test_fee_received_commission_uses_offering_override_and_teacher_default():
    setup = Setup(commission="25", override="30")
    charges = setup.fee_charge()
    setup_open = _period("2026-01-01", "2026-01-31")
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    preview = payroll.preview_salary(setup.teacher_id, setup_open)
    assert preview["gross_commission_minor"] == 30000
    assert preview["lines"][0]["line_type"] == "FEE_RECEIVED"
    assert preview["lines"][0]["rate_bps"] == 3000
    assert preview["lines"][0]["commission_base_minor"] == 100000
    salary_id = payroll.calculate_salary(setup.teacher_id, setup_open, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].status == "DRAFT"
    assert detail["salary"].gross_commission_minor == 30000
    assert detail["salary"].net_salary_minor == 30000
    # The salary header snapshots the teacher's effective default rate; the
    # per-line rate stays the offering override actually used for the commission.
    assert detail["salary"].commission_basis_points == 2500
    assert len(detail["lines"]) == 1
    assert detail["lines"][0]["line"].commission_minor == 30000
    assert detail["lines"][0]["offering_name"] == "PAYCLS"
    # Recalculation is idempotent and keeps the same salary row and a single line.
    again = payroll.calculate_salary(setup.teacher_id, setup_open, "tester")
    assert again == salary_id
    detail = payroll.salary_detail(salary_id)
    assert len(detail["lines"]) == 1 and detail["salary"].gross_commission_minor == 30000


def test_two_teachers_on_same_offering_use_their_own_assignment_rates():
    setup = Setup(commission="25", override="30")
    second_teacher, _ = ts.create_teacher({
        "first_name": "Second", "last_name": "Teacher", "joining_date": "2026-01-01",
        "commission_percent": "5",
    })
    ts.assign_teacher(setup.offering, second_teacher, "2026-01-01", commission_percent="10")
    charges = setup.fee_charge()
    period_id = _period("2026-01-01", "2026-01-31")
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))

    first = payroll.preview_salary(setup.teacher_id, period_id)
    second = payroll.preview_salary(second_teacher, period_id)
    assert first["gross_commission_minor"] == 30000
    assert first["lines"][0]["rate_bps"] == 3000
    assert second["gross_commission_minor"] == 10000
    assert second["lines"][0]["rate_bps"] == 1000
    assert first["lines"][0]["payment_allocation_id"] == second["lines"][0]["payment_allocation_id"]


def test_unpaid_fees_do_not_generate_salary_lines():
    setup = Setup(commission="25", override="30")
    period_id = _period("2026-01-01", "2026-01-31")
    setup.fee_charge()
    preview = payroll.preview_salary(setup.teacher_id, period_id)
    assert preview["gross_commission_minor"] == 0
    assert preview["lines"] == []


def test_teacher_default_rate_used_when_offering_has_no_override():
    setup = Setup(commission="25", override=None)
    charges = setup.fee_charge()
    period_id = _period("2026-01-01", "2026-01-31")
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 12, 9, 0))
    preview = payroll.preview_salary(setup.teacher_id, period_id)
    assert preview["lines"][0]["rate_bps"] == 2500
    assert preview["lines"][0]["teacher_assignment_id"] == setup.assignment
    assert preview["gross_commission_minor"] == 25000
    assert preview["commission_basis_points"] == 2500


def test_refund_paid_in_period_creates_negative_commission_line():
    setup = Setup(commission="25", override="30")
    admin_id = _admin()
    account = _account("10000")
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    charge_id = next(iter(charges))
    payment_id, allocation_ids = _pay(setup, {charge_id: "1000.00"}, "1000.00",
                                      datetime(2026, 1, 10, 9, 0))
    payment = fin.record_fee_payment_movement(payment_id, account, "tester")
    assert payment
    first = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    assert payroll.salary_detail(first)["salary"].gross_commission_minor == 30000
    # A paid refund of 400 AFN in January reduces the receipt base for the same
    # teacher at the original receipt date's rate (30% of 400 = 120 AFN).
    _refund(payment_id, allocation_ids, "400.00", datetime(2026, 1, 20, 11, 0), admin_id, account)
    recalculated = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    assert recalculated == first
    detail = payroll.salary_detail(first)
    assert detail["salary"].gross_commission_minor == 30000 - 12000
    assert detail["salary"].net_salary_minor == 18000
    types = [line["line"].line_type for line in detail["lines"]]
    assert types == ["FEE_RECEIVED", "REFUND_ADJUSTMENT"]
    refund_line = detail["lines"][1]["line"]
    assert refund_line.commission_minor == -12000
    assert refund_line.commission_base_minor == 40000
    assert refund_line.refund_id is not None


def test_refund_attributed_to_original_receipt_date_rate():
    setup = Setup(commission="20", override=None)
    charges = setup.fee_charge()
    charge_id = next(iter(charges))
    admin_id = _admin()
    account = _account("10000")
    january = _period("2026-01-01", "2026-01-31")
    february = _period("2026-02-01", "2026-02-28")
    payment_id, allocation_ids = _pay(setup, {charge_id: "1000.00"}, "1000.00",
                                      datetime(2026, 1, 10, 9, 0))
    fin.record_fee_payment_movement(payment_id, account, "tester")
    # Rate changes on Feb 1: the January receipt keeps 20%; the refund paid in
    # February is attributed to the original receipt date and therefore uses the
    # January rate, not the new 50% default.
    ts.set_teacher_commission(setup.teacher_id, "50", "2026-02-01", "Raise")
    _refund(payment_id, allocation_ids, "200.00", datetime(2026, 2, 5, 10, 0), admin_id, account)
    january_salary = payroll.calculate_salary(setup.teacher_id, january, "tester")
    assert payroll.salary_detail(january_salary)["salary"].gross_commission_minor == 20000
    february_salary = payroll.calculate_salary(setup.teacher_id, february, "tester")
    detail = payroll.salary_detail(february_salary)
    assert [line["line"].line_type for line in detail["lines"]] == ["REFUND_ADJUSTMENT"]
    assert detail["lines"][0]["line"].rate_bps == 2000
    assert detail["salary"].gross_commission_minor == 0  # max(0, -4000)


# ---------------------------------------------------------------- lifecycle
def test_salary_lifecycle_status_flow_and_protection():
    setup = Setup()
    admin_id = _admin()
    account = _account()
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.record_salary_payment(salary_id, account, "100.00", "2026-01-20T10:00:00",
                                      "CASH", "R-1", "tester")  # draft cannot be paid
    with pytest.raises(payroll.PayrollError):
        payroll.approve_salary(salary_id, 999, "tester")  # unknown admin
    payroll.approve_salary(salary_id, admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].status == "APPROVED"
    assert detail["salary"].approved_by_admin_id == admin_id
    assert detail["salary"].approved_at
    with pytest.raises(payroll.PayrollError):
        payroll.approve_salary(salary_id, admin_id, "tester")  # double approve
    with pytest.raises(payroll.PayrollError):
        payroll.calculate_salary(setup.teacher_id, period_id, "tester")  # no overwrite
    # Partial payment.
    payment_id = payroll.record_salary_payment(
        salary_id, account, "100.00", "2026-01-20T10:00:00", "CASH", "SAL-1", "tester")
    assert payroll.salary_detail(salary_id)["salary"].status == "PARTIALLY_PAID"
    assert payroll.salary_detail(salary_id)["paid_minor"] == 10000
    # Overpayment is rejected.
    with pytest.raises(payroll.PayrollError):
        payroll.record_salary_payment(salary_id, account, "250.00", "2026-01-21T10:00:00",
                                      "CASH", "SAL-2", "tester")
    # Duplicate receipt rejected.
    with pytest.raises(payroll.PayrollError):
        payroll.record_salary_payment(salary_id, account, "50.00", "2026-01-21T10:00:00",
                                      "CASH", "SAL-1", "tester")
    # Full payment.
    second = payroll.record_salary_payment(salary_id, account, "200.00", "2026-01-25T10:00:00",
                                           "BANK", "SAL-2", "tester")
    assert second != payment_id
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].status == "PAID"
    assert detail["paid_minor"] == 30000 and detail["outstanding_minor"] == 0
    with pytest.raises(payroll.PayrollError):
        payroll.record_salary_payment(salary_id, account, "1.00", "2026-01-26T10:00:00",
                                      "CASH", "SAL-3", "tester")  # nothing outstanding
    # Movement ledger integrates with finance: one OUT per payment.
    with fin.SessionLocal() as db:
        movements = db.scalars(select(CashMovement).where(
            CashMovement.source_type == "SALARY_PAYMENT")).all()
        assert len(movements) == 2
        assert all(m.direction == "OUT" and m.status == "CONFIRMED" for m in movements)
        assert sorted(m.amount_minor for m in movements) == [10000, 20000]
    # Void requires no confirmed payment; reverse first.
    with pytest.raises(payroll.PayrollError):
        payroll.void_salary(salary_id, "Mistake", "tester")
    first_reversal = payroll.reverse_salary_payment(payment_id, "Overpaid cash", "tester",
                                                     "2026-01-28T10:00:00")
    assert first_reversal
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].status == "PARTIALLY_PAID"
    assert detail["paid_minor"] == 20000
    with fin.SessionLocal() as db:
        reversal = db.scalars(select(CashMovement).where(
            CashMovement.source_type == "SALARY_PAYMENT_REVERSAL")).all()
        assert len(reversal) == 1 and reversal[0].direction == "IN" and reversal[0].amount_minor == 10000
    with pytest.raises(payroll.PayrollError):
        payroll.reverse_salary_payment(payment_id, "Again", "tester")  # already void
    payroll.reverse_salary_payment(second, "Also wrong", "tester", "2026-01-29T10:00:00")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].status == "APPROVED" and detail["paid_minor"] == 0
    payroll.void_salary(salary_id, "Wrong teacher", "tester")
    assert payroll.salary_detail(salary_id)["salary"].status == "VOID"
    assert payroll.salary_detail(salary_id)["salary"].void_reason == "Wrong teacher"
    with pytest.raises(payroll.PayrollError):
        payroll.void_salary(salary_id, "Again", "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.calculate_salary(setup.teacher_id, period_id, "tester")  # void cannot recalc
    with pytest.raises(payroll.PayrollError):
        payroll.request_salary_adjustment(salary_id, "BONUS", "50", "Late fee share", "tester")


def test_salary_adjustments_must_be_approved_and_respect_paid_amount():
    setup = Setup()
    admin_id = _admin()
    account = _account()
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.request_salary_adjustment(salary_id, "WRONG", "50", "Reason", "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.request_salary_adjustment(salary_id, "BONUS", "50", "  ", "tester")
    bonus = payroll.request_salary_adjustment(salary_id, "BONUS", "50", "Extra classes", "tester")
    deduction = payroll.request_salary_adjustment(salary_id, "DEDUCTION", "20", "Advance taken", "tester")
    pending = payroll.list_salary_adjustments(salary_id)
    assert [(a.adjustment_type, a.amount_minor, a.status) for a in pending] == [
        ("BONUS", 5000, "PENDING"), ("DEDUCTION", -2000, "PENDING")]
    # A DRAFT salary cannot have an approved adjustment.
    with pytest.raises(payroll.PayrollError):
        payroll.decide_salary_adjustment(bonus, "APPROVED", admin_id, "tester")
    payroll.approve_salary(salary_id, admin_id, "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.decide_salary_adjustment(bonus, "MAYBE", admin_id, "tester")
    payroll.decide_salary_adjustment(bonus, "APPROVED", admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].adjustment_minor == 5000
    assert detail["salary"].net_salary_minor == 35000
    payroll.decide_salary_adjustment(deduction, "APPROVED", admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].adjustment_minor == 3000
    assert detail["salary"].net_salary_minor == 33000
    with pytest.raises(payroll.PayrollError):
        payroll.decide_salary_adjustment(bonus, "REJECTED", admin_id, "tester")  # decided
    # Pay part of it, then a deduction that would drop net below paid is refused.
    payroll.record_salary_payment(salary_id, account, "300.00", "2026-01-20T10:00:00",
                                  "CASH", "ADJ-1", "tester")
    big = payroll.request_salary_adjustment(salary_id, "DEDUCTION", "100", "Too big", "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.decide_salary_adjustment(big, "APPROVED", admin_id, "tester")
    payroll.decide_salary_adjustment(big, "REJECTED", admin_id, "tester")
    assert [a.status for a in payroll.list_salary_adjustments(salary_id)][-1] == "REJECTED"
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].net_salary_minor == 33000
    assert detail["salary"].status == "PARTIALLY_PAID"


def test_adjustment_cannot_reduce_net_below_amount_already_paid():
    setup = Setup()
    admin_id = _admin()
    account = _account()
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    payroll.approve_salary(salary_id, admin_id, "tester")
    payroll.record_salary_payment(salary_id, account, "100.00", "2026-01-20T10:00:00",
                                  "CASH", "ST-1", "tester")
    assert payroll.salary_detail(salary_id)["salary"].status == "PARTIALLY_PAID"
    # A 250 AFN deduction would drop net to 50 AFN, below the 100 AFN already
    # paid: the decision is refused and the adjustment stays PENDING.
    deduction = payroll.request_salary_adjustment(salary_id, "DEDUCTION", "250", "Advance", "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.decide_salary_adjustment(deduction, "APPROVED", admin_id, "tester")
    remaining = [a for a in payroll.list_salary_adjustments(salary_id) if a.adjustment_id == deduction]
    assert remaining[0].status == "PENDING"
    payroll.decide_salary_adjustment(deduction, "REJECTED", admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].net_salary_minor == 30000
    assert detail["salary"].status == "PARTIALLY_PAID"
    # Approving a bonus keeps it PARTIALLY_PAID with more outstanding.
    bonus_id = payroll.request_salary_adjustment(salary_id, "BONUS", "50", "Extra", "tester")
    payroll.decide_salary_adjustment(bonus_id, "APPROVED", admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].net_salary_minor == 35000
    assert detail["salary"].status == "PARTIALLY_PAID"
    assert detail["outstanding_minor"] == 25000
    # A deduction that brings net down to exactly the amount already paid
    # (300 + 50 - 250 = 100 AFN paid) marks the salary PAID.
    down = payroll.request_salary_adjustment(salary_id, "DEDUCTION", "250", "Adjust to paid", "tester")
    payroll.decide_salary_adjustment(down, "APPROVED", admin_id, "tester")
    detail = payroll.salary_detail(salary_id)
    assert detail["salary"].net_salary_minor == 10000
    assert detail["salary"].status == "PAID"


def test_void_payment_posts_idempotent_cash_reversal_and_keeps_history():
    _admin()
    setup = Setup()
    account = _account("5000")
    charges = setup.fee_charge()
    payment_id, _ = _pay(setup, {next(iter(charges)): "100.00"}, "100.00",
                         datetime(2026, 1, 15, 10, 0))
    movement_id = fin.record_fee_payment_movement(payment_id, account, "tester")
    from app.fee_models import Payment
    from app.finance_models import CashMovement

    fees.void_payment(payment_id, actor="director", reason="duplicate receipt",
                      admin_username="director", admin_password=PASSWORD)
    with fin.SessionLocal() as db:
        payment = db.get(Payment, payment_id)
        movement = db.get(CashMovement, movement_id)
        reversal = db.scalar(select(CashMovement).where(
            CashMovement.source_type == "PAYMENT_VOID", CashMovement.source_id == str(payment_id)))
        assert payment.is_void is True
        assert movement.direction == "IN" and movement.status == "CONFIRMED"
        assert reversal.direction == "OUT" and reversal.amount_minor == 10000
        assert reversal.account_id == account and reversal.reason == "duplicate receipt"
    # Repeated request is a no-op and does not add a second reversal.
    fees.void_payment(payment_id, actor="director", reason="duplicate request",
                      admin_username="director", admin_password=PASSWORD)
    with fin.SessionLocal() as db:
        assert len(db.scalars(select(CashMovement).where(
            CashMovement.source_type == "PAYMENT_VOID", CashMovement.source_id == str(payment_id))).all()) == 1
    summary = fin.financial_summary("2026-01-01", TODAY.isoformat())
    assert summary["cash_bank_balance_minor"] == 500000  # original cash plus equal/opposite void leg


def test_void_payment_rejects_mismatched_movement_without_mutating_payment():
    _admin()
    setup = Setup()
    account = _account("5000")
    charges = setup.fee_charge()
    payment_id, _ = _pay(setup, {next(iter(charges)): "100.00"}, "100.00",
                         datetime(2026, 1, 15, 10, 0))
    movement_id = fin.record_fee_payment_movement(payment_id, account, "tester")
    from app.fee_models import Payment
    from app.finance_models import CashMovement
    with fin.SessionLocal.begin() as db:
        db.get(CashMovement, movement_id).amount_minor = 999
    with pytest.raises(fees.FeeError):
        fees.void_payment(payment_id, actor="director", reason="bad movement",
                          admin_username="director", admin_password=PASSWORD)
    with fin.SessionLocal() as db:
        assert not db.get(Payment, payment_id).is_void
        assert db.scalar(select(CashMovement).where(
            CashMovement.source_type == "PAYMENT_VOID", CashMovement.source_id == str(payment_id))) is None


def test_payment_void_requires_authenticated_administrator():
    _admin()
    setup = Setup()
    charges = setup.fee_charge()
    payment_id, _ = _pay(setup, {next(iter(charges)): "100.00"}, "100.00",
                         datetime(2026, 1, 15, 10, 0))
    with pytest.raises(fees.FeeError, match="authentication failed"):
        fees.void_payment(payment_id, reason="test", admin_username="director", admin_password="wrong")
    with pytest.raises(fees.FeeError, match="authentication is required"):
        fees.void_payment(payment_id, reason="test")
    from app.fee_models import Payment
    with fin.SessionLocal() as db:
        assert db.get(Payment, payment_id).is_void is False


def test_uncosted_void_and_guard_triggers_at_database_layer():
    setup = Setup()
    admin_id = _admin()
    account = _account()
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    from app.finance_models import (
        TeacherSalary,
        TeacherSalaryAdjustment,
        TeacherSalaryLine,
    )
    with payroll.SessionLocal() as db:
        # Draft figures can change.
        db.execute(TeacherSalary.__table__.update().where(
            TeacherSalary.salary_id == salary_id).values(net_salary_minor=1))
        db.commit()
    with payroll.SessionLocal() as db:
        db.execute(TeacherSalary.__table__.update().where(
            TeacherSalary.salary_id == salary_id).values(net_salary_minor=30000))
        db.commit()
    payroll.approve_salary(salary_id, admin_id, "tester")
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalary.__table__.update().where(
                TeacherSalary.salary_id == salary_id).values(net_salary_minor=99999))
            db.commit()
        db.rollback()
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalaryLine.__table__.insert().values(
                salary_id=salary_id, teacher_id=setup.teacher_id, line_type="FEE_RECEIVED",
                commission_base_minor=1, rate_bps=100, commission_minor=1, created_at="x"))
            db.commit()
        db.rollback()
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalaryLine.__table__.delete())
            db.commit()
        db.rollback()
    # Approved salary cannot be deleted.
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalary.__table__.delete().where(
                TeacherSalary.salary_id == salary_id))
            db.commit()
        db.rollback()
    # Adjustments: non-pending rows are locked and cannot be deleted.
    adjustment_id = payroll.request_salary_adjustment(salary_id, "BONUS", "10", "Locked", "tester")
    payroll.decide_salary_adjustment(adjustment_id, "APPROVED", admin_id, "tester")
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalaryAdjustment.__table__.update().where(
                TeacherSalaryAdjustment.adjustment_id == adjustment_id).values(amount_minor=999))
            db.commit()
        db.rollback()
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherSalaryAdjustment.__table__.delete())
            db.commit()
        db.rollback()
    # Salary payments are append-only evidence: figures immutable, no delete.
    from app.finance_models import SalaryPayment as SP
    payment_id = payroll.record_salary_payment(
        salary_id, account, "100.00", "2026-01-20T10:00:00", "CASH", "LOCK-1", "tester")
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(SP.__table__.update().where(
                SP.salary_payment_id == payment_id).values(amount_minor=1))
            db.commit()
        db.rollback()
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(SP.__table__.delete())
            db.commit()
        db.rollback()
    payroll.reverse_salary_payment(payment_id, "Wrong amount", "tester", "2026-01-22T10:00:00")
    with payroll.SessionLocal() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(SP.__table__.update().where(
                SP.salary_payment_id == payment_id).values(status="CONFIRMED"))
            db.commit()
        db.rollback()


def test_closed_period_blocks_salary_operations():
    setup = Setup()
    admin_id = _admin()
    account = _account("10000")
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    payment_id, _ = _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00",
                         datetime(2026, 1, 15, 10, 0))
    fin.record_fee_payment_movement(payment_id, account, "tester")
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    payroll.approve_salary(salary_id, admin_id, "tester")
    fin.submit_period_for_review(period_id, "tester")
    fin.close_financial_period(period_id, admin_id, "director")
    with pytest.raises(payroll.PayrollError):
        payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.record_salary_payment(salary_id, account, "100.00", "2026-01-20T10:00:00",
                                      "CASH", "CLOSED-1", "tester")
    with pytest.raises(payroll.PayrollError):
        payroll.request_salary_adjustment(salary_id, "BONUS", "10", "Closed", "tester")


def test_payment_summary_totals_by_status_and_period():
    setup = Setup()
    admin_id = _admin()
    account = _account("50000")
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    second_teacher, _ = ts.create_teacher({"first_name": "Second", "joining_date": "2026-01-01",
                                           "commission_percent": "0"})
    ts.assign_teacher(setup.offering, second_teacher, "2026-01-01", commission_percent="0")
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    second_salary = payroll.calculate_salary(second_teacher, period_id, "tester")
    assert payroll.salary_detail(second_salary)["salary"].gross_commission_minor == 0
    summary = payroll.salary_payment_summary(period_id=period_id)
    assert summary["DRAFT"]["count"] == 2
    assert summary["NET_TOTAL_MINOR"] == 0  # drafts are not a liability yet
    payroll.approve_salary(salary_id, admin_id, "tester")
    payroll.approve_salary(second_salary, admin_id, "tester")
    payroll.record_salary_payment(salary_id, account, "100.00", "2026-01-20T10:00:00",
                                  "CASH", "SUM-1", "tester")
    summary = payroll.salary_payment_summary(period_id=period_id)
    assert summary["APPROVED"]["count"] == 1  # the zero second salary
    assert summary["PARTIALLY_PAID"]["count"] == 1
    assert summary["DRAFT"]["count"] == 0
    assert summary["PAID_TOTAL_MINOR"] == 10000
    assert summary["NET_TOTAL_MINOR"] == 30000
    assert summary["OUTSTANDING_MINOR"] == 20000
    payroll.record_salary_payment(salary_id, account, "200.00", "2026-01-21T10:00:00",
                                  "CASH", "SUM-2", "tester")
    summary = payroll.salary_payment_summary(period_id=period_id)
    assert summary["PAID"]["count"] == 1 and summary["PAID_TOTAL_MINOR"] == 30000
    assert summary["OUTSTANDING_MINOR"] == 0
    statuses = [s.status for s in payroll.list_salaries(period_id=period_id)]
    assert sorted(statuses) == ["APPROVED", "PAID"]
    assert len(payroll.list_salaries(period_id=period_id, status="PAID")) == 1
    assert len(payroll.list_salaries(teacher_id=setup.teacher_id)) == 1
    assert [p.period_id for p in payroll.list_periods()] == [period_id]
    assert [a.account_name for a in payroll.list_accounts()] == ["Payroll cash"]


def test_audit_trail_records_every_payroll_step():
    setup = Setup()
    admin_id = _admin()
    account = _account()
    period_id = _period("2026-01-01", "2026-01-31")
    charges = setup.fee_charge()
    _pay(setup, {next(iter(charges)): "1000.00"}, "1000.00", datetime(2026, 1, 15, 10, 0))
    salary_id = payroll.calculate_salary(setup.teacher_id, period_id, "tester")
    payroll.approve_salary(salary_id, admin_id, "tester")
    adjustment = payroll.request_salary_adjustment(salary_id, "BONUS", "10", "Bonus", "tester")
    payroll.decide_salary_adjustment(adjustment, "APPROVED", admin_id, "tester")
    payment = payroll.record_salary_payment(
        salary_id, account, "50.00", "2026-01-20T10:00:00", "CASH", "AUD-1", "tester")
    payroll.reverse_salary_payment(payment, "Wrong", "tester", "2026-01-21T10:00:00")
    payroll.void_salary(salary_id, "Cancelled", "tester")
    with payroll.SessionLocal() as db:
        actions = [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.log_id)).all()]
    for expected in ("CALCULATE_TEACHER_SALARY", "APPROVE_TEACHER_SALARY",
                     "REQUEST_SALARY_ADJUSTMENT", "APPROVE_SALARY_ADJUSTMENT",
                     "PAY_TEACHER_SALARY", "REVERSE_TEACHER_SALARY_PAYMENT",
                     "VOID_TEACHER_SALARY"):
        assert expected in actions, expected
