# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Transactional financial operations layered on existing fee records.

Legacy fee amounts use Decimal(12,2); new ledger values use integer AFN pul
(1 AFN = 100 pul). Conversions are exact and reject sub-pul precision.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import (
    Administrator,
    AttendancePolicy,
    Teacher,
    TeacherAssignment,
    TeacherAttendance,
)
from app.database import SessionLocal
from app.fee_models import Payment, PaymentAllocation
from app.finance_models import (
    CashMovement,
    Expense,
    ExpenseCategory,
    FinancialAccount,
    FinancialClose,
    FinancialPeriod,
    OtherIncome,
    Refund,
    RefundAllocation,
    SalaryPayment,
    TeacherSalary,
)
from app.models import AuditLog

PULS_PER_AFN = 100

class FinanceError(ValueError):
    pass

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _money(value, *, allow_zero: bool = False) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise FinanceError("Amount must be a valid decimal AFN amount.") from exc
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise FinanceError("Amount must be greater than zero." if not allow_zero else "Amount cannot be negative.")
    scaled = amount * PULS_PER_AFN
    integral = scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    if scaled != integral:
        raise FinanceError("Amount may have at most two decimal places.")
    return int(integral)

def _afn(puls: int) -> Decimal:
    return (Decimal(puls) / PULS_PER_AFN).quantize(Decimal("0.01"))

def _audit(db, action: str, entity: str, record_id: int, actor: str | None, reason: str | None = None):
    db.add(AuditLog(
        student_id=None, action=action, changed_fields=json.dumps({"entity": entity, "id": record_id, "reason": reason}, ensure_ascii=False),
        action_date=_now(), actor=actor or "Administrator",
    ))

def create_financial_period(period_start: str, period_end: str) -> int:
    try:
        start, end = date.fromisoformat(period_start), date.fromisoformat(period_end)
    except ValueError as exc:
        raise FinanceError("Financial period dates must use YYYY-MM-DD.") from exc
    if end < start:
        raise FinanceError("Financial period end cannot precede its start.")
    with SessionLocal.begin() as db:
        overlaps = db.scalars(select(FinancialPeriod).where(
            FinancialPeriod.period_start <= period_end, FinancialPeriod.period_end >= period_start)).all()
        if overlaps:
            raise FinanceError("Financial period overlaps an existing period.")
        row = FinancialPeriod(period_start=period_start, period_end=period_end, status="OPEN")
        db.add(row); db.flush()
        return row.period_id


def submit_period_for_review(period_id: int, actor: str | None = None) -> None:
    with SessionLocal.begin() as db:
        period = db.get(FinancialPeriod, period_id)
        if not period or period.status != "OPEN":
            raise FinanceError("Only an open financial period can be submitted for review.")
        period.status = "REVIEW"
        _audit(db, "SUBMIT_FINANCIAL_PERIOD_REVIEW", "financial_periods", period_id, actor)


def create_expense_category(code: str, name: str) -> int:
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise FinanceError("Expense category code and name are required.")
    try:
        with SessionLocal.begin() as db:
            row = ExpenseCategory(code=code, name=name, is_active=1)
            db.add(row); db.flush()
            return row.category_id
    except IntegrityError as exc:
        raise FinanceError("Expense category code or name already exists.") from exc


def create_financial_account(name: str, account_type: str, opening_balance="0", opening_date: str | None = None) -> int:
    name = (name or "").strip()
    if not name or account_type not in {"CASH", "BANK"}:
        raise FinanceError("Provide an account name and CASH or BANK type.")
    opening_minor = _money(opening_balance, allow_zero=True)
    opening_date = opening_date or date.today().isoformat()
    try:
        date.fromisoformat(opening_date)
    except ValueError as exc:
        raise FinanceError("Opening date must use YYYY-MM-DD.") from exc
    try:
        with SessionLocal.begin() as db:
            row = FinancialAccount(account_name=name, account_type=account_type, currency_code="AFN",
                                   opening_balance_minor=opening_minor, opening_date=opening_date or date.today().isoformat(), is_active=1)
            db.add(row); db.flush()
            _audit(db, "CREATE_FINANCIAL_ACCOUNT", "financial_accounts", row.account_id, None)
            return row.account_id
    except IntegrityError as exc:
        raise FinanceError("Account name already exists or violates a database constraint.") from exc

def _check_open_period(db, when: str) -> None:
    period = db.scalar(select(FinancialPeriod).where(FinancialPeriod.period_start <= when[:10], FinancialPeriod.period_end >= when[:10]))
    if period and period.status == "CLOSED":
        raise FinanceError("This date is in a closed financial period; post a documented correction in an open period.")

def _ensure_funds(db, account: FinancialAccount, when: str, amount: int) -> None:
    incoming = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
        CashMovement.account_id == account.account_id, CashMovement.status == "CONFIRMED",
        CashMovement.direction == "IN", CashMovement.occurred_at <= when)) or 0
    outgoing = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
        CashMovement.account_id == account.account_id, CashMovement.status == "CONFIRMED",
        CashMovement.direction == "OUT", CashMovement.occurred_at <= when)) or 0
    if account.opening_balance_minor + int(incoming) - int(outgoing) < amount:
        raise FinanceError("Insufficient recorded account balance for this cash movement.")


def _movement(db, account_id: int, when: str, direction: str, amount: int, source_type: str, source_id: int | str, transfer_group: str | None = None):
    db.add(CashMovement(account_id=account_id, occurred_at=when, direction=direction, amount_minor=amount,
                        source_type=source_type, source_id=str(source_id), transfer_group_id=transfer_group, status="CONFIRMED"))

def create_expense(category_id: int, amount, incurred_on: str, description: str, recipient_name: str | None = None, course_id: int | None = None, actor: str | None = None) -> int:
    value = _money(amount)
    try:
        date.fromisoformat(incurred_on)
        if not (description or "").strip(): raise FinanceError("Expense description is required.")
        with SessionLocal.begin() as db:
            _check_open_period(db, incurred_on)
            if not db.get(ExpenseCategory, category_id): raise FinanceError("Expense category not found.")
            row = Expense(category_id=category_id, incurred_on=incurred_on, description=description.strip(),
                          recipient_name=(recipient_name or "").strip() or None, amount_minor=value,
                          course_id=course_id, status="APPROVED", created_at=_now())
            db.add(row); db.flush(); _audit(db, "CREATE_EXPENSE", "expenses", row.expense_id, actor)
            return row.expense_id
    except ValueError as exc:
        if isinstance(exc, FinanceError): raise
        raise FinanceError("Expense date must be YYYY-MM-DD.") from exc

def record_expense_payment(expense_id: int, account_id: int, amount, paid_at: str, method: str, actor: str | None = None) -> int:
    value = _money(amount)
    try:
        when = datetime.fromisoformat(paid_at)
    except ValueError as exc:
        raise FinanceError("Payment timestamp must be ISO format.") from exc
    with SessionLocal.begin() as db:
        _check_open_period(db, when.isoformat())
        expense = db.get(Expense, expense_id)
        account = db.get(FinancialAccount, account_id)
        if not expense or expense.status != "APPROVED" or not account or not account.is_active:
            raise FinanceError("Approved expense and active account are required.")
        settled = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
            CashMovement.source_type == "EXPENSE", CashMovement.source_id == str(expense_id), CashMovement.direction == "OUT", CashMovement.status == "CONFIRMED")) or 0
        if settled + value > expense.amount_minor:
            raise FinanceError("Payment exceeds the outstanding approved expense balance.")
        _ensure_funds(db, account, when.isoformat(), value)
        movement = CashMovement(account_id=account_id, occurred_at=when.isoformat(), direction="OUT", amount_minor=value,
                                source_type="EXPENSE", source_id=str(expense_id), status="CONFIRMED", reason=method)
        db.add(movement); db.flush(); _audit(db, "PAY_EXPENSE", "expenses", expense_id, actor, method)
        return movement.movement_id

def record_fee_payment_movement(payment_id: int, account_id: int, actor: str | None = None) -> int:
    """Explicitly bind a confirmed legacy fee receipt to its real cash/bank account."""
    with SessionLocal.begin() as db:
        payment = db.get(Payment, payment_id)
        account = db.get(FinancialAccount, account_id)
        if not payment or payment.is_void or not account or not account.is_active:
            raise FinanceError("Confirmed payment and active account are required.")
        when = payment.paid_at.isoformat()
        _check_open_period(db, when)
        exists = db.scalar(select(CashMovement).where(CashMovement.source_type == "PAYMENT", CashMovement.source_id == str(payment_id)))
        if exists:
            raise FinanceError("This receipt already has a cash movement.")
        amount = _money(payment.amount_received)
        movement = CashMovement(account_id=account_id, occurred_at=when, direction="IN", amount_minor=amount,
                                source_type="PAYMENT", source_id=str(payment_id), status="CONFIRMED")
        db.add(movement); db.flush(); _audit(db, "RECONCILE_FEE_RECEIPT", "payments", payment_id, actor)
        return movement.movement_id


def approve_teacher_salary(salary_id: int, admin_id: int, actor: str | None = None) -> None:
    with SessionLocal.begin() as db:
        salary = db.get(TeacherSalary, salary_id)
        period = db.get(FinancialPeriod, salary.period_id) if salary else None
        if not salary or salary.status != "DRAFT" or not period or period.status == "CLOSED" or not db.get(Administrator, admin_id):
            raise FinanceError("Draft salary in an open period and a valid administrator are required.")
        salary.status = "APPROVED"
        salary.approved_by_admin_id = admin_id
        salary.approved_at = _now()
        _audit(db, "APPROVE_TEACHER_SALARY", "teacher_salaries", salary_id, actor)


def pay_teacher_salary(salary_id: int, account_id: int, amount, paid_at: str, method: str, receipt_no: str, actor: str | None = None) -> int:
    value = _money(amount)
    try: when = datetime.fromisoformat(paid_at)
    except ValueError as exc: raise FinanceError("Salary payment timestamp must be ISO format.") from exc
    with SessionLocal.begin() as db:
        _check_open_period(db, when.isoformat())
        salary, account = db.get(TeacherSalary, salary_id), db.get(FinancialAccount, account_id)
        if not salary or salary.status != "APPROVED" or not account or not account.is_active:
            raise FinanceError("Approved salary and active payout account are required.")
        paid = db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).where(SalaryPayment.salary_id == salary_id, SalaryPayment.status == "CONFIRMED")) or 0
        if paid + value > salary.net_salary_minor:
            raise FinanceError("Salary payment exceeds the outstanding approved amount.")
        _ensure_funds(db, account, when.isoformat(), value)
        row = SalaryPayment(salary_id=salary_id, account_id=account_id, receipt_no=receipt_no.strip(),
                            amount_minor=value, paid_at=when.isoformat(), payment_method=method, status="CONFIRMED", created_at=_now())
        db.add(row); db.flush()
        _movement(db, account_id, when.isoformat(), "OUT", value, "SALARY_PAYMENT", row.salary_payment_id)
        _audit(db, "PAY_TEACHER_SALARY", "salary_payments", row.salary_payment_id, actor)
        return row.salary_payment_id


def transfer_between_accounts(from_account_id: int, to_account_id: int, amount, occurred_at: str, actor: str | None = None) -> str:
    value = _money(amount)
    if from_account_id == to_account_id: raise FinanceError("Transfer accounts must be different.")
    try: when = datetime.fromisoformat(occurred_at)
    except ValueError as exc: raise FinanceError("Transfer timestamp must be ISO format.") from exc
    group = hashlib.sha256(f"{from_account_id}:{to_account_id}:{when.isoformat()}:{value}:{_now()}".encode()).hexdigest()[:32]
    with SessionLocal.begin() as db:
        _check_open_period(db, when.isoformat())
        src, dst = db.get(FinancialAccount, from_account_id), db.get(FinancialAccount, to_account_id)
        if not src or not dst or not src.is_active or not dst.is_active or src.currency_code != dst.currency_code:
            raise FinanceError("Choose two active accounts with the same currency.")
        _ensure_funds(db, src, when.isoformat(), value)
        _movement(db, src.account_id, when.isoformat(), "OUT", value, "TRANSFER", group, group)
        _movement(db, dst.account_id, when.isoformat(), "IN", value, "TRANSFER", group, group)
        _audit(db, "TRANSFER_ACCOUNTS", "financial_accounts", src.account_id, actor, f"transfer group {group}")
    return group

def request_refund(payment_id: int, amount, reason: str, actor: str | None = None) -> int:
    value = _money(amount)
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("Refund reason is required.")
    with SessionLocal.begin() as db:
        payment = db.get(Payment, payment_id)
        if not payment or payment.is_void:
            raise FinanceError("Refund must reference a confirmed, non-void payment.")
        _check_open_period(db, _now())
        row = Refund(payment_id=payment_id, amount_minor=value, reason=reason, status="PENDING", created_at=_now())
        db.add(row); db.flush(); _audit(db, "REQUEST_REFUND", "fee_refunds", row.refund_id, actor, reason)
        return row.refund_id


def record_other_income(category: str, amount, received_at: str, account_id: int, actor: str | None = None) -> int:
    value = _money(amount)
    try: when = datetime.fromisoformat(received_at)
    except ValueError as exc: raise FinanceError("Income timestamp must be ISO format.") from exc
    category = (category or "").strip()
    if not category: raise FinanceError("Income category is required.")
    with SessionLocal.begin() as db:
        _check_open_period(db, when.isoformat())
        account = db.get(FinancialAccount, account_id)
        if not account or not account.is_active: raise FinanceError("Choose an active account.")
        row = OtherIncome(category=category, amount_minor=value, received_at=when.isoformat(), account_id=account_id,
                          status="CONFIRMED", created_at=_now())
        db.add(row); db.flush()
        _movement(db, account_id, when.isoformat(), "IN", value, "OTHER_INCOME", row.income_id)
        _audit(db, "RECORD_OTHER_INCOME", "other_income", row.income_id, actor)
        return row.income_id


def approve_refund(refund_id: int, account_id: int, admin_id: int, paid_at: str, allocations: list[tuple[int, str]], actor: str | None = None) -> None:
    try: when = datetime.fromisoformat(paid_at)
    except ValueError as exc: raise FinanceError("Refund date must be ISO format.") from exc
    with SessionLocal.begin() as db:
        _check_open_period(db, when.isoformat())
        refund = db.get(Refund, refund_id)
        account = db.get(FinancialAccount, account_id)
        if not refund or refund.status != "PENDING" or not account or not account.is_active or not db.get(Administrator, admin_id):
            raise FinanceError("Pending refund, valid administrator, and active payout account are required.")
        payment = db.get(Payment, refund.payment_id)
        if not payment or payment.is_void:
            raise FinanceError("Refund must reference a valid confirmed payment.")
        already = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == payment.id, Refund.status.in_(("APPROVED", "PAID")))) or 0
        refund_rows = []
        allocation_total = 0
        for allocation_id, amount_value in allocations:
            payment_allocation = db.get(PaymentAllocation, allocation_id)
            if not payment_allocation or payment_allocation.payment_id != payment.id:
                raise FinanceError("Each refund allocation must reference an allocation belonging to this payment.")
            amount_minor = _money(amount_value)
            previous = db.scalar(select(func.coalesce(func.sum(RefundAllocation.amount_minor), 0)).join(Refund, Refund.refund_id == RefundAllocation.refund_id).where(
                RefundAllocation.payment_allocation_id == allocation_id, Refund.status.in_(("APPROVED", "PAID")))) or 0
            if previous + amount_minor > _money(payment_allocation.allocated_amount):
                raise FinanceError("Refund allocation exceeds the refundable allocated balance.")
            allocation_total += amount_minor
            refund_rows.append((allocation_id, amount_minor))
        if allocation_total != refund.amount_minor or already + refund.amount_minor > sum((_money(x.allocated_amount) for x in db.scalars(select(PaymentAllocation).where(PaymentAllocation.payment_id == payment.id))), 0):
            raise FinanceError("Refund allocations must explicitly add up to the approved refund and remain within the payment's allocations.")
        refund.status = "PAID"; refund.approved_by_admin_id = admin_id; refund.approved_at = _now(); refund.paid_at = when.isoformat(); refund.account_id = account_id
        for allocation_id, amount_minor in refund_rows:
            db.add(RefundAllocation(refund_id=refund.refund_id, payment_allocation_id=allocation_id, amount_minor=amount_minor))
        _ensure_funds(db, account, when.isoformat(), refund.amount_minor)
        _movement(db, account_id, when.isoformat(), "OUT", refund.amount_minor, "REFUND", refund.refund_id)
        _audit(db, "APPROVE_AND_PAY_REFUND", "fee_refunds", refund_id, actor, refund.reason)

def calculate_teacher_salary(teacher_id: int, period_id: int, actor: str | None = None) -> int:
    with SessionLocal.begin() as db:
        teacher, period = db.get(Teacher, teacher_id), db.get(FinancialPeriod, period_id)
        if not teacher or not period or period.status == "CLOSED":
            raise FinanceError("Active teacher and open financial period are required.")
        if teacher.status != "Active": raise FinanceError("Teacher is inactive.")
        existing = db.scalar(select(TeacherSalary).where(TeacherSalary.teacher_id == teacher_id, TeacherSalary.period_id == period_id))
        if existing: raise FinanceError("Salary already calculated for this teacher and period.")
        if teacher.commission_basis_points is None:
            raise FinanceError("Set the teacher commission percentage before calculating salary.")
        from app.fee_models import MonthlyFeeCharge, StudentFeeAssignment
        allocations = db.execute(select(PaymentAllocation, Payment).join(Payment, PaymentAllocation.payment_id == Payment.id)
                                  .where(Payment.is_void.is_(False), Payment.paid_at >= period.period_start,
                                         Payment.paid_at < period.period_end + "T23:59:59.999999")).all()
        gross = 0
        for allocation, payment in allocations:
            charge = db.get(MonthlyFeeCharge, allocation.monthly_fee_charge_id)
            fee_assignment = db.get(StudentFeeAssignment, charge.student_fee_assignment_id) if charge else None
            if not fee_assignment:
                continue
            if fee_assignment.enrollment_id is None:
                raise FinanceError("A fee plan is not linked to a specific enrollment; link it explicitly before calculating commission.")
            pay_date = payment.paid_at.date().isoformat()
            assignments = db.scalars(select(TeacherAssignment).where(
                       TeacherAssignment.enrollment_id == fee_assignment.enrollment_id,
                       TeacherAssignment.teacher_id == teacher_id,
                       TeacherAssignment.assigned_from <= pay_date,
                       (TeacherAssignment.assigned_to.is_(None)) | (TeacherAssignment.assigned_to >= pay_date))).all()
            if len(assignments) > 1:
                raise FinanceError("Multiple active enrollment assignments match this student/payment; resolve the fee-to-enrollment mapping explicitly.")
            if not assignments:
                continue
            rate = teacher.commission_basis_points
            gross += (_money(allocation.allocated_amount) * rate + 5000) // 10000
        refund_rows = db.execute(select(RefundAllocation, Refund, PaymentAllocation, Payment)
            .join(Refund, Refund.refund_id == RefundAllocation.refund_id)
            .join(PaymentAllocation, PaymentAllocation.id == RefundAllocation.payment_allocation_id)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(Refund.status == "PAID", Refund.paid_at >= period.period_start,
                   Refund.paid_at < period.period_end + "T23:59:59.999999")).all()
        refunded_commission = 0
        for refund_allocation, _refund, allocation, payment in refund_rows:
            charge = db.get(MonthlyFeeCharge, allocation.monthly_fee_charge_id)
            fee_assignment = db.get(StudentFeeAssignment, charge.student_fee_assignment_id) if charge else None
            if not fee_assignment or fee_assignment.enrollment_id is None:
                raise FinanceError("A refunded payment has no explicit enrollment link; reconcile it before salary calculation.")
            paid_date = payment.paid_at.date().isoformat()
            assignment = db.scalar(select(TeacherAssignment).where(
                TeacherAssignment.enrollment_id == fee_assignment.enrollment_id,
                TeacherAssignment.teacher_id == teacher_id,
                TeacherAssignment.assigned_from <= paid_date,
                (TeacherAssignment.assigned_to.is_(None)) | (TeacherAssignment.assigned_to >= paid_date)))
            if assignment:
                refunded_commission += (refund_allocation.amount_minor * teacher.commission_basis_points + 5000) // 10000
        gross = max(0, gross - refunded_commission)
        attendance = db.scalars(select(TeacherAttendance).where(TeacherAttendance.teacher_id == teacher_id,
            TeacherAttendance.attendance_date >= period.period_start, TeacherAttendance.attendance_date <= period.period_end,
            TeacherAttendance.status == "UNAPPROVED_ABSENCE")).all()
        policy = db.scalar(select(AttendancePolicy).where(AttendancePolicy.effective_from <= period.period_end,
            (AttendancePolicy.effective_to.is_(None)) | (AttendancePolicy.effective_to >= period.period_start)).order_by(AttendancePolicy.effective_from.desc()))
        fine = len(attendance) * (policy.unapproved_absence_fine_minor if policy else 5000)
        net = max(0, gross - fine)
        row = TeacherSalary(teacher_id=teacher_id, period_id=period_id, commission_basis_points=teacher.commission_basis_points,
                            gross_commission_minor=gross, fine_minor=fine, adjustment_minor=0,
                            net_salary_minor=net, status="DRAFT", calculated_at=_now())
        db.add(row); db.flush(); _audit(db, "CALCULATE_TEACHER_SALARY", "teacher_salaries", row.salary_id, actor)
        return row.salary_id

def financial_summary(start_date: str, end_date: str) -> dict[str, int]:
    try:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError as exc:
        raise FinanceError("Report dates must use YYYY-MM-DD.") from exc
    if end < start:
        raise FinanceError("Report end date cannot precede its start date.")
    start_ts, end_ts = start.isoformat(), end.isoformat() + "T23:59:59.999999"
    with SessionLocal() as db:
        payments = db.scalars(select(Payment).where(Payment.is_void.is_(False), Payment.paid_at >= start_ts, Payment.paid_at <= end_ts)).all()
        fee_income = sum((_money(p.amount_received) for p in payments), 0)
        refunds = int(db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.status == "PAID", Refund.paid_at >= start_ts, Refund.paid_at <= end_ts)) or 0)
        other_income = int(db.scalar(select(func.coalesce(func.sum(OtherIncome.amount_minor), 0)).where(OtherIncome.status == "CONFIRMED", OtherIncome.received_at >= start_ts, OtherIncome.received_at <= end_ts)) or 0)
        expenses = int(db.scalar(select(func.coalesce(func.sum(Expense.amount_minor), 0)).where(Expense.status == "APPROVED", Expense.incurred_on >= start.isoformat(), Expense.incurred_on <= end.isoformat())) or 0)
        salaries = int(db.scalar(select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0)).where(TeacherSalary.status == "APPROVED", TeacherSalary.calculated_at >= start_ts, TeacherSalary.calculated_at <= end_ts)) or 0)
        incoming = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(CashMovement.status == "CONFIRMED", CashMovement.direction == "IN", CashMovement.occurred_at <= end_ts)) or 0)
        outgoing = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(CashMovement.status == "CONFIRMED", CashMovement.direction == "OUT", CashMovement.occurred_at <= end_ts)) or 0)
        opening = int(db.scalar(select(func.coalesce(func.sum(FinancialAccount.opening_balance_minor), 0)).where(FinancialAccount.opening_date <= end.isoformat())) or 0)
        return {
            "fee_income_minor": fee_income, "refunds_minor": refunds, "other_income_minor": other_income,
            "expenses_minor": expenses, "salary_recognized_minor": salaries,
            "profit_loss_minor": fee_income + other_income - refunds - expenses - salaries,
            "cash_bank_balance_minor": opening + incoming - outgoing,
        }


def close_financial_period(period_id: int, admin_id: int, actor: str | None = None) -> int:
    with SessionLocal.begin() as db:
        period = db.get(FinancialPeriod, period_id)
        if not period or period.status != "REVIEW" or not db.get(Administrator, admin_id):
            raise FinanceError("Period must be under review and a valid administrator is required.")
        existing = db.scalar(select(FinancialClose).where(FinancialClose.period_id == period_id))
        if existing: raise FinanceError("This period already has a closing snapshot.")
        accounts = db.scalars(select(FinancialAccount)).all()
        cash = bank = 0
        for account in accounts:
            if account.opening_date > period.period_end:
                continue
            incoming = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
                CashMovement.account_id == account.account_id, CashMovement.status == "CONFIRMED",
                CashMovement.direction == "IN", CashMovement.occurred_at <= period.period_end + "T23:59:59.999999")) or 0
            outgoing = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
                CashMovement.account_id == account.account_id, CashMovement.status == "CONFIRMED",
                CashMovement.direction == "OUT", CashMovement.occurred_at <= period.period_end + "T23:59:59.999999")) or 0
            balance = account.opening_balance_minor + int(incoming) - int(outgoing)
            if account.account_type == "CASH": cash += balance
            else: bank += balance
        from app.finance_models import Expense
        expenses = db.scalar(select(func.coalesce(func.sum(Expense.amount_minor), 0)).where(
            Expense.status == "APPROVED", Expense.incurred_on >= period.period_start, Expense.incurred_on <= period.period_end)) or 0
        salary = db.scalar(select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0)).where(
            TeacherSalary.period_id == period_id, TeacherSalary.status == "APPROVED")) or 0
        incomes = db.scalar(select(func.coalesce(func.sum(OtherIncome.amount_minor), 0)).where(
            OtherIncome.status == "CONFIRMED", OtherIncome.received_at >= period.period_start,
            OtherIncome.received_at <= period.period_end + "T23:59:59.999999")) or 0
        # Legacy payment values remain Decimal; convert exactly into pul for this immutable snapshot.
        fee_payments = db.scalars(select(Payment).where(Payment.is_void.is_(False), Payment.paid_at >= period.period_start,
            Payment.paid_at <= period.period_end + "T23:59:59.999999")).all()
        for payment in fee_payments:
            movement = db.scalar(select(CashMovement).where(CashMovement.source_type == "PAYMENT", CashMovement.source_id == str(payment.id)))
            if not movement:
                raise FinanceError(f"Fee receipt {payment.receipt_no} has no explicit cash/bank account movement; reconcile it before closing.")
        fees = sum((_money(payment.amount_received) for payment in fee_payments), 0)
        refunds = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
            Refund.status == "PAID", Refund.paid_at >= period.period_start, Refund.paid_at <= period.period_end + "T23:59:59.999999")) or 0
        from app.fee_models import FeeAdjustment, MonthlyFeeCharge
        receivable = 0
        charges = db.scalars(select(MonthlyFeeCharge).where(MonthlyFeeCharge.due_date <= period.period_end)).all()
        for charge in charges:
            discounts = db.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount), 0)).where(
                FeeAdjustment.monthly_fee_charge_id == charge.id, FeeAdjustment.created_at <= period.period_end + "T23:59:59")) or 0
            paid_allocations = db.scalars(select(PaymentAllocation).join(Payment, Payment.id == PaymentAllocation.payment_id).where(
                PaymentAllocation.monthly_fee_charge_id == charge.id, Payment.is_void.is_(False),
                Payment.paid_at <= period.period_end + "T23:59:59.999999")).all()
            amount_paid = sum((_money(item.allocated_amount) for item in paid_allocations), 0)
            due_minor = _money(charge.amount_due, allow_zero=True)
            discount_minor = _money(discounts, allow_zero=True)
            receivable += max(0, due_minor - discount_minor - amount_paid)
        unpaid_expenses = 0
        approved_expenses = db.scalars(select(Expense).where(Expense.status == "APPROVED", Expense.incurred_on <= period.period_end)).all()
        for expense in approved_expenses:
            paid_amount = db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
                CashMovement.source_type == "EXPENSE", CashMovement.source_id == str(expense.expense_id),
                CashMovement.status == "CONFIRMED", CashMovement.direction == "OUT",
                CashMovement.occurred_at <= period.period_end + "T23:59:59.999999")) or 0
            unpaid_expenses += max(0, expense.amount_minor - int(paid_amount))
        unpaid_salaries = db.scalar(select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0)).where(
            TeacherSalary.period_id == period_id, TeacherSalary.status == "APPROVED")) or 0
        paid_salaries = db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).join(TeacherSalary).where(
            TeacherSalary.period_id == period_id, SalaryPayment.status == "CONFIRMED",
            SalaryPayment.paid_at <= period.period_end + "T23:59:59.999999")) or 0
        payable = unpaid_expenses + max(0, int(unpaid_salaries) - int(paid_salaries))
        pl = fees + int(incomes) - int(refunds) - int(expenses) - int(salary)
        values = [fees, int(refunds), int(incomes), int(expenses), int(salary), receivable, payable, cash, bank, pl]
        digest = hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()
        close = FinancialClose(period_id=period_id, admin_id=admin_id, closed_at=_now(),
            fee_income_minor=fees, refunds_minor=int(refunds), other_income_minor=int(incomes),
            expenses_minor=int(expenses), salary_minor=int(salary), receivable_minor=receivable, payable_minor=payable,
            cash_minor=cash, bank_minor=bank, profit_loss_minor=pl, source_hash=digest)
        db.add(close); db.flush(); period.status = "CLOSED"
        _audit(db, "CLOSE_FINANCIAL_PERIOD", "financial_periods", period_id, actor, f"snapshot hash {digest}")
        return close.close_id
