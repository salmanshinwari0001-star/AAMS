# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Transactional financial operations layered on existing fee records.

Legacy fee amounts use Decimal(12,2); new ledger values use integer AFN pul
(1 AFN = 100 pul). Conversions are exact and reject sub-pul precision.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import Administrator, Course
from app.administrator_service import (
    authenticate_administrator,
    require_authenticated_session,
    verify_legacy_admin_call,
)
from app.database import SessionLocal
from app.fee_models import Payment, PaymentAllocation
from app.finance_models import (
    CashMovement,
    Expense,
    ExpenseCategory,
    FinancialAccount,
    FinancialClose,
    FinancialCloseSnapshot,
    FinancialCorrection,
    FinancialPeriod,
    FinancialPeriodReopen,
    OtherIncome,
    Refund,
    RefundAllocation,
    SalaryPayment,
    TeacherSalary,
)
from app.models import AuditLog, Student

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

def _signed_money(value) -> int:
    """Convert a signed AFN decimal amount to integer pul (non-zero, max 2 decimals)."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise FinanceError("Amount must be a valid decimal AFN amount.") from exc
    if not amount.is_finite() or amount == 0:
        raise FinanceError("Amount must be a non-zero decimal AFN amount.")
    scaled = amount * PULS_PER_AFN
    integral = scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    if scaled != integral:
        raise FinanceError("Amount may have at most two decimal places.")
    return int(integral)

def _audit(db, action: str, entity: str, record_id: int | None, actor: str | None, reason: str | None = None, *, result: str = "SUCCESS"):
    from app.administrator_service import current_session

    sess = current_session()
    resolved_actor = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    db.add(AuditLog(
        student_id=None,
        action=action,
        changed_fields=json.dumps({"entity": entity, "id": record_id, "reason": reason}, ensure_ascii=False),
        action_date=_now(),
        actor=resolved_actor,
        administrator_id=sess.admin_id if sess else None,
        action_type=action,
        entity_type=entity,
        entity_id=record_id,
        description=reason or action,
        reason=(reason or "").strip() or None,
        result=result,
        source_module="finance_service",
    ))


def _guard_session(action: str, actor: str | None = None) -> str | None:
    from app.administrator_service import is_session_enforcement_enabled

    if is_session_enforcement_enabled():
        admin = require_authenticated_session(action=action)
        return admin.username
    return actor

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
        _audit(db, "CREATE_FINANCIAL_PERIOD", "financial_periods", row.period_id, "SYSTEM", f"{period_start}..{period_end}")
        return row.period_id


def submit_period_for_review(period_id: int, actor: str | None = None) -> None:
    actor = _guard_session("SUBMIT_PERIOD_REVIEW_DENIED", actor)
    with SessionLocal.begin() as db:
        period = db.get(FinancialPeriod, period_id)
        if not period or period.status != "OPEN":
            raise FinanceError("Only an open financial period can be submitted for review.")
        period.status = "REVIEW"
        _audit(db, "SUBMIT_FINANCIAL_PERIOD_REVIEW", "financial_periods", period_id, actor)


def approve_financial_period(period_id: int, admin_id: int, actor: str | None = None) -> None:
    """Advance a financial period from REVIEW to APPROVED (freezes ordinary edits)."""
    verify_legacy_admin_call(admin_id, action="APPROVE_FINANCIAL_PERIOD_DENIED")
    with SessionLocal.begin() as db:
        period = _current_period(db, period_id)
        if period.status != "REVIEW":
            raise FinanceError("Only a financial period under REVIEW can be approved.")
        _require_administrator(db, admin_id)
        period.status = "APPROVED"
        period.approved_by_admin_id = admin_id
        period.approved_at = _now()
        _audit(db, "APPROVE_FINANCIAL_PERIOD", "financial_periods", period_id, actor)


def approve_financial_period_authorized(
    period_id: int,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then approve a period under REVIEW."""
    admin = require_authenticated_session(
        action="APPROVE_FINANCIAL_PERIOD_FAILED", username=username, password=password
    )
    approve_financial_period(period_id, admin.admin_id, actor=admin.username)


def return_period_to_open(
    period_id: int,
    reason: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Return a REVIEW or APPROVED (not yet CLOSED) period back to OPEN with a documented reason."""
    cleaned = (reason or "").strip()
    if not cleaned:
        raise FinanceError("A documented reason is required to return a period to OPEN.")
    admin = require_authenticated_session(
        action="RETURN_PERIOD_OPEN_DENIED", username=username, password=password
    )
    with SessionLocal.begin() as db:
        period = _current_period(db, period_id)
        if period.status not in {"REVIEW", "APPROVED"}:
            raise FinanceError("Only a REVIEW or APPROVED period can be returned to OPEN.")
        prev = period.status
        period.status = "OPEN"
        period.approved_by_admin_id = None
        period.approved_at = None
        _audit(db, "RETURN_FINANCIAL_PERIOD_OPEN", "financial_periods", period_id, admin.username,
               f"{prev} -> OPEN: {cleaned}")


def create_expense_category(code: str, name: str) -> int:
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise FinanceError("Expense category code and name are required.")
    try:
        with SessionLocal.begin() as db:
            row = ExpenseCategory(code=code, name=name, is_active=1)
            db.add(row); db.flush()
            _audit(db, "CREATE_EXPENSE_CATEGORY", "expense_categories", row.category_id, "SYSTEM", f"{code}: {name}")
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

def _check_open_period(db, when) -> None:
    """Block ordinary financial writes when a date falls in a REVIEW, APPROVED, or CLOSED period."""
    day = when.isoformat()[:10] if hasattr(when, "isoformat") else str(when)[:10]
    period = db.scalar(select(FinancialPeriod).where(FinancialPeriod.period_start <= day, FinancialPeriod.period_end >= day))
    if period and period.status in {"REVIEW", "APPROVED", "CLOSED"}:
        if period.status == "CLOSED":
            raise FinanceError("This date is in a closed financial period; post a documented correction in an open period.")
        raise FinanceError(f"This date is in a financial period currently in {period.status}; ordinary changes are frozen.")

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

def _expense_source_filter(expense_id: int):
    key = str(expense_id)
    return or_(CashMovement.source_id == key, CashMovement.source_id.like(f"{key}:%"))


def _expense_paid_total(db, expense_id: int, up_to: str | None = None) -> int:
    stmt = select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
        CashMovement.source_type == "EXPENSE",
        _expense_source_filter(expense_id),
        CashMovement.direction == "OUT",
        CashMovement.status == "CONFIRMED",
    )
    if up_to is not None:
        stmt = stmt.where(CashMovement.occurred_at <= up_to)
    return int(db.scalar(stmt) or 0)


def _next_expense_movement_source_id(db, expense_id: int, account_id: int) -> str:
    """Use `expense_id` for the first leg on an account, then `expense_id:N` for partials."""
    base = str(expense_id)
    exists = db.scalar(select(CashMovement.movement_id).where(
        CashMovement.source_type == "EXPENSE",
        CashMovement.source_id == base,
        CashMovement.account_id == account_id,
    ))
    if not exists:
        return base
    seq = 2
    while db.scalar(select(CashMovement.movement_id).where(
        CashMovement.source_type == "EXPENSE",
        CashMovement.source_id == f"{base}:{seq}",
        CashMovement.account_id == account_id,
    )):
        seq += 1
    return f"{base}:{seq}"


def create_expense(category_id: int, amount, incurred_on: str, description: str, recipient_name: str | None = None, course_id: int | None = None, actor: str | None = None, status: str = "APPROVED") -> int:
    actor = _guard_session("CREATE_EXPENSE_DENIED", actor)
    value = _money(amount)
    status_code = (status or "APPROVED").upper()
    if status_code not in {"DRAFT", "APPROVED"}:
        raise FinanceError("Expense status must be DRAFT or APPROVED.")
    try:
        date.fromisoformat(incurred_on)
        if not (description or "").strip(): raise FinanceError("Expense description is required.")
        with SessionLocal.begin() as db:
            _check_open_period(db, incurred_on)
            category = db.get(ExpenseCategory, category_id)
            if not category or not category.is_active:
                raise FinanceError("Active expense category not found.")
            if course_id is not None and not db.get(Course, course_id):
                raise FinanceError("Course not found.")
            row = Expense(category_id=category_id, incurred_on=incurred_on, description=description.strip(),
                          recipient_name=(recipient_name or "").strip() or None, amount_minor=value,
                          course_id=course_id, status=status_code, created_at=_now())
            db.add(row); db.flush(); _audit(db, "CREATE_EXPENSE", "expenses", row.expense_id, actor, status_code)
            return row.expense_id
    except ValueError as exc:
        if isinstance(exc, FinanceError): raise
        raise FinanceError("Expense date must be YYYY-MM-DD.") from exc

def record_expense_payment(expense_id: int, account_id: int, amount, paid_at: str, method: str, actor: str | None = None) -> int:
    actor = _guard_session("PAY_EXPENSE_DENIED", actor)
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
        settled = _expense_paid_total(db, expense_id)
        if settled + value > expense.amount_minor:
            raise FinanceError("Payment exceeds the outstanding approved expense balance.")
        _ensure_funds(db, account, when.isoformat(), value)
        source_id = _next_expense_movement_source_id(db, expense_id, account_id)
        movement = CashMovement(account_id=account_id, occurred_at=when.isoformat(), direction="OUT", amount_minor=value,
                                source_type="EXPENSE", source_id=source_id, status="CONFIRMED", reason=(method or "").strip() or None)
        db.add(movement); db.flush(); _audit(db, "PAY_EXPENSE", "expenses", expense_id, actor, method)
        return movement.movement_id

def record_fee_payment_movement(payment_id: int, account_id: int, actor: str | None = None) -> int:
    """Explicitly bind a confirmed legacy fee receipt to its real cash/bank account."""
    actor = _guard_session("RECONCILE_FEE_RECEIPT_DENIED", actor)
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
        payment.account_id = account_id
        movement = CashMovement(account_id=account_id, occurred_at=when, direction="IN", amount_minor=amount,
                                source_type="PAYMENT", source_id=str(payment_id), status="CONFIRMED")
        db.add(movement); db.flush(); _audit(db, "RECONCILE_FEE_RECEIPT", "payments", payment_id, actor)
        return movement.movement_id


def approve_teacher_salary(salary_id: int, admin_id: int, actor: str | None = None) -> None:
    """Approve a draft salary (delegates to the teacher payroll service)."""
    from app import payroll_service
    payroll_service.approve_salary(salary_id, admin_id, actor)


def pay_teacher_salary(salary_id: int, account_id: int, amount, paid_at: str, method: str, receipt_no: str, actor: str | None = None) -> int:
    """Pay part or all of an approved salary from a cash/bank account."""
    from app import payroll_service
    return payroll_service.record_salary_payment(salary_id, account_id, amount, paid_at, method, receipt_no, actor)


def transfer_between_accounts(from_account_id: int, to_account_id: int, amount, occurred_at: str, actor: str | None = None) -> str:
    actor = _guard_session("TRANSFER_ACCOUNTS_DENIED", actor)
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
    actor = _guard_session("REQUEST_REFUND_DENIED", actor)
    value = _money(amount)
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("Refund reason is required.")
    with SessionLocal.begin() as db:
        payment = db.get(Payment, payment_id)
        if not payment or payment.is_void:
            raise FinanceError("Refund must reference a confirmed, non-void payment.")
        _check_open_period(db, _now())
        _check_open_period(db, payment.paid_at)
        row = Refund(payment_id=payment_id, amount_minor=value, reason=reason, status="PENDING", created_at=_now())
        db.add(row); db.flush(); _audit(db, "REQUEST_REFUND", "fee_refunds", row.refund_id, actor, reason)
        return row.refund_id


def record_other_income(category: str, amount, received_at: str, account_id: int, actor: str | None = None, description: str | None = None) -> int:
    actor = _guard_session("RECORD_OTHER_INCOME_DENIED", actor)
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
                          description=(description or "").strip() or None, status="CONFIRMED", created_at=_now())
        db.add(row); db.flush()
        _movement(db, account_id, when.isoformat(), "IN", value, "OTHER_INCOME", row.income_id)
        _audit(db, "RECORD_OTHER_INCOME", "other_income", row.income_id, actor)
        return row.income_id


def approve_refund(refund_id: int, account_id: int, admin_id: int, paid_at: str, allocations: list[tuple[int, str]], actor: str | None = None) -> None:
    verify_legacy_admin_call(admin_id, action="APPROVE_REFUND_DENIED")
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

def approve_refund_authorized(
    refund_id: int,
    account_id: int,
    paid_at: str,
    allocations: list[tuple[int, str]],
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then approve and pay a refund."""
    admin = require_authenticated_session(
        action="APPROVE_REFUND_DENIED", username=username, password=password
    )
    approve_refund(refund_id, account_id, admin.admin_id, paid_at, allocations, actor=admin.username)


def calculate_teacher_salary(teacher_id: int, period_id: int, actor: str | None = None) -> int:
    """Calculate (or recalculate a draft) monthly teacher commission salary.

    Commission is derived only from amounts actually received in the period
    (non-void payment allocations, net of paid refunds) using each teacher's
    individual rate; attendance never reduces commission automatically.
    Delegates to app.payroll_service for line-level traceability.
    """
    from app import payroll_service
    return payroll_service.calculate_salary(teacher_id, period_id, actor)


def _correction_totals(db, start_date: str, end_date: str) -> dict[str, int]:
    """Sum posted corrections whose posting date is inside the given date range."""
    rows = db.execute(
        select(FinancialCorrection.ledger, func.coalesce(func.sum(FinancialCorrection.amount_minor), 0))
        .where(FinancialCorrection.posted_on >= start_date, FinancialCorrection.posted_on <= end_date)
        .group_by(FinancialCorrection.ledger)
    ).all()
    totals = {ledger: 0 for ledger in ("FEE_INCOME", "REFUNDS", "OTHER_INCOME", "EXPENSES", "SALARY", "RECEIVABLE")}
    for ledger, amount in rows:
        totals[ledger] = int(amount or 0)
    return totals


def _correction_cash_effect(totals: dict[str, int]) -> int:
    """Cash effect implied by posted corrections.

    Income receipts and paid refunds have actual cash movements, so reversing or
    adjusting them moves cash. Accrual expenses and salaries are recognised when
    approved; they only touch cash when their separate payment movement exists.
    Fee-charge/receivable corrections do not change cash.
    """
    return (totals.get("FEE_INCOME", 0) + totals.get("OTHER_INCOME", 0)
            - totals.get("REFUNDS", 0))


def financial_summary(start_date: str, end_date: str) -> dict[str, int]:
    """Calculate the documented 11-point financial summary in integer AFN pul.

    Accounting policy (documented hybrid cash/accrual — never treats cash balance as profit):
    - Fee income (fee_income_minor) = confirmed non-void Payment.amount_received in [start, end]
      (broken out by cash / bank / other methods; unallocated_credit_minor tracks the unapplied slice).
    - Billed charges (total_charges_minor) & discounts (total_discounts_minor) are accrual memo lines
      keyed by MonthlyFeeCharge.due_date in [start, end] — NOT added to income (prevents double counting).
    - Expenses & teacher salaries are recognized on accrual basis when APPROVED
      (expenses by incurred_on; salaries by overlapping FinancialPeriod dates).
    - salary_paid_minor tracks actual CONFIRMED SalaryPayment outflows dated in [start, end].
    - net_cash_movement_minor = confirmed IN - OUT cash movements in [start, end] excluding
      internal TRANSFER pairs; cash_bank_balance_minor = cumulative opening + IN - OUT through end.
    - profit_loss_minor = fee_income + other_income - refunds - expenses - salary_recognized.
    """
    try:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError as exc:
        raise FinanceError("Report dates must use YYYY-MM-DD.") from exc
    if end < start:
        raise FinanceError("Report end date cannot precede its start date.")
    start_iso, end_iso = start.isoformat(), end.isoformat()
    start_ts, end_ts = start_iso, end_iso + "T23:59:59.999999"
    from app.fee_models import FeeAdjustment, MonthlyFeeCharge

    with SessionLocal() as db:
        payments = db.scalars(select(Payment).where(Payment.is_void.is_(False), Payment.paid_at >= start_ts, Payment.paid_at <= end_ts)).all()
        fee_income = 0
        cash_collected = 0
        bank_collected = 0
        other_method_collected = 0
        payment_ids = []
        for p in payments:
            amt = _money(p.amount_received)
            fee_income += amt
            payment_ids.append(p.id)
            if p.payment_method == "CASH":
                cash_collected += amt
            elif p.payment_method == "BANK":
                bank_collected += amt
            else:
                other_method_collected += amt
        allocated_minor = 0
        if payment_ids:
            alloc_rows = db.scalars(
                select(PaymentAllocation.allocated_amount).where(PaymentAllocation.payment_id.in_(payment_ids))
            ).all()
            allocated_minor = sum((_money(a) for a in alloc_rows), 0)
        unallocated_credit = max(0, fee_income - allocated_minor)

        charges = db.scalars(
            select(MonthlyFeeCharge).where(
                MonthlyFeeCharge.due_date >= start, MonthlyFeeCharge.due_date <= end
            )
        ).all()
        total_charges = sum((_money(c.amount_due, allow_zero=True) for c in charges), 0)
        charge_ids = [c.id for c in charges]
        total_discounts = 0
        if charge_ids:
            adj_rows = db.scalars(
                select(FeeAdjustment.amount).where(FeeAdjustment.monthly_fee_charge_id.in_(charge_ids))
            ).all()
            total_discounts = sum((_money(a, allow_zero=True) for a in adj_rows), 0)

        refunds = int(db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.status == "PAID", Refund.paid_at >= start_ts, Refund.paid_at <= end_ts)) or 0)
        other_income = int(db.scalar(select(func.coalesce(func.sum(OtherIncome.amount_minor), 0)).where(OtherIncome.status == "CONFIRMED", OtherIncome.received_at >= start_ts, OtherIncome.received_at <= end_ts)) or 0)
        expenses = int(db.scalar(select(func.coalesce(func.sum(Expense.amount_minor), 0)).where(Expense.status == "APPROVED", Expense.incurred_on >= start_iso, Expense.incurred_on <= end_iso)) or 0)
        # Recognize salaries by their FinancialPeriod dates (matching _period_totals),
        # so a salary calculated on Feb 2 for January stays in January's P&L.
        salaries = int(db.scalar(
            select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0))
            .join(FinancialPeriod, FinancialPeriod.period_id == TeacherSalary.period_id)
            .where(
                TeacherSalary.status.in_(("APPROVED", "PARTIALLY_PAID", "PAID")),
                FinancialPeriod.period_end >= start_iso,
                FinancialPeriod.period_start <= end_iso,
            )
        ) or 0)
        salary_paid = int(db.scalar(
            select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).where(
                SalaryPayment.status == "CONFIRMED",
                SalaryPayment.paid_at >= start_ts,
                SalaryPayment.paid_at <= end_ts,
            )
        ) or 0)
        period_in = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
            CashMovement.status == "CONFIRMED",
            CashMovement.direction == "IN",
            CashMovement.source_type != "TRANSFER",
            CashMovement.occurred_at >= start_ts,
            CashMovement.occurred_at <= end_ts,
        )) or 0)
        period_out = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(
            CashMovement.status == "CONFIRMED",
            CashMovement.direction == "OUT",
            CashMovement.source_type != "TRANSFER",
            CashMovement.occurred_at >= start_ts,
            CashMovement.occurred_at <= end_ts,
        )) or 0)
        incoming = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(CashMovement.status == "CONFIRMED", CashMovement.direction == "IN", CashMovement.occurred_at <= end_ts)) or 0)
        outgoing = int(db.scalar(select(func.coalesce(func.sum(CashMovement.amount_minor), 0)).where(CashMovement.status == "CONFIRMED", CashMovement.direction == "OUT", CashMovement.occurred_at <= end_ts)) or 0)
        opening = int(db.scalar(select(func.coalesce(func.sum(FinancialAccount.opening_balance_minor), 0)).where(FinancialAccount.opening_date <= end_iso)) or 0)
        corrections = _correction_totals(db, start_iso, end_iso)
        fee_income += corrections["FEE_INCOME"]
        refunds += corrections["REFUNDS"]
        other_income += corrections["OTHER_INCOME"]
        expenses += corrections["EXPENSES"]
        salaries += corrections["SALARY"]
        corr_cash = _correction_cash_effect(corrections)
        return {
            "total_charges_minor": total_charges,
            "total_discounts_minor": total_discounts,
            "cash_collected_minor": cash_collected,
            "bank_collected_minor": bank_collected,
            "other_method_collected_minor": other_method_collected,
            "unallocated_credit_minor": unallocated_credit,
            "fee_income_minor": fee_income,
            "refunds_minor": refunds,
            "other_income_minor": other_income,
            "expenses_minor": expenses,
            "salary_recognized_minor": salaries,
            "salary_paid_minor": salary_paid,
            "net_cash_movement_minor": period_in - period_out + corr_cash,
            "profit_loss_minor": fee_income + other_income - refunds - expenses - salaries,
            "cash_bank_balance_minor": opening + incoming - outgoing + corr_cash,
            "corrections_minor": sum(corrections.values()),
        }


def _current_period(db, period_id: int) -> FinancialPeriod:
    period = db.get(FinancialPeriod, period_id)
    if not period:
        raise FinanceError("Financial period not found.")
    return period


def _require_administrator(db, admin_id: int):
    admin = db.get(Administrator, admin_id)
    if not admin:
        raise FinanceError("A valid administrator is required.")
    return admin


def _compute_close_values(db, period: FinancialPeriod) -> dict[str, int]:
    """Calculate the immutable close values for a period from posted records."""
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
        if account.account_type == "CASH":
            cash += balance
        else:
            bank += balance
    expenses = db.scalar(select(func.coalesce(func.sum(Expense.amount_minor), 0)).where(
        Expense.status == "APPROVED", Expense.incurred_on >= period.period_start, Expense.incurred_on <= period.period_end)) or 0
    salary = db.scalar(select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0)).where(
        TeacherSalary.period_id == period.period_id, TeacherSalary.status.in_(("APPROVED", "PARTIALLY_PAID", "PAID")))) or 0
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
        paid_amount = _expense_paid_total(db, expense.expense_id, up_to=period.period_end + "T23:59:59.999999")
        unpaid_expenses += max(0, expense.amount_minor - paid_amount)
    unpaid_salaries = db.scalar(select(func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0)).where(
        TeacherSalary.period_id == period.period_id, TeacherSalary.status.in_(("APPROVED", "PARTIALLY_PAID", "PAID")))) or 0
    paid_salaries = db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).join(TeacherSalary).where(
        TeacherSalary.period_id == period.period_id, SalaryPayment.status == "CONFIRMED",
        SalaryPayment.paid_at <= period.period_end + "T23:59:59.999999")) or 0
    payable = unpaid_expenses + max(0, int(unpaid_salaries) - int(paid_salaries))
    corrections = _correction_totals(db, period.period_start, period.period_end)
    fees += corrections["FEE_INCOME"]
    refunds = int(refunds) + corrections["REFUNDS"]
    incomes = int(incomes) + corrections["OTHER_INCOME"]
    expenses = int(expenses) + corrections["EXPENSES"]
    salary = int(salary) + corrections["SALARY"]
    # Attribute correction cash effects to the real account type (CASH vs BANK) when linked.
    corr_rows = db.scalars(select(FinancialCorrection).where(
        FinancialCorrection.posted_on >= period.period_start,
        FinancialCorrection.posted_on <= period.period_end,
        FinancialCorrection.ledger.in_(("FEE_INCOME", "OTHER_INCOME", "REFUNDS")),
    )).all()
    for corr in corr_rows:
        signed = -corr.amount_minor if corr.ledger == "REFUNDS" else corr.amount_minor
        src_type = "PAYMENT" if corr.target_type == "PAYMENT" else corr.target_type
        acct_type = db.scalar(
            select(FinancialAccount.account_type)
            .join(CashMovement, CashMovement.account_id == FinancialAccount.account_id)
            .where(CashMovement.source_type == src_type, CashMovement.source_id == str(corr.target_id))
            .limit(1)
        )
        if acct_type == "BANK":
            bank += signed
        else:
            cash += signed
    receivable += corrections["RECEIVABLE"]
    pl = int(fees) + int(incomes) - int(refunds) - int(expenses) - int(salary)
    values = [int(fees), int(refunds), int(incomes), int(expenses), int(salary), receivable, payable, cash, bank, pl]
    digest = hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()
    return {
        "fee_income_minor": int(fees), "refunds_minor": int(refunds), "other_income_minor": int(incomes),
        "expenses_minor": int(expenses), "salary_minor": int(salary), "receivable_minor": receivable,
        "payable_minor": payable, "cash_minor": cash, "bank_minor": bank, "profit_loss_minor": pl,
        "source_hash": digest,
    }


def close_financial_period(period_id: int, admin_id: int, actor: str | None = None) -> int:
    """Close a period under review and store an immutable, hashed snapshot.

    The first close of a period also writes the legacy `financial_closes` row.
    A period reopened with administrator authorization gets a new generation
    snapshot (1, 2, ...) without altering earlier snapshots.
    """
    verify_legacy_admin_call(admin_id, action="CLOSE_FINANCIAL_PERIOD_DENIED")
    with SessionLocal.begin() as db:
        period = _current_period(db, period_id)
        if period.status not in {"REVIEW", "APPROVED"}:
            raise FinanceError("Period must be under review or approved before closing.")
        _require_administrator(db, admin_id)
        generation = int(period.reopen_count or 0) + 1
        existing = db.scalar(select(FinancialCloseSnapshot).where(
            FinancialCloseSnapshot.period_id == period_id, FinancialCloseSnapshot.generation == generation))
        if existing:
            raise FinanceError("This period already has a closing snapshot for its current generation.")
        values = _compute_close_values(db, period)
        closed_at = _now()
        snapshot = FinancialCloseSnapshot(
            period_id=period_id, generation=generation, admin_id=admin_id, closed_at=closed_at,
            fee_income_minor=values["fee_income_minor"], refunds_minor=values["refunds_minor"],
            other_income_minor=values["other_income_minor"], expenses_minor=values["expenses_minor"],
            salary_minor=values["salary_minor"], receivable_minor=values["receivable_minor"],
            payable_minor=values["payable_minor"], cash_minor=values["cash_minor"], bank_minor=values["bank_minor"],
            profit_loss_minor=values["profit_loss_minor"], source_hash=values["source_hash"],
        )
        db.add(snapshot); db.flush()
        legacy = db.scalar(select(FinancialClose).where(FinancialClose.period_id == period_id))
        if legacy is None:
            db.add(FinancialClose(
                period_id=period_id, admin_id=admin_id, closed_at=closed_at,
                fee_income_minor=values["fee_income_minor"], refunds_minor=values["refunds_minor"],
                other_income_minor=values["other_income_minor"], expenses_minor=values["expenses_minor"],
                salary_minor=values["salary_minor"], receivable_minor=values["receivable_minor"],
                payable_minor=values["payable_minor"], cash_minor=values["cash_minor"], bank_minor=values["bank_minor"],
                profit_loss_minor=values["profit_loss_minor"], source_hash=values["source_hash"],
            ))
        period.status = "CLOSED"
        period.closed_at = closed_at
        _audit(db, "CLOSE_FINANCIAL_PERIOD", "financial_periods", period_id, actor,
               f"generation {generation} snapshot hash {values['source_hash']}")
        return snapshot.snapshot_id


def close_financial_period_authorized(
    period_id: int,
    username: str | None = None,
    password: str | None = None,
) -> int:
    """Authenticate administrator session/credentials, then close the period under review/approved."""
    admin = require_authenticated_session(
        action="CLOSE_FINANCIAL_PERIOD_FAILED", username=username, password=password
    )
    return close_financial_period(period_id, admin.admin_id, actor=admin.username)


def reopen_financial_period(period_id: int, username: str, password: str, reason: str) -> int:
    """Reopen a closed period for an authorized administrator and return the new generation.

    Reopen history is append-only and audited with the administrator's username,
    UTC timestamp and documented reason. The previously closed snapshot and all
    rows from that period remain intact; reopening restores write access so
    corrections can be posted and the period closed again.
    """
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("A documented reason is required to reopen a closed financial period.")
    admin = authenticate_administrator(username, password, action="REOPEN_FINANCIAL_PERIOD_FAILED")
    with SessionLocal.begin() as db:
        period = _current_period(db, period_id)
        if period.status != "CLOSED":
            raise FinanceError("Only a closed financial period can be reopened.")
        generation = int(period.reopen_count or 0) + 1
        reopened_at = _now()
        db.add(FinancialPeriodReopen(
            period_id=period_id, admin_id=admin.admin_id, generation=generation,
            reason=reason, reopened_at=reopened_at,
        ))
        db.flush()
        period.status = "OPEN"
        period.reopen_count = generation
        period.reopened_at = reopened_at
        _audit(db, "REOPEN_FINANCIAL_PERIOD", "financial_periods", period_id, admin.username,
               f"generation {generation}: {reason}")
        return generation


def _target_original_amount(db, target_type: str, target_id: int, ledger: str) -> tuple[int, str, int]:
    """Return (signed_pul_amount, source_date, original_closed_period_id) for a target record."""
    if target_type == "PAYMENT":
        payment = db.get(Payment, target_id)
        if not payment or payment.is_void:
            raise FinanceError("A confirmed, non-void payment is required for a financial correction.")
        when = payment.paid_at.isoformat()
        amount = _money(payment.amount_received)
        if ledger != "FEE_INCOME":
            raise FinanceError("Payment corrections belong to the FEE_INCOME ledger.")
    elif target_type == "REFUND":
        refund = db.get(Refund, target_id)
        if not refund or refund.status != "PAID":
            raise FinanceError("A paid refund is required for a financial correction.")
        when = (refund.paid_at or refund.created_at)
        amount = int(refund.amount_minor)
        if ledger != "REFUNDS":
            raise FinanceError("Refund corrections belong to the REFUNDS ledger.")
    elif target_type == "OTHER_INCOME":
        income = db.get(OtherIncome, target_id)
        if not income or income.status != "CONFIRMED":
            raise FinanceError("A confirmed other-income record is required for a financial correction.")
        when = income.received_at
        amount = int(income.amount_minor)
        if ledger != "OTHER_INCOME":
            raise FinanceError("Other-income corrections belong to the OTHER_INCOME ledger.")
    elif target_type == "EXPENSE":
        expense = db.get(Expense, target_id)
        if not expense or expense.status != "APPROVED":
            raise FinanceError("An approved expense is required for a financial correction.")
        when = expense.incurred_on
        amount = int(expense.amount_minor)
        if ledger != "EXPENSES":
            raise FinanceError("Expense corrections belong to the EXPENSES ledger.")
    elif target_type == "TEACHER_SALARY":
        salary = db.get(TeacherSalary, target_id)
        if not salary or salary.status != "APPROVED":
            raise FinanceError("An approved teacher salary is required for a financial correction.")
        when = salary.approved_at or salary.calculated_at
        amount = int(salary.net_salary_minor)
        if ledger != "SALARY":
            raise FinanceError("Salary corrections belong to the SALARY ledger.")
    elif target_type in {"MONTHLY_FEE_CHARGE", "FEE_ADJUSTMENT"}:
        from app.fee_models import FeeAdjustment, MonthlyFeeCharge
        if target_type == "MONTHLY_FEE_CHARGE":
            charge = db.get(MonthlyFeeCharge, target_id)
            if not charge:
                raise FinanceError("Fee charge not found.")
            when = charge.created_at.isoformat()
            amount = _money(charge.amount_due, allow_zero=True)
        else:
            adjustment = db.get(FeeAdjustment, target_id)
            if not adjustment:
                raise FinanceError("Fee adjustment not found.")
            when = adjustment.created_at.isoformat()
            # Adjustments reduce receivable, so their signed effect is negative.
            amount = -_money(adjustment.amount, allow_zero=True)
        if ledger != "RECEIVABLE":
            raise FinanceError("Charge/adjustment corrections belong to the RECEIVABLE ledger.")
    else:
        raise FinanceError("Unsupported financial correction target type.")
    period = db.scalar(select(FinancialPeriod).where(
        FinancialPeriod.period_start <= when[:10], FinancialPeriod.period_end >= when[:10]))
    if not period or period.status != "CLOSED":
        raise FinanceError("Corrections must reference a record from a closed financial period.")
    return amount, when[:10], period.period_id


def _open_posting_period(db, posted_on: str) -> FinancialPeriod:
    try:
        date.fromisoformat(posted_on)
    except ValueError as exc:
        raise FinanceError("Posting date must use YYYY-MM-DD.") from exc
    period = db.scalar(select(FinancialPeriod).where(
        FinancialPeriod.period_start <= posted_on, FinancialPeriod.period_end >= posted_on))
    if not period or period.status != "OPEN":
        raise FinanceError("Corrections must be posted on a date inside an open financial period.")
    return period


def post_financial_correction(target_type: str, target_id: int, ledger: str, amount, *,
                              correction_type: str = "ADJUSTMENT", reason: str, approved_by: str,
                              posted_on: str | None = None, notes: str | None = None,
                              username: str | None = None, password: str | None = None) -> int:
    """Post an adjustment or reversal in an open period against a closed-period record.

    `amount` is signed AFN: positive increases the ledger value, negative decreases it.
    A REVERSAL must exactly cancel the original closed-period record's amount (and at
    most one full reversal per original record is accepted). Every entry stores the
    approving username/name and date and writes an AuditLog row in the same transaction.
    """
    kind = (correction_type or "").upper()
    if kind not in {"ADJUSTMENT", "REVERSAL"}:
        raise FinanceError("Correction type must be ADJUSTMENT or REVERSAL.")
    ledger = (ledger or "").upper()
    reason = (reason or "").strip()
    approver = (approved_by or "").strip()
    if not reason:
        raise FinanceError("A documented reason is required for a financial correction.")
    if not approver:
        raise FinanceError("The approving person's name is required for a financial correction.")
    signed = _signed_money(amount)
    posted_on = posted_on or date.today().isoformat()
    admin_id = None
    actor = approver
    if username is not None or password is not None:
        admin = authenticate_administrator(username or "", password or "", action="POST_FINANCIAL_CORRECTION_FAILED")
        admin_id, actor = admin.admin_id, admin.username
    else:
        from app.administrator_service import is_session_enforcement_enabled

        if is_session_enforcement_enabled():
            admin = require_authenticated_session(action="POST_FINANCIAL_CORRECTION_DENIED")
            admin_id, actor = admin.admin_id, admin.username
    with SessionLocal.begin() as db:
        posting_period = _open_posting_period(db, posted_on)
        original_amount, _source_date, closed_period_id = _target_original_amount(db, target_type, target_id, ledger)
        if closed_period_id == posting_period.period_id:
            raise FinanceError("A correction must be posted in a later open period, not the closed period itself.")
        if kind == "REVERSAL":
            if signed != -original_amount:
                raise FinanceError("A reversal must exactly cancel the original record amount.")
            duplicate = db.scalar(select(FinancialCorrection.correction_id).where(
                FinancialCorrection.target_type == target_type, FinancialCorrection.target_id == target_id,
                FinancialCorrection.correction_type == "REVERSAL"))
            if duplicate:
                raise FinanceError("This record already has a posted reversal.")
        row = FinancialCorrection(
            correction_type=kind, target_type=target_type, target_id=target_id, ledger=ledger,
            amount_minor=signed, closed_period_id=closed_period_id, posting_period_id=posting_period.period_id,
            posted_on=posted_on, reason=reason, approved_by=approver, admin_id=admin_id,
            created_at=_now(), notes=(notes or "").strip() or None,
        )
        db.add(row); db.flush()
        _audit(db, f"POST_FINANCIAL_{kind}", "financial_corrections", row.correction_id, actor,
               f"{ledger} {signed} pul against {target_type}#{target_id}; posting period {posting_period.period_id}; {reason}")
        return row.correction_id


def reverse_financial_transaction(target_type: str, target_id: int, ledger: str, *, reason: str, approved_by: str,
                                  posted_on: str | None = None, username: str | None = None,
                                  password: str | None = None) -> int:
    """Reverse an entire closed-period record with a new open-period reversal entry."""
    posted_on = posted_on or date.today().isoformat()
    with SessionLocal() as db:
        original_amount, _source_date, _closed_period_id = _target_original_amount(db, target_type, target_id, ledger)
    original_afn = _afn(original_amount)
    return post_financial_correction(
        target_type, target_id, ledger, -original_afn, correction_type="REVERSAL",
        reason=reason, approved_by=approved_by, posted_on=posted_on,
        username=username, password=password,
    )


def list_period_corrections(period_id: int | None = None) -> list[FinancialCorrection]:
    with SessionLocal() as db:
        query = select(FinancialCorrection)
        if period_id is not None:
            query = query.where((FinancialCorrection.closed_period_id == period_id) | (FinancialCorrection.posting_period_id == period_id))
        return list(db.scalars(query.order_by(FinancialCorrection.correction_id)).all())


def list_period_snapshots(period_id: int) -> list[FinancialCloseSnapshot]:
    with SessionLocal() as db:
        return list(db.scalars(select(FinancialCloseSnapshot)
                               .where(FinancialCloseSnapshot.period_id == period_id)
                               .order_by(FinancialCloseSnapshot.generation)).all())


def list_period_reopens(period_id: int) -> list[FinancialPeriodReopen]:
    with SessionLocal() as db:
        return list(db.scalars(select(FinancialPeriodReopen)
                               .where(FinancialPeriodReopen.period_id == period_id)
                               .order_by(FinancialPeriodReopen.generation)).all())


# ---------------------------------------------------------------- management & queries
def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + text
    if text.startswith("-"):
        try:
            float(text.replace(",", ""))
        except ValueError:
            return "'" + text
    return text


def export_finance_csv(headers: list[str], rows: list[list], path: str) -> str:
    """Write financial tables as Excel-friendly UTF-8-SIG CSV."""
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_csv_safe(h) for h in headers])
        for row in rows:
            writer.writerow([_csv_safe(cell) for cell in row])
    return path


def has_any_financial_close() -> bool:
    with SessionLocal() as db:
        return db.scalar(select(FinancialClose.close_id).limit(1)) is not None


def list_financial_accounts(include_inactive: bool = True) -> list[dict]:
    """Return every financial account paired with live incoming, outgoing and balance."""
    with SessionLocal() as db:
        stmt = select(FinancialAccount).order_by(FinancialAccount.account_type, FinancialAccount.account_name)
        if not include_inactive:
            stmt = stmt.where(FinancialAccount.is_active == 1)
        accounts = db.scalars(stmt).all()
        totals: dict[tuple[int, str], int] = {}
        rows = db.execute(
            select(CashMovement.account_id, CashMovement.direction, func.coalesce(func.sum(CashMovement.amount_minor), 0))
            .where(CashMovement.status == "CONFIRMED")
            .group_by(CashMovement.account_id, CashMovement.direction)
        ).all()
        for account_id, direction, amount in rows:
            totals[(account_id, direction)] = int(amount or 0)
        results = []
        for account in accounts:
            incoming = totals.get((account.account_id, "IN"), 0)
            outgoing = totals.get((account.account_id, "OUT"), 0)
            results.append({
                "account": account,
                "incoming_minor": incoming,
                "outgoing_minor": outgoing,
                "balance_minor": account.opening_balance_minor + incoming - outgoing,
            })
        return results


def update_financial_account(
    account_id: int,
    *,
    account_name: str | None = None,
    account_type: str | None = None,
    opening_balance=None,
    opening_date: str | None = None,
    is_active: bool | None = None,
    actor: str | None = None,
) -> None:
    """Update account metadata; opening values are locked after any financial close."""
    with SessionLocal.begin() as db:
        account = db.get(FinancialAccount, account_id)
        if not account:
            raise FinanceError("Financial account not found.")
        changes: list[str] = []
        has_close = db.scalar(select(FinancialClose.close_id).limit(1)) is not None
        if account_name is not None:
            cleaned = account_name.strip()
            if not cleaned:
                raise FinanceError("Account name is required.")
            if cleaned != account.account_name:
                account.account_name = cleaned
                changes.append("account_name")
        if account_type is not None and account_type != account.account_type:
            if account_type not in {"CASH", "BANK"}:
                raise FinanceError("Provide an account name and CASH or BANK type.")
            if has_close:
                raise FinanceError("Account opening values cannot change after a financial close.")
            account.account_type = account_type
            changes.append("account_type")
        if opening_balance is not None:
            new_opening = _money(opening_balance, allow_zero=True)
            if new_opening != account.opening_balance_minor:
                if has_close:
                    raise FinanceError("Account opening values cannot change after a financial close.")
                account.opening_balance_minor = new_opening
                changes.append("opening_balance_minor")
        if opening_date is not None and opening_date != account.opening_date:
            try:
                date.fromisoformat(opening_date)
            except ValueError as exc:
                raise FinanceError("Opening date must use YYYY-MM-DD.") from exc
            if has_close:
                raise FinanceError("Account opening values cannot change after a financial close.")
            account.opening_date = opening_date
            changes.append("opening_date")
        if is_active is not None:
            flag = int(bool(is_active))
            if flag != account.is_active:
                account.is_active = flag
                changes.append("is_active")
        try:
            db.flush()
        except IntegrityError as exc:
            raise FinanceError("Account name already exists or violates a database constraint.") from exc
        if changes:
            _audit(db, "UPDATE_FINANCIAL_ACCOUNT", "financial_accounts", account_id, actor, ",".join(changes))


def set_financial_account_active(account_id: int, is_active: bool, actor: str | None = None) -> None:
    update_financial_account(account_id, is_active=is_active, actor=actor)


def list_expense_categories(include_inactive: bool = True) -> list[ExpenseCategory]:
    with SessionLocal() as db:
        stmt = select(ExpenseCategory).order_by(ExpenseCategory.name)
        if not include_inactive:
            stmt = stmt.where(ExpenseCategory.is_active == 1)
        return list(db.scalars(stmt).all())


def set_expense_category_active(category_id: int, is_active: bool, actor: str | None = None) -> None:
    with SessionLocal.begin() as db:
        row = db.get(ExpenseCategory, category_id)
        if not row:
            raise FinanceError("Expense category not found.")
        row.is_active = int(bool(is_active))
        _audit(db, "SET_EXPENSE_CATEGORY_STATUS", "expense_categories", category_id, actor,
               "Active" if is_active else "Inactive")


def list_courses_for_finance() -> list[Course]:
    with SessionLocal() as db:
        return list(db.scalars(select(Course).order_by(Course.course_code)).all())


def list_expenses(
    start_date: str | None = None,
    end_date: str | None = None,
    category_id: int | None = None,
    status: str | None = None,
    include_void: bool = True,
) -> list[dict]:
    if start_date:
        try:
            date.fromisoformat(start_date)
        except ValueError as exc:
            raise FinanceError("Start date must use YYYY-MM-DD.") from exc
    if end_date:
        try:
            date.fromisoformat(end_date)
        except ValueError as exc:
            raise FinanceError("End date must use YYYY-MM-DD.") from exc
    with SessionLocal() as db:
        stmt = (
            select(Expense, ExpenseCategory, Course)
            .join(ExpenseCategory, ExpenseCategory.category_id == Expense.category_id)
            .outerjoin(Course, Course.course_id == Expense.course_id)
        )
        if start_date:
            stmt = stmt.where(Expense.incurred_on >= start_date)
        if end_date:
            stmt = stmt.where(Expense.incurred_on <= end_date)
        if category_id is not None:
            stmt = stmt.where(Expense.category_id == category_id)
        if status:
            stmt = stmt.where(Expense.status == status.upper())
        elif not include_void:
            stmt = stmt.where(Expense.status != "VOID")
        rows = db.execute(stmt.order_by(Expense.incurred_on.desc(), Expense.expense_id.desc())).all()
        results = []
        for expense, category, course in rows:
            paid = _expense_paid_total(db, expense.expense_id)
            results.append({
                "expense": expense,
                "category": category,
                "course": course,
                "paid_minor": paid,
                "remaining_minor": max(0, expense.amount_minor - paid) if expense.status != "VOID" else 0,
            })
        return results


def approve_expense(expense_id: int, admin_id: int | None = None, actor: str | None = None) -> None:
    actor = _guard_session("APPROVE_EXPENSE_DENIED", actor)
    if admin_id is not None:
        verify_legacy_admin_call(admin_id, action="APPROVE_EXPENSE_DENIED")
    with SessionLocal.begin() as db:
        expense = db.get(Expense, expense_id)
        if not expense:
            raise FinanceError("Expense not found.")
        _check_open_period(db, expense.incurred_on)
        if expense.status != "DRAFT":
            raise FinanceError("Only a draft expense can be approved.")
        if admin_id is not None:
            _require_administrator(db, admin_id)
            expense.approved_by_admin_id = admin_id
        expense.status = "APPROVED"
        _audit(db, "APPROVE_EXPENSE", "expenses", expense_id, actor)


def void_expense(expense_id: int, reason: str, actor: str | None = None) -> None:
    actor = _guard_session("VOID_EXPENSE_DENIED", actor)
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("A documented reason is required to void an expense.")
    with SessionLocal.begin() as db:
        expense = db.get(Expense, expense_id)
        if not expense:
            raise FinanceError("Expense not found.")
        _check_open_period(db, expense.incurred_on)
        if expense.status == "VOID":
            raise FinanceError("This expense is already void.")
        if _expense_paid_total(db, expense_id) > 0:
            raise FinanceError("Cannot void an expense that already has confirmed payments; post a documented correction instead.")
        expense.status = "VOID"
        expense.reason = reason
        _audit(db, "VOID_EXPENSE", "expenses", expense_id, actor, reason)


def list_other_income(
    start_date: str | None = None,
    end_date: str | None = None,
    status: str | None = None,
    include_void: bool = True,
) -> list[dict]:
    if start_date:
        try:
            date.fromisoformat(start_date)
        except ValueError as exc:
            raise FinanceError("Start date must use YYYY-MM-DD.") from exc
    if end_date:
        try:
            date.fromisoformat(end_date)
        except ValueError as exc:
            raise FinanceError("End date must use YYYY-MM-DD.") from exc
    with SessionLocal() as db:
        stmt = (
            select(OtherIncome, FinancialAccount)
            .outerjoin(FinancialAccount, FinancialAccount.account_id == OtherIncome.account_id)
        )
        if start_date:
            stmt = stmt.where(OtherIncome.received_at >= start_date)
        if end_date:
            stmt = stmt.where(OtherIncome.received_at <= end_date + "T23:59:59.999999")
        if status:
            stmt = stmt.where(OtherIncome.status == status.upper())
        elif not include_void:
            stmt = stmt.where(OtherIncome.status != "VOID")
        rows = db.execute(stmt.order_by(OtherIncome.received_at.desc(), OtherIncome.income_id.desc())).all()
        return [{"income": income, "account": account} for income, account in rows]


def void_other_income(income_id: int, reason: str, actor: str | None = None) -> None:
    actor = _guard_session("VOID_OTHER_INCOME_DENIED", actor)
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("A documented reason is required to void an income record.")
    with SessionLocal.begin() as db:
        income = db.get(OtherIncome, income_id)
        if not income:
            raise FinanceError("Other income record not found.")
        _check_open_period(db, income.received_at)
        if income.status == "VOID":
            raise FinanceError("This income record is already void.")
        income.status = "VOID"
        income.description = f"{income.description} | VOID: {reason}" if income.description else f"VOID: {reason}"
        movements = db.scalars(select(CashMovement).where(
            CashMovement.source_type == "OTHER_INCOME",
            CashMovement.source_id == str(income_id),
            CashMovement.status == "CONFIRMED",
        )).all()
        for movement in movements:
            movement.status = "VOID"
            movement.reason = reason
        _audit(db, "VOID_OTHER_INCOME", "other_income", income_id, actor, reason)


def list_cash_movements(
    account_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    source_type: str | None = None,
    include_void: bool = True,
) -> list[dict]:
    if start_date:
        try:
            date.fromisoformat(start_date)
        except ValueError as exc:
            raise FinanceError("Start date must use YYYY-MM-DD.") from exc
    if end_date:
        try:
            date.fromisoformat(end_date)
        except ValueError as exc:
            raise FinanceError("End date must use YYYY-MM-DD.") from exc
    with SessionLocal() as db:
        stmt = (
            select(CashMovement, FinancialAccount)
            .join(FinancialAccount, FinancialAccount.account_id == CashMovement.account_id)
        )
        if account_id is not None:
            stmt = stmt.where(CashMovement.account_id == account_id)
        if start_date:
            stmt = stmt.where(CashMovement.occurred_at >= start_date)
        if end_date:
            stmt = stmt.where(CashMovement.occurred_at <= end_date + "T23:59:59.999999")
        if source_type:
            stmt = stmt.where(CashMovement.source_type == source_type.upper())
        if not include_void:
            stmt = stmt.where(CashMovement.status != "VOID")
        rows = db.execute(stmt.order_by(CashMovement.occurred_at.desc(), CashMovement.movement_id.desc())).all()
        return [{"movement": movement, "account": account} for movement, account in rows]


def list_unreconciled_payments(start_date: str | None = None, end_date: str | None = None) -> list[dict]:
    """Return confirmed, non-void fee receipts that lack a cash/bank movement."""
    with SessionLocal() as db:
        reconciled_ids = {
            row for row in db.scalars(
                select(CashMovement.source_id).where(CashMovement.source_type == "PAYMENT")
            ).all()
        }
        stmt = (
            select(Payment, Student)
            .join(Student, Student.student_id == Payment.student_id)
            .where(Payment.is_void.is_(False))
        )
        if start_date:
            stmt = stmt.where(Payment.paid_at >= start_date)
        if end_date:
            stmt = stmt.where(Payment.paid_at <= end_date + "T23:59:59.999999")
        rows = db.execute(stmt.order_by(Payment.paid_at.desc(), Payment.id.desc())).all()
        return [
            {"payment": payment, "student": student, "amount_minor": _money(payment.amount_received)}
            for payment, student in rows
            if str(payment.id) not in reconciled_ids
        ]


def list_confirmed_payments() -> list[dict]:
    with SessionLocal() as db:
        rows = db.execute(
            select(Payment, Student)
            .join(Student, Student.student_id == Payment.student_id)
            .where(Payment.is_void.is_(False))
            .order_by(Payment.paid_at.desc(), Payment.id.desc())
        ).all()
        return [{"payment": payment, "student": student, "amount_minor": _money(payment.amount_received)} for payment, student in rows]


def list_payment_allocations_summary(payment_id: int) -> list[dict]:
    """Return allocations on a payment alongside already-refunded and remaining pul."""
    with SessionLocal() as db:
        payment = db.get(Payment, payment_id)
        if not payment or payment.is_void:
            raise FinanceError("Confirmed, non-void payment not found.")
        allocs = db.scalars(
            select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
            .order_by(PaymentAllocation.id)
        ).all()
        results = []
        for alloc in allocs:
            allocated_minor = _money(alloc.allocated_amount)
            refunded = int(db.scalar(
                select(func.coalesce(func.sum(RefundAllocation.amount_minor), 0))
                .join(Refund, Refund.refund_id == RefundAllocation.refund_id)
                .where(
                    RefundAllocation.payment_allocation_id == alloc.id,
                    Refund.status.in_(("APPROVED", "PAID")),
                )
            ) or 0)
            results.append({
                "allocation": alloc,
                "allocated_minor": allocated_minor,
                "refunded_minor": refunded,
                "refundable_minor": max(0, allocated_minor - refunded),
            })
        return results


def list_refunds(status: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        stmt = (
            select(Refund, Payment, Student, FinancialAccount)
            .join(Payment, Payment.id == Refund.payment_id)
            .join(Student, Student.student_id == Payment.student_id)
            .outerjoin(FinancialAccount, FinancialAccount.account_id == Refund.account_id)
        )
        if status:
            stmt = stmt.where(Refund.status == status.upper())
        rows = db.execute(stmt.order_by(Refund.refund_id.desc())).all()
        return [
            {"refund": refund, "payment": payment, "student": student, "account": account}
            for refund, payment, student, account in rows
        ]


def reject_refund(refund_id: int, reason: str, actor: str | None = None) -> None:
    actor = _guard_session("REJECT_REFUND_DENIED", actor)
    reason = (reason or "").strip()
    if not reason:
        raise FinanceError("A documented reason is required to reject a refund.")
    with SessionLocal.begin() as db:
        refund = db.get(Refund, refund_id)
        if not refund or refund.status != "PENDING":
            raise FinanceError("Only a pending refund can be rejected.")
        refund.status = "REJECTED"
        refund.reason = f"{refund.reason} | REJECTED: {reason}"
        _audit(db, "REJECT_REFUND", "fee_refunds", refund_id, actor, reason)
