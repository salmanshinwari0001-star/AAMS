# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Monthly teacher commission calculation, salary lifecycle and payments.

Commission is calculated only from fee amounts actually received (non-void
payment allocations) dated inside the financial period, minus paid refunds
attributed to those receipts. Each source line snapshots the payment,
allocation, enrollment, offering, assignment, rate and computed commission so
every figure stays traceable. Attendance never changes commission or salary
automatically.

Rounding policy: commission = (received_pul * rate_bps + 5000) // 10000
(integer round-half-up at the line level; results stay exact integer pul).
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import (
    ClassOffering,
    OfferingTeacherAssignment,
    Teacher,
    TeacherAssignment,
)
from app.database import SessionLocal
from app.fee_models import (
    MonthlyFeeCharge,
    Payment,
    PaymentAllocation,
    StudentFeeAssignment,
)
from app.finance_models import (
    CashMovement,
    FinancialAccount,
    FinancialPeriod,
    Refund,
    RefundAllocation,
    SalaryPayment,
    TeacherSalary,
    TeacherSalaryAdjustment,
    TeacherSalaryLine,
)
from app.models import Enrollment
from app.teacher_service import _effective_rate_in_session

PULS_PER_AFN = 100
SALARY_STATUSES = ("DRAFT", "APPROVED", "PARTIALLY_PAID", "PAID", "VOID")
PAID_STATUSES = ("APPROVED", "PARTIALLY_PAID", "PAID")


class PayrollError(ValueError):
    """Raised for commission, salary, adjustment and payment rule violations."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _audit(db, action: str, entity: str, record_id: int, actor: str | None, detail: str | None = None,
           *, result: str = "SUCCESS", administrator_id: int | None = None, reason: str | None = None) -> None:
    from app.administrator_service import current_session
    from app.audit_service import log_audit_in_session

    session = current_session()
    log_audit_in_session(
        db,
        action=action,
        action_type=action,
        entity_type=entity,
        entity_id=str(record_id),
        changed_fields=f"{entity}#{record_id}" + (f": {detail}" if detail else ""),
        description=detail or f"{action} on {entity}#{record_id}",
        reason=reason,
        result=result,
        source_module="payroll_service",
        actor=actor or (session.username if session else "Administrator"),
        administrator_id=administrator_id if administrator_id is not None else (session.admin_id if session else None),
    )


def _money(value, *, allow_zero: bool = False) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PayrollError("Amount must be a valid decimal AFN amount.") from exc
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise PayrollError("Amount must be greater than zero." if not allow_zero else "Amount cannot be negative.")
    scaled = amount * PULS_PER_AFN
    integral = scaled.quantize(Decimal(1))
    if scaled != integral:
        raise PayrollError("Amount may have at most two decimal places.")
    return int(integral)


def _signed_money(value) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PayrollError("Amount must be a valid decimal AFN amount.") from exc
    if not amount.is_finite() or amount == 0:
        raise PayrollError("Amount must be a non-zero decimal AFN amount.")
    scaled = amount * PULS_PER_AFN
    integral = scaled.quantize(Decimal(1))
    if scaled != integral:
        raise PayrollError("Amount may have at most two decimal places.")
    return int(integral)


def _afn(puls: int) -> Decimal:
    return (Decimal(puls) / PULS_PER_AFN).quantize(Decimal("0.01"))


def commission_for(base_pul: int, rate_bps: int) -> int:
    """Exact integer round-half-up commission: base * bps / 10000."""
    if base_pul <= 0 or rate_bps <= 0:
        return 0
    return (int(base_pul) * int(rate_bps) + 5000) // 10000


def _period_bounds(period: FinancialPeriod) -> tuple[str, str]:
    return period.period_start, period.period_end + "T23:59:59.999999"


def list_periods() -> list[FinancialPeriod]:
    with SessionLocal() as db:
        return list(db.scalars(select(FinancialPeriod).order_by(
            FinancialPeriod.period_start.desc(), FinancialPeriod.period_id.desc())).all())


def list_accounts() -> list[FinancialAccount]:
    with SessionLocal() as db:
        return list(db.scalars(select(FinancialAccount).where(
            FinancialAccount.is_active == 1).order_by(FinancialAccount.account_name)).all())


def _open_period_for_period(db, period_id: int) -> FinancialPeriod:
    period = db.get(FinancialPeriod, period_id)
    if not period:
        raise PayrollError("Financial period not found.")
    if period.status == "CLOSED":
        raise PayrollError("The financial period is closed; reopen it with authorization before changing salaries.")
    return period


def _open_period_for_date(db, when: str) -> None:
    period = db.scalar(select(FinancialPeriod).where(
        FinancialPeriod.period_start <= when[:10], FinancialPeriod.period_end >= when[:10]))
    if period and period.status == "CLOSED":
        raise PayrollError("This date is in a closed financial period; post a documented correction instead.")


# ---------------------------------------------------------------- attribution
def _resolve_attribution(db, enrollment_id: int, teacher_id: int, transaction_day: str,
                         offering_id: int | None) -> tuple[OfferingTeacherAssignment | None, TeacherAssignment | None, int | None, bool]:
    """Return (offering_assignment, legacy_assignment, offering_id, attributed).

    Rate precedence:
      1. ``OfferingTeacherAssignment.commission_basis_points`` (offering-level override)
      2. ``TeacherAssignment.commission_basis_points`` (legacy enrollment fallback override)
      3. ``TeacherCommissionRate`` effective on the transaction date (or ``Teacher.commission_basis_points``)

    Attribution follows the offering-level assignment first so a teacher is never
    double-counted via both assignment tables on the same receipt.
    """
    if offering_id is not None:
        rows = db.scalars(select(OfferingTeacherAssignment).where(
            OfferingTeacherAssignment.offering_id == offering_id,
            OfferingTeacherAssignment.teacher_id == teacher_id,
            OfferingTeacherAssignment.status == "Active",
        ).order_by(OfferingTeacherAssignment.valid_from)).all()
        match = None
        for row in rows:
            if row.valid_from <= transaction_day and (row.valid_to is None or row.valid_to >= transaction_day):
                match = row  # latest valid_from wins
        if match is not None:
            return match, None, offering_id, True
    legacy = db.scalars(select(TeacherAssignment).where(
        TeacherAssignment.enrollment_id == enrollment_id,
        TeacherAssignment.teacher_id == teacher_id,
        TeacherAssignment.assigned_from <= transaction_day,
        (TeacherAssignment.assigned_to.is_(None)) | (TeacherAssignment.assigned_to >= transaction_day),
    ).order_by(TeacherAssignment.assigned_from)).all()
    if legacy:
        return None, legacy[-1], offering_id, True
    return None, None, offering_id, False


def _line_rate(db, teacher_id: int, assignment: OfferingTeacherAssignment | None,
               legacy_assignment: TeacherAssignment | None, transaction_day: str) -> int | None:
    if assignment is not None and assignment.commission_basis_points is not None:
        return assignment.commission_basis_points
    if legacy_assignment is not None and legacy_assignment.commission_basis_points is not None:
        return legacy_assignment.commission_basis_points
    return _effective_rate_in_session(db, teacher_id, transaction_day)


def _offering_day_total_rate_bps(db, offering_id: int | None, enrollment_id: int, day: str) -> int:
    """Compute total attributed bps across all active teachers on a receipt date."""
    total = 0
    seen_teachers: set[int] = set()
    if offering_id is not None:
        for row in db.scalars(select(OfferingTeacherAssignment).where(
            OfferingTeacherAssignment.offering_id == offering_id,
            OfferingTeacherAssignment.status == "Active",
            OfferingTeacherAssignment.valid_from <= day,
            (OfferingTeacherAssignment.valid_to.is_(None)) | (OfferingTeacherAssignment.valid_to >= day),
        )).all():
            seen_teachers.add(row.teacher_id)
            total += (
                row.commission_basis_points
                if row.commission_basis_points is not None
                else (_effective_rate_in_session(db, row.teacher_id, day) or 0)
            )
    for row in db.scalars(select(TeacherAssignment).where(
        TeacherAssignment.enrollment_id == enrollment_id,
        TeacherAssignment.assigned_from <= day,
        (TeacherAssignment.assigned_to.is_(None)) | (TeacherAssignment.assigned_to >= day),
    )).all():
        if row.teacher_id in seen_teachers:
            continue
        seen_teachers.add(row.teacher_id)
        total += (
            row.commission_basis_points
            if row.commission_basis_points is not None
            else (_effective_rate_in_session(db, row.teacher_id, day) or 0)
        )
    return total


def _build_lines(db, teacher: Teacher, period: FinancialPeriod) -> tuple[list[dict], list[str]]:
    """Compute commission lines for one teacher and period without saving anything."""
    start_ts, end_ts = _period_bounds(period)
    lines: list[dict] = []
    notes: list[str] = []

    allocations = db.execute(
        select(PaymentAllocation, Payment, MonthlyFeeCharge, StudentFeeAssignment)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(MonthlyFeeCharge, MonthlyFeeCharge.id == PaymentAllocation.monthly_fee_charge_id)
        .join(StudentFeeAssignment, StudentFeeAssignment.id == MonthlyFeeCharge.student_fee_assignment_id)
        .where(Payment.is_void.is_(False), Payment.paid_at >= start_ts, Payment.paid_at <= end_ts)
        .order_by(Payment.paid_at, PaymentAllocation.id)
    ).all()
    for allocation, payment, charge, fee_assignment in allocations:
        if fee_assignment.enrollment_id is None:
            notes.append(f"Receipt {payment.receipt_no}: fee assignment is not linked to an enrollment; skipped.")
            continue
        enrollment = db.get(Enrollment, fee_assignment.enrollment_id)
        offering_id = enrollment.class_id if enrollment else None
        pay_day = payment.paid_at.date().isoformat()
        offering_assignment, legacy_assignment, offering_id, attributed = _resolve_attribution(
            db, fee_assignment.enrollment_id, teacher.teacher_id, pay_day, offering_id)
        if not attributed:
            continue
        rate = _line_rate(db, teacher.teacher_id, offering_assignment, legacy_assignment, pay_day)
        if rate is None:
            notes.append(f"Receipt {payment.receipt_no}: no commission rate is effective on {pay_day}; skipped.")
            continue
        total_bps = _offering_day_total_rate_bps(db, offering_id, fee_assignment.enrollment_id, pay_day)
        if total_bps > 10000:
            raise PayrollError(
                f"Receipt {payment.receipt_no} on {pay_day}: combined teacher commission exceeds 100% "
                f"({total_bps / 100:.2f}%). Resolve overlapping assignments before calculating payroll."
            )
        base = _money(allocation.allocated_amount, allow_zero=True)
        if base <= 0:
            continue
        lines.append({
            "line_type": "FEE_RECEIVED",
            "offering_id": offering_id,
            "enrollment_id": fee_assignment.enrollment_id,
            "payment_id": payment.id,
            "payment_receipt_no": payment.receipt_no,
            "payment_allocation_id": allocation.id,
            "refund_id": None,
            "refund_allocation_id": None,
            "monthly_fee_charge_id": charge.id,
            "teacher_assignment_id": offering_assignment.assignment_id if offering_assignment else None,
            "legacy_assignment_id": legacy_assignment.assignment_id if legacy_assignment else None,
            "transaction_at": payment.paid_at.isoformat(),
            "commission_base_minor": base,
            "rate_bps": int(rate),
            "commission_minor": commission_for(base, int(rate)),
        })

    refund_rows = db.execute(
        select(RefundAllocation, Refund, PaymentAllocation, Payment, MonthlyFeeCharge, StudentFeeAssignment)
        .join(Refund, Refund.refund_id == RefundAllocation.refund_id)
        .join(PaymentAllocation, PaymentAllocation.id == RefundAllocation.payment_allocation_id)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(MonthlyFeeCharge, MonthlyFeeCharge.id == PaymentAllocation.monthly_fee_charge_id)
        .join(StudentFeeAssignment, StudentFeeAssignment.id == MonthlyFeeCharge.student_fee_assignment_id)
        .where(Refund.status == "PAID", Refund.paid_at >= start_ts, Refund.paid_at <= end_ts)
        .order_by(Refund.paid_at, RefundAllocation.refund_allocation_id)
    ).all()
    for refund_allocation, refund, allocation, payment, charge, fee_assignment in refund_rows:
        if fee_assignment.enrollment_id is None:
            notes.append(f"Refund #{refund.refund_id}: fee assignment is not linked to an enrollment; skipped.")
            continue
        enrollment = db.get(Enrollment, fee_assignment.enrollment_id)
        offering_id = enrollment.class_id if enrollment else None
        # Attribution and rate follow the ORIGINAL receipt date; the refund is
        # only counted in the month it was paid.
        original_day = payment.paid_at.date().isoformat()
        offering_assignment, legacy_assignment, offering_id, attributed = _resolve_attribution(
            db, fee_assignment.enrollment_id, teacher.teacher_id, original_day, offering_id)
        if not attributed:
            continue
        rate = _line_rate(db, teacher.teacher_id, offering_assignment, legacy_assignment, original_day)
        if rate is None:
            notes.append(f"Refund #{refund.refund_id}: no commission rate is effective on {original_day}; skipped.")
            continue
        base = int(refund_allocation.amount_minor)
        if base <= 0:
            continue
        lines.append({
            "line_type": "REFUND_ADJUSTMENT",
            "offering_id": offering_id,
            "enrollment_id": fee_assignment.enrollment_id,
            "payment_id": payment.id,
            "payment_receipt_no": payment.receipt_no,
            "payment_allocation_id": allocation.id,
            "refund_id": refund.refund_id,
            "refund_allocation_id": refund_allocation.refund_allocation_id,
            "monthly_fee_charge_id": charge.id,
            "teacher_assignment_id": offering_assignment.assignment_id if offering_assignment else None,
            "legacy_assignment_id": legacy_assignment.assignment_id if legacy_assignment else None,
            "transaction_at": refund.paid_at,
            "commission_base_minor": base,
            "rate_bps": int(rate),
            "commission_minor": -commission_for(base, int(rate)),
        })
    return lines, notes


def _snapshot_rate(db, teacher_id: int, period: FinancialPeriod) -> int:
    rate = _effective_rate_in_session(db, teacher_id, period.period_end)
    if rate is None:
        rate = _effective_rate_in_session(db, teacher_id, period.period_start)
    return int(rate) if rate is not None else 0


def preview_salary(teacher_id: int, period_id: int) -> dict:
    """Return a calculated preview (amounts, lines, notes) without saving."""
    with SessionLocal() as db:
        teacher = db.get(Teacher, teacher_id)
        period = db.get(FinancialPeriod, period_id)
        if not teacher:
            raise PayrollError("Teacher not found.")
        if not period:
            raise PayrollError("Financial period not found.")
        lines, notes = _build_lines(db, teacher, period)
        fee_commission = sum(line["commission_minor"] for line in lines if line["line_type"] == "FEE_RECEIVED")
        refund_deduction = sum(-line["commission_minor"] for line in lines if line["line_type"] == "REFUND_ADJUSTMENT")
        gross = max(0, fee_commission - refund_deduction)
        return {
            "teacher": teacher, "period": period, "lines": lines, "notes": notes,
            "fee_commission_minor": fee_commission,
            "refund_deduction_minor": refund_deduction,
            "gross_commission_minor": gross,
            "commission_basis_points": _snapshot_rate(db, teacher_id, period),
        }


def calculate_salary(teacher_id: int, period_id: int, actor: str | None = None) -> int:
    """Idempotently calculate (or recalculate a DRAFT) salary from received fees.

    - DRAFT salaries are recalculated in place with fresh traceable lines.
    - APPROVED/PARTIALLY_PAID/PAID/VOID salaries are protected and never
      overwritten; use salary adjustments instead.
    """
    with SessionLocal.begin() as db:
        teacher = db.get(Teacher, teacher_id)
        period = _open_period_for_period(db, period_id)
        if not teacher:
            raise PayrollError("Teacher not found.")
        if teacher.status != "Active":
            raise PayrollError("Teacher is inactive.")
        existing = db.scalar(select(TeacherSalary).where(
            TeacherSalary.teacher_id == teacher_id, TeacherSalary.period_id == period_id))
        if existing and existing.status != "DRAFT":
            raise PayrollError(
                "This salary is already approved or closed and cannot be overwritten; post an adjustment instead.")
        lines, notes = _build_lines(db, teacher, period)
        fee_commission = sum(line["commission_minor"] for line in lines if line["line_type"] == "FEE_RECEIVED")
        refund_deduction = sum(-line["commission_minor"] for line in lines if line["line_type"] == "REFUND_ADJUSTMENT")
        gross = max(0, fee_commission - refund_deduction)
        snapshot_rate = _snapshot_rate(db, teacher_id, period)
        if existing:
            salary = existing
            db.execute(TeacherSalaryLine.__table__.delete().where(TeacherSalaryLine.salary_id == salary.salary_id))
            salary.commission_basis_points = snapshot_rate
            salary.gross_commission_minor = gross
            salary.refund_deduction_minor = refund_deduction
            salary.fine_minor = 0
            salary.adjustment_minor = 0
            salary.net_salary_minor = gross
            salary.calculated_at = _now()
            action = "RECALCULATE_TEACHER_SALARY"
        else:
            salary = TeacherSalary(
                teacher_id=teacher_id, period_id=period_id, commission_basis_points=snapshot_rate,
                gross_commission_minor=gross, refund_deduction_minor=refund_deduction,
                fine_minor=0, adjustment_minor=0,
                net_salary_minor=gross, status="DRAFT", calculated_at=_now(),
            )
            db.add(salary)
            db.flush()
            action = "CALCULATE_TEACHER_SALARY"
        for line in lines:
            db.add(TeacherSalaryLine(salary_id=salary.salary_id, teacher_id=teacher_id,
                                     created_at=_now(), **line))
        db.flush()
        _audit(db, action, "teacher_salaries", salary.salary_id, actor,
               f"teacher={teacher_id}; period={period_id}; gross={gross} pul; lines={len(lines)}"
               + (f"; notes={len(notes)}" if notes else ""))
        return salary.salary_id


def salary_detail(salary_id: int) -> dict:
    with SessionLocal() as db:
        salary = db.get(TeacherSalary, salary_id)
        if not salary:
            raise PayrollError("Salary record not found.")
        teacher = db.get(Teacher, salary.teacher_id)
        period = db.get(FinancialPeriod, salary.period_id)
        lines = list(db.scalars(select(TeacherSalaryLine).where(
            TeacherSalaryLine.salary_id == salary_id).order_by(TeacherSalaryLine.line_id)).all())
        line_views = []
        for line in lines:
            offering = db.get(ClassOffering, line.offering_id) if line.offering_id else None
            assignment = db.get(OfferingTeacherAssignment, line.teacher_assignment_id) if line.teacher_assignment_id else None
            if assignment is not None:
                label = f"Offering #{assignment.assignment_id}"
            elif getattr(line, "legacy_assignment_id", None) is not None:
                label = f"Legacy #{line.legacy_assignment_id}"
            else:
                label = "Legacy enrollment assignment"
            line_views.append({
                "line": line, "offering": offering, "assignment": assignment,
                "offering_name": offering.class_code if offering else "",
                "assignment_label": label,
            })
        payments = list(db.scalars(select(SalaryPayment).where(
            SalaryPayment.salary_id == salary_id).order_by(SalaryPayment.salary_payment_id)).all())
        adjustments = list(db.scalars(select(TeacherSalaryAdjustment).where(
            TeacherSalaryAdjustment.salary_id == salary_id).order_by(TeacherSalaryAdjustment.adjustment_id)).all())
        paid = sum(p.amount_minor for p in payments if p.status == "CONFIRMED")
        return {
            "salary": salary, "teacher": teacher, "period": period, "lines": line_views,
            "payments": payments, "adjustments": adjustments, "paid_minor": paid,
            "outstanding_minor": max(0, salary.net_salary_minor - paid),
        }


def list_salaries(period_id: int | None = None, teacher_id: int | None = None,
                  status: str | None = None) -> list[TeacherSalary]:
    with SessionLocal() as db:
        stmt = select(TeacherSalary)
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            stmt = stmt.where(TeacherSalary.teacher_id == teacher_id)
        if status:
            stmt = stmt.where(TeacherSalary.status == status.upper())
        return list(db.scalars(stmt.order_by(TeacherSalary.salary_id.desc())).all())


def _paid_total(db, salary_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).where(
        SalaryPayment.salary_id == salary_id, SalaryPayment.status == "CONFIRMED")) or 0)


def approve_salary(salary_id: int, admin_id: int, actor: str | None = None) -> None:
    from app.academic_models import Administrator
    from app.administrator_service import verify_legacy_admin_call

    verify_legacy_admin_call(admin_id, action="APPROVE_SALARY_DENIED")
    with SessionLocal.begin() as db:
        salary = db.get(TeacherSalary, salary_id)
        if not salary:
            raise PayrollError("Salary record not found.")
        period = _open_period_for_period(db, salary.period_id)
        if salary.status != "DRAFT":
            raise PayrollError("Only a draft salary can be approved.")
        if not db.get(Administrator, admin_id):
            raise PayrollError("A valid administrator is required to approve a salary.")
        salary.status = "APPROVED"
        salary.approved_by_admin_id = admin_id
        salary.approved_at = _now()
        _audit(db, "APPROVE_TEACHER_SALARY", "teacher_salaries", salary_id, actor,
               f"period={period.period_id}; net={salary.net_salary_minor} pul")


def approve_salary_authorized(
    salary_id: int,
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then approve a draft salary."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="APPROVE_SALARY_DENIED", username=username, password=password
    )
    approve_salary(salary_id, admin.admin_id, actor=admin.username)


def void_salary(salary_id: int, reason: str, actor: str | None = None) -> None:
    from app.administrator_service import (
        is_session_enforcement_enabled,
        require_authenticated_session,
    )

    if is_session_enforcement_enabled():
        admin = require_authenticated_session(action="VOID_SALARY_DENIED")
        actor = actor or admin.username
    reason = (reason or "").strip()
    if not reason:
        raise PayrollError("A documented reason is required to void a salary.")
    with SessionLocal.begin() as db:
        salary = db.get(TeacherSalary, salary_id)
        if not salary:
            raise PayrollError("Salary record not found.")
        _open_period_for_period(db, salary.period_id)
        if salary.status == "VOID":
            raise PayrollError("This salary is already void.")
        if salary.status in ("PARTIALLY_PAID", "PAID") or _paid_total(db, salary_id) > 0:
            raise PayrollError("Reverse the confirmed salary payments before voiding this salary.")
        salary.status = "VOID"
        salary.void_reason = reason
        salary.voided_at = _now()
        salary.voided_by = (actor or "Administrator").strip() or "Administrator"
        _audit(db, "VOID_TEACHER_SALARY", "teacher_salaries", salary_id, actor, reason)


def void_salary_authorized(
    salary_id: int,
    reason: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then void an unpaid salary."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="VOID_SALARY_DENIED", username=username, password=password
    )
    void_salary(salary_id, reason, actor=admin.username)


# ---------------------------------------------------------------- adjustments
def request_salary_adjustment(salary_id: int, adjustment_type: str, amount, reason: str,
                              requested_by: str, actor: str | None = None) -> int:
    kind = (adjustment_type or "").upper()
    if kind not in {"BONUS", "DEDUCTION", "CORRECTION", "REVERSAL"}:
        raise PayrollError("Adjustment type must be BONUS, DEDUCTION, CORRECTION or REVERSAL.")
    signed = _signed_money(amount)
    if kind == "DEDUCTION" and signed > 0:
        signed = -signed
    reason = (reason or "").strip()
    if not reason:
        raise PayrollError("A documented reason is required for a salary adjustment.")
    with SessionLocal.begin() as db:
        salary = db.get(TeacherSalary, salary_id)
        if not salary:
            raise PayrollError("Salary record not found.")
        _open_period_for_period(db, salary.period_id)
        if salary.status == "VOID":
            raise PayrollError("A void salary cannot be adjusted.")
        row = TeacherSalaryAdjustment(
            salary_id=salary_id, adjustment_type=kind, amount_minor=signed, reason=reason,
            status="PENDING", requested_at=_now(),
            requested_by=(requested_by or "").strip() or "Administrator",
        )
        db.add(row)
        db.flush()
        _audit(db, "REQUEST_SALARY_ADJUSTMENT", "teacher_salary_adjustments", row.adjustment_id,
               actor, f"salary={salary_id}; {kind} {signed} pul; {reason}")
        return row.adjustment_id


def _recalculate_net(db, salary: TeacherSalary) -> None:
    approved = int(db.scalar(select(func.coalesce(func.sum(TeacherSalaryAdjustment.amount_minor), 0)).where(
        TeacherSalaryAdjustment.salary_id == salary.salary_id,
        TeacherSalaryAdjustment.status == "APPROVED")) or 0)
    salary.adjustment_minor = approved
    # Legacy rows may carry a fine; new calculations always set fine_minor = 0.
    salary.net_salary_minor = max(0, salary.gross_commission_minor - salary.fine_minor + approved)
    paid = _paid_total(db, salary.salary_id)
    if salary.status in PAID_STATUSES:
        if paid >= salary.net_salary_minor and salary.net_salary_minor > 0:
            salary.status = "PAID"
        elif paid > 0:
            salary.status = "PARTIALLY_PAID"
        else:
            salary.status = "APPROVED"


def decide_salary_adjustment(adjustment_id: int, decision: str, admin_id: int,
                             actor: str | None = None) -> None:
    from app.academic_models import Administrator
    from app.administrator_service import verify_legacy_admin_call

    verify_legacy_admin_call(admin_id, action="DECIDE_ADJUSTMENT_DENIED")
    decision = (decision or "").upper()
    if decision not in {"APPROVED", "REJECTED"}:
        raise PayrollError("Decision must be APPROVED or REJECTED.")
    with SessionLocal.begin() as db:
        row = db.get(TeacherSalaryAdjustment, adjustment_id)
        if not row:
            raise PayrollError("Salary adjustment not found.")
        if row.status != "PENDING":
            raise PayrollError("Only a pending adjustment can be decided.")
        salary = db.get(TeacherSalary, row.salary_id)
        _open_period_for_period(db, salary.period_id)
        if salary.status == "VOID":
            raise PayrollError("A void salary cannot be adjusted.")
        if not db.get(Administrator, admin_id):
            raise PayrollError("A valid administrator is required.")
        if decision == "APPROVED" and salary.status == "DRAFT":
            raise PayrollError("Approve the salary before approving its adjustments.")
        row.status = decision
        row.approved_by_admin_id = admin_id
        row.approved_at = _now()
        db.flush()
        if decision == "APPROVED":
            _recalculate_net(db, salary)
            if salary.net_salary_minor < _paid_total(db, salary.salary_id):
                raise PayrollError("The adjustment would reduce the net salary below the amount already paid.")
        _audit(
            db,
            "APPROVE_SALARY_ADJUSTMENT" if decision == "APPROVED" else "REJECT_SALARY_ADJUSTMENT",
            "teacher_salary_adjustments",
            adjustment_id,
            actor,
            f"salary={row.salary_id}; {row.amount_minor} pul",
            administrator_id=admin_id,
        )


def decide_salary_adjustment_authorized(
    adjustment_id: int,
    decision: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then decide a pending adjustment."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="DECIDE_ADJUSTMENT_DENIED", username=username, password=password
    )
    decide_salary_adjustment(adjustment_id, decision, admin.admin_id, actor=admin.username)


def list_salaries_filtered(
    period_id: int | None = None,
    teacher_query: str | None = None,
    course_id: int | None = None,
    status: str | None = None,
) -> list[TeacherSalary]:
    """Filter salaries by period, teacher name/code, course, and status."""
    with SessionLocal() as db:
        stmt = select(TeacherSalary).join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id)
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if status:
            stmt = stmt.where(TeacherSalary.status == status.upper())
        if course_id is not None:
            sub = (
                select(OfferingTeacherAssignment.teacher_id)
                .join(ClassOffering, ClassOffering.class_id == OfferingTeacherAssignment.offering_id)
                .where(ClassOffering.course_id == course_id)
            )
            stmt = stmt.where(TeacherSalary.teacher_id.in_(sub))
        if teacher_query and teacher_query.strip():
            needle = f"%{teacher_query.strip().lower()}%"
            stmt = stmt.where(
                func.lower(Teacher.teacher_code).like(needle)
                | func.lower(Teacher.first_name).like(needle)
                | func.lower(func.coalesce(Teacher.last_name, "")).like(needle)
            )
        return list(db.scalars(stmt.order_by(TeacherSalary.salary_id.desc())).all())


def list_salary_adjustments(salary_id: int) -> list[TeacherSalaryAdjustment]:
    with SessionLocal() as db:
        return list(db.scalars(select(TeacherSalaryAdjustment).where(
            TeacherSalaryAdjustment.salary_id == salary_id
        ).order_by(TeacherSalaryAdjustment.adjustment_id)).all())


# ---------------------------------------------------------------- payments
def record_salary_payment(salary_id: int, account_id: int, amount, paid_at: str, method: str,
                          receipt_no: str, actor: str | None = None) -> int:
    """Pay part or all of an approved salary from a cash/bank account."""
    from app.administrator_service import (
        is_session_enforcement_enabled,
        require_authenticated_session,
    )

    if is_session_enforcement_enabled():
        admin = require_authenticated_session(action="PAY_SALARY_DENIED")
        actor = actor or admin.username
    value = _money(amount)
    try:
        when = datetime.fromisoformat(paid_at)
    except ValueError as exc:
        raise PayrollError("Salary payment timestamp must be ISO format.") from exc
    method = (method or "").strip().upper() or "CASH"
    if method not in {"CASH", "BANK", "MOBILE", "OTHER"}:
        raise PayrollError("Payment method must be CASH, BANK, MOBILE or OTHER.")
    receipt_no = (receipt_no or "").strip()
    if not receipt_no:
        raise PayrollError("A unique receipt number is required.")
    from app.finance_service import _ensure_funds, _movement

    try:
        with SessionLocal.begin() as db:
            _open_period_for_date(db, when.isoformat())
            salary = db.get(TeacherSalary, salary_id)
            account = db.get(FinancialAccount, account_id)
            if not salary or salary.status not in ("APPROVED", "PARTIALLY_PAID"):
                raise PayrollError("Approved salary and active payout account are required.")
            if not account or not account.is_active:
                raise PayrollError("An active cash or bank account is required.")
            paid = _paid_total(db, salary_id)
            if paid + value > salary.net_salary_minor:
                raise PayrollError("Salary payment exceeds the outstanding approved amount.")
            duplicate = db.scalar(select(SalaryPayment.salary_payment_id).where(
                SalaryPayment.receipt_no == receipt_no))
            if duplicate:
                raise PayrollError("This salary receipt number is already used.")
            _ensure_funds(db, account, when.isoformat(), value)
            row = SalaryPayment(
                salary_id=salary_id, account_id=account_id, receipt_no=receipt_no,
                amount_minor=value, paid_at=when.isoformat(), payment_method=method,
                status="CONFIRMED", created_at=_now(),
            )
            db.add(row)
            db.flush()
            _movement(db, account_id, when.isoformat(), "OUT", value, "SALARY_PAYMENT", row.salary_payment_id)
            new_paid = paid + value
            salary.status = "PAID" if new_paid >= salary.net_salary_minor else "PARTIALLY_PAID"
            _audit(db, "PAY_TEACHER_SALARY", "salary_payments", row.salary_payment_id, actor,
                   f"salary={salary_id}; {value} pul; receipt={receipt_no}")
            return row.salary_payment_id
    except IntegrityError as exc:
        raise PayrollError("This salary receipt number is already used.") from exc


def record_salary_payment_authorized(
    salary_id: int,
    account_id: int,
    amount,
    paid_at: str,
    method: str,
    receipt_no: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> int:
    """Authenticate administrator session/credentials, then record a salary payment."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="PAY_SALARY_DENIED", username=username, password=password
    )
    return record_salary_payment(salary_id, account_id, amount, paid_at, method, receipt_no, actor=admin.username)


def reverse_salary_payment(salary_payment_id: int, reason: str, actor: str | None = None,
                           occurred_at: str | None = None) -> int:
    """Reverse a salary payment; the original row stays, marked VOID with evidence.

    A compensating IN cash movement restores the account balance. Returns the
    reversal cash movement id.
    """
    from app.administrator_service import (
        is_session_enforcement_enabled,
        require_authenticated_session,
    )

    if is_session_enforcement_enabled():
        admin = require_authenticated_session(action="REVERSE_SALARY_PAYMENT_DENIED")
        actor = actor or admin.username
    reason = (reason or "").strip()
    if not reason:
        raise PayrollError("A documented reason is required to reverse a salary payment.")

    try:
        when = datetime.fromisoformat(occurred_at) if occurred_at else datetime.now(timezone.utc).replace(microsecond=0)
    except ValueError as exc:
        raise PayrollError("Reversal timestamp must be ISO format.") from exc
    try:
        with SessionLocal.begin() as db:
            payment = db.get(SalaryPayment, salary_payment_id)
            if not payment:
                raise PayrollError("Salary payment not found.")
            if payment.status != "CONFIRMED":
                raise PayrollError("Only a confirmed salary payment can be reversed.")
            salary = db.get(TeacherSalary, payment.salary_id)
            on = when.isoformat()
            _open_period_for_date(db, on)
            if datetime.fromisoformat(on) < datetime.fromisoformat(payment.paid_at):
                raise PayrollError("A reversal cannot be dated before the original salary payment.")
            payment.status = "VOID"
            payment.void_reason = reason
            payment.voided_at = on
            payment.voided_by = (actor or "Administrator").strip() or "Administrator"
            movement = CashMovement(
                account_id=payment.account_id, occurred_at=on, direction="IN",
                amount_minor=payment.amount_minor, source_type="SALARY_PAYMENT_REVERSAL",
                source_id=str(payment.salary_payment_id), status="CONFIRMED",
                reason=reason,
            )
            db.add(movement)
            db.flush()
            movement_id = movement.movement_id
            paid = _paid_total(db, salary.salary_id)
            if salary.status in PAID_STATUSES:
                salary.status = "APPROVED" if paid == 0 else ("PAID" if paid >= salary.net_salary_minor else "PARTIALLY_PAID")
            _audit(db, "REVERSE_TEACHER_SALARY_PAYMENT", "salary_payments", salary_payment_id, actor,
                   f"salary={salary.salary_id}; {payment.amount_minor} pul; {reason}")
            return movement_id
    except IntegrityError as exc:
        raise PayrollError("This salary payment was already reversed.") from exc


def salary_payment_summary(period_id: int | None = None, teacher_id: int | None = None) -> dict[str, int]:
    with SessionLocal() as db:
        stmt = (select(TeacherSalary.status, func.coalesce(func.sum(TeacherSalary.net_salary_minor), 0),
                       func.count())
                .group_by(TeacherSalary.status))
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            stmt = stmt.where(TeacherSalary.teacher_id == teacher_id)
        result = {status: {"net_minor": 0, "count": 0} for status in SALARY_STATUSES}
        for status, net, count in db.execute(stmt).all():
            result[status] = {"net_minor": int(net or 0), "count": int(count)}
        paid_stmt = (select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0))
                     .join(TeacherSalary, TeacherSalary.salary_id == SalaryPayment.salary_id)
                     .where(SalaryPayment.status == "CONFIRMED"))
        if period_id is not None:
            paid_stmt = paid_stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            paid_stmt = paid_stmt.where(TeacherSalary.teacher_id == teacher_id)
        result["PAID_TOTAL_MINOR"] = int(db.scalar(paid_stmt) or 0)
        result["NET_TOTAL_MINOR"] = sum(v["net_minor"] for k, v in result.items() if k in PAID_STATUSES)
        result["OUTSTANDING_MINOR"] = max(0, result["NET_TOTAL_MINOR"] - result["PAID_TOTAL_MINOR"])
        return result


def reverse_salary_payment_authorized(
    salary_payment_id: int,
    reason: str,
    *,
    occurred_at: str | None = None,
    username: str | None = None,
    password: str | None = None,
) -> int:
    """Authenticate administrator session/credentials, then reverse a confirmed salary payment."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="REVERSE_SALARY_PAYMENT_DENIED", username=username, password=password
    )
    return reverse_salary_payment(
        salary_payment_id, reason, actor=admin.username, occurred_at=occurred_at
    )


def salary_receipt(salary_payment_id: int) -> dict:
    """Build a verifiable teacher salary payment receipt with full calculation breakdown."""
    with SessionLocal() as db:
        payment = db.get(SalaryPayment, salary_payment_id)
        if not payment:
            raise PayrollError("Salary payment not found.")
        salary = db.get(TeacherSalary, payment.salary_id)
        teacher = db.get(Teacher, salary.teacher_id)
        period = db.get(FinancialPeriod, salary.period_id)
        account = db.get(FinancialAccount, payment.account_id)
        lines = list(db.scalars(select(TeacherSalaryLine).where(
            TeacherSalaryLine.salary_id == salary.salary_id
        ).order_by(TeacherSalaryLine.line_id)).all())
        received_base = sum(ln.commission_base_minor for ln in lines if ln.line_type == "FEE_RECEIVED")
        refund_base = sum(ln.commission_base_minor for ln in lines if ln.line_type == "REFUND_ADJUSTMENT")
        paid_total = _paid_total(db, salary.salary_id)
        full_name = " ".join(p for p in (teacher.first_name, teacher.last_name) if p) if teacher else ""
        return {
            "receipt_no": payment.receipt_no,
            "payment_status": payment.status,
            "payment_amount_minor": payment.amount_minor,
            "payment_method": payment.payment_method,
            "paid_at": payment.paid_at,
            "account_name": account.account_name if account else "",
            "teacher_code": teacher.teacher_code if teacher else "",
            "teacher_name": full_name,
            "period_label": f"{period.period_start} .. {period.period_end}" if period else f"#{salary.period_id}",
            "fee_received_base_minor": received_base,
            "refund_base_minor": refund_base,
            "commission_basis_points": salary.commission_basis_points,
            "gross_commission_minor": salary.gross_commission_minor,
            "refund_deduction_minor": getattr(salary, "refund_deduction_minor", 0) or 0,
            "adjustment_minor": salary.adjustment_minor,
            "fine_minor": salary.fine_minor,
            "net_salary_minor": salary.net_salary_minor,
            "total_paid_minor": paid_total,
            "outstanding_minor": max(0, salary.net_salary_minor - paid_total),
            "salary_status": salary.status,
            "approved_at": salary.approved_at or "",
            "line_count": len(lines),
            "void_reason": payment.void_reason or "",
        }


def format_salary_receipt_html(receipt: dict) -> str:
    """Render an escaped HTML salary payment receipt ready for QTextDocument / PDF / Print."""
    from html import escape

    def _fmt(minor: int) -> str:
        return f"{minor / 100:,.2f} AFN"

    rows = [
        ("Receipt No", receipt["receipt_no"]),
        ("Status", receipt["payment_status"]),
        ("Teacher", f"{receipt['teacher_code']} — {receipt['teacher_name']}"),
        ("Payroll Period", receipt["period_label"]),
        ("Eligible Received Fee Base", _fmt(receipt["fee_received_base_minor"])),
        ("Refunded Fee Base", _fmt(receipt["refund_base_minor"])),
        ("Gross Commission", _fmt(receipt["gross_commission_minor"])),
        ("Refund Commission Deduction", _fmt(receipt["refund_deduction_minor"])),
        ("Approved Adjustments", _fmt(receipt["adjustment_minor"])),
        ("Net Salary", _fmt(receipt["net_salary_minor"])),
        ("This Payment Amount", f"{_fmt(receipt['payment_amount_minor'])} ({receipt['payment_method']})"),
        ("Account", receipt["account_name"]),
        ("Paid At", receipt["paid_at"][:19]),
        ("Total Paid on Salary", _fmt(receipt["total_paid_minor"])),
        ("Remaining Balance", _fmt(receipt["outstanding_minor"])),
    ]
    if receipt.get("void_reason"):
        rows.append(("Void / Reversal Reason", receipt["void_reason"]))
    body = "".join(
        f"<tr><th align='left'>{escape(label)}</th><td>{escape(str(value))}</td></tr>"
        for label, value in rows
    )
    return (
        "<h2>Adeeb Management System — Teacher Salary Receipt</h2>"
        f"<p>Formula: Net Salary = max(0, Fee Commission - Refund Deduction) - Fine + Approved Adjustments "
        f"({receipt['line_count']} traceable line(s)).</p>"
        f"<table border='1' cellspacing='0' cellpadding='6' width='100%'>{body}</table>"
    )
