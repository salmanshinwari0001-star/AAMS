"""Fee assignment, monthly billing, payment, adjustment, credit allocation and balance operations."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html import escape
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app import calendar_utils
from app.database import SessionLocal
from app.fee_models import (
    AcademicYear,
    FeeAdjustment,
    FeeComponent,
    FeePlan,
    FeePlanFamily,
    MonthlyFeeCharge,
    Payment,
    PaymentAllocation,
    StudentFeeAssignment,
)
from app.finance_models import CashMovement, FinancialAccount, FinancialPeriod, Refund
from app.models import AuditLog, Enrollment, Student

ADJUSTMENT_TYPES = ("DISCOUNT", "WAIVER", "SCHOLARSHIP", "CORRECTION")
PAYMENT_METHODS = ("CASH", "BANK", "MOBILE", "OTHER")


def _audit(
    db,
    action: str,
    entity_type: str,
    entity_id: int | None,
    description: str,
    *,
    student_id: int | None = None,
    actor: str | None = None,
    reason: str | None = None,
    result: str = "SUCCESS",
) -> None:
    from app.administrator_service import current_session

    sess = current_session()
    resolved_actor = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    db.add(AuditLog(
        student_id=student_id,
        action=action,
        changed_fields=json.dumps({"entity": entity_type, "id": entity_id, "detail": description}, ensure_ascii=False),
        action_date=_now().isoformat(),
        actor=resolved_actor,
        administrator_id=sess.admin_id if sess else None,
        action_type=action,
        entity_type=entity_type,
        entity_id=entity_id,
        description=description,
        reason=(reason or "").strip() or None,
        result=result,
        source_module="fee_service",
    ))


def _check_open_period(db, when: str) -> None:
    """Reject fee mutations dated inside a REVIEW, APPROVED, or CLOSED period."""
    day = when[:10]
    period = db.scalar(select(FinancialPeriod).where(
        FinancialPeriod.period_start <= day, FinancialPeriod.period_end >= day
    ))
    if period and period.status in {"REVIEW", "APPROVED", "CLOSED"}:
        raise FeeError(
            f"Financial period {period.period_start}..{period.period_end} is {period.status}; "
            "ordinary fee changes are frozen."
        )


class FeeError(ValueError): pass

def money(value, *, allow_zero=True):
    try:
        raw=Decimal(str(value))
        amount=raw.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError): raise FeeError("Enter a valid amount.")
    if not amount.is_finite() or raw != amount or amount > Decimal("9999999999.99"):
        raise FeeError("Amount must have at most two decimal places and fit NUMERIC(12,2).")
    if amount < 0 or (not allow_zero and amount == 0): raise FeeError("Amount must be positive.")
    return amount

def _now(): return datetime.now().astimezone().replace(tzinfo=None, microsecond=0)

def create_academic_year(name, start_date, end_date, activate=False):
    name=(name or "").strip()
    if not name or len(name)>30 or not isinstance(start_date,date) or not isinstance(end_date,date) or end_date <= start_date: raise FeeError("Provide a name (up to 30 characters) and a valid date range.")
    with SessionLocal.begin() as db:
        if activate: db.query(AcademicYear).update({AcademicYear.is_active:False})
        row=AcademicYear(name=name,start_date=start_date,end_date=end_date,months_count=10,is_active=activate,created_at=_now())
        db.add(row); db.flush(); return row.id

def create_fee_plan(academic_year_id,name,grade_or_program=None,currency_code="AFN"):
    with SessionLocal.begin() as db:
        academic_year=db.get(AcademicYear,academic_year_id)
        if academic_year is None: raise FeeError("Academic year not found.")
        name=(name or "").strip(); currency=(currency_code or "").strip().upper()
        if not name or len(name)>100: raise FeeError("Plan name is required (maximum 100 characters).")
        if len(currency)!=3 or not currency.isalpha() or not currency.isascii(): raise FeeError("Currency must be a three-letter code, e.g. AFN.")
        family=FeePlanFamily(family_code=f"FAM-{uuid4().hex[:16].upper()}",family_name=name,is_active=True,created_at=_now())
        db.add(family); db.flush()
        row=FeePlan(family_id=family.family_id,version_no=1,effective_from=academic_year.start_date,effective_to=academic_year.end_date,approved_by="Administrator",academic_year_id=academic_year_id,name=name,grade_or_program=(grade_or_program or "").strip() or None,currency_code=currency,is_active=True,created_at=_now())
        db.add(row); db.flush(); return row.id

def create_fee_plan_version(fee_plan_id, effective_from, component_amounts=None, approved_by=None, academic_year_id=None):
    """Clone a plan as a new dated version; never edit the previous version in place."""
    try: effective=date.fromisoformat(effective_from) if isinstance(effective_from,str) else effective_from
    except ValueError as exc: raise FeeError("Effective date must use YYYY-MM-DD.") from exc
    if not isinstance(effective,date) or effective.day!=1 or not (approved_by or "").strip():
        raise FeeError("Fee version must start on the first of a month and have an approver.")
    component_amounts=component_amounts or {}
    with SessionLocal.begin() as db:
        old=db.get(FeePlan,fee_plan_id)
        if not old or not old.family_id: raise FeeError("Versioned fee plan not found.")
        if old.effective_from and effective<=old.effective_from: raise FeeError("New version must start after the selected version began.")
        newer=db.scalar(select(FeePlan.id).where(FeePlan.family_id==old.family_id,FeePlan.effective_from>=effective))
        if newer: raise FeeError("A later fee version already exists; versions cannot overlap or be reordered silently.")
        target_year_id=academic_year_id or old.academic_year_id
        year=db.get(AcademicYear,target_year_id)
        if not year or effective<year.start_date or effective>year.end_date: raise FeeError("Effective date must fall within the selected Academic Year.")
        components=db.scalars(select(FeeComponent).where(FeeComponent.fee_plan_id==old.id,FeeComponent.is_active.is_(True))).all()
        if not components: raise FeeError("Add fee components to the original plan before creating a version.")
        prior_end=effective-date.resolution
        old.effective_to=prior_end
        new=FeePlan(family_id=old.family_id,version_no=old.version_no+1,effective_from=effective,effective_to=year.end_date,
            approved_by=approved_by.strip(),academic_year_id=target_year_id,name=old.name,
            grade_or_program=old.grade_or_program,currency_code=old.currency_code,is_active=True,created_at=_now())
        db.add(new); db.flush()
        for component in components:
            amount=money(component_amounts.get(component.name,component.amount))
            db.add(FeeComponent(fee_plan_id=new.id,name=component.name,amount=amount,
                billing_frequency=component.billing_frequency,is_required=component.is_required,is_active=True))
        db.flush(); return new.id


def add_fee_component(fee_plan_id,name,amount,billing_frequency="MONTHLY",is_required=True):
    amount=money(amount); freq=billing_frequency.upper()
    if freq not in {"MONTHLY","ONE_TIME"}: raise FeeError("Frequency must be MONTHLY or ONE_TIME.")
    name=(name or "").strip()
    if not name or len(name)>80: raise FeeError("Component name is required (maximum 80 characters).")
    with SessionLocal.begin() as db:
        if db.get(FeePlan,fee_plan_id) is None: raise FeeError("Fee plan not found.")
        from app.academic_models import OfferingFeePlan
        if db.scalar(select(OfferingFeePlan.offering_id).where(OfferingFeePlan.fee_plan_id==fee_plan_id)):
            raise FeeError("A fee plan already assigned to an Offering is immutable; create a new fee version.")
        if db.scalar(select(StudentFeeAssignment.id).where(StudentFeeAssignment.fee_plan_id==fee_plan_id)):
            raise FeeError("A fee plan already used by an Enrollment is immutable; create a new fee version.")
        row=FeeComponent(fee_plan_id=fee_plan_id,name=name,amount=amount,billing_frequency=freq,is_required=bool(is_required),is_active=True)
        db.add(row); db.flush(); return row.id

def assign_plan(student_id,fee_plan_id,start_month=1,end_month=10,monthly_amount_override=None,enrollment_id=None):
    if not 1<=start_month<=12 or not 1<=end_month<=12 or start_month>end_month: raise FeeError("Invalid billing month range.")
    override=money(monthly_amount_override) if monthly_amount_override is not None else None
    with SessionLocal.begin() as db:
        student=db.get(Student,student_id); plan=db.get(FeePlan,fee_plan_id)
        if not student or student.status!="Active": raise FeeError("Active student not found.")
        if not plan or not plan.is_active: raise FeeError("Active fee plan not found.")
        if enrollment_id is not None:
            enrollment=db.get(Enrollment,enrollment_id)
            if not enrollment or enrollment.student_id != student_id or enrollment.enrollment_status != "Active":
                raise FeeError("Choose an active enrollment belonging to this student.")
            duplicate=db.scalar(select(StudentFeeAssignment.id).where(StudentFeeAssignment.enrollment_id==enrollment_id,StudentFeeAssignment.academic_year_id==plan.academic_year_id,StudentFeeAssignment.is_active.is_(True)))
        else:
            duplicate=db.scalar(select(StudentFeeAssignment.id).where(StudentFeeAssignment.student_id==student_id,StudentFeeAssignment.academic_year_id==plan.academic_year_id,StudentFeeAssignment.is_active.is_(True),StudentFeeAssignment.enrollment_id.is_(None)))
        if duplicate: raise FeeError("An active fee assignment already exists for this enrollment and academic year.")
        row=StudentFeeAssignment(student_id=student_id,enrollment_id=enrollment_id,fee_plan_id=fee_plan_id,academic_year_id=plan.academic_year_id,monthly_amount_override=override,start_month=start_month,end_month=end_month,assigned_at=_now(),is_active=True)
        db.add(row); db.flush(); return row.id

def generate_monthly_charges(assignment_id,billing_year,due_day=10):
    """Idempotently issue frozen charges from the fee version effective in each month."""
    if not 1<=due_day<=28: raise FeeError("Due day must be between 1 and 28.")
    count=0
    with SessionLocal.begin() as db:
        assignment=db.get(StudentFeeAssignment,assignment_id)
        if not assignment or not assignment.is_active: raise FeeError("Active fee assignment not found.")
        if assignment.billing_start_date:
            begin=max(assignment.billing_start_date,date(billing_year,1,1))
            finish=min(assignment.billing_end_date or date(billing_year,12,31),date(billing_year,12,31))
            if finish<begin:return 0
            months=[]; cursor=date(begin.year,begin.month,1)
            while cursor<=finish:
                months.append(cursor.month)
                cursor=date(cursor.year+1,1,1) if cursor.month==12 else date(cursor.year,cursor.month+1,1)
        else:
            months=list(range(assignment.start_month,assignment.end_month+1))
            begin=date(billing_year,assignment.start_month,1)
        for month in months:
            month_start=date(billing_year,month,1)
            plan_id=assignment.fee_plan_id
            academic_year_id=assignment.academic_year_id
            if assignment.enrollment_id:
                from app.academic_models import OfferingFeePlan
                from app.models import Enrollment
                enrollment=db.get(Enrollment,assignment.enrollment_id)
                if enrollment and enrollment.class_id:
                    effective=db.scalar(select(OfferingFeePlan).where(
                        OfferingFeePlan.offering_id==enrollment.class_id,
                        OfferingFeePlan.valid_from<=month_start.isoformat(),
                        (OfferingFeePlan.valid_to.is_(None))|(OfferingFeePlan.valid_to>=month_start.isoformat())))
                    if effective: plan_id=effective.fee_plan_id
            plan=db.get(FeePlan,plan_id)
            if plan: academic_year_id=plan.academic_year_id
            components=db.scalars(select(FeeComponent).where(FeeComponent.fee_plan_id==plan_id,FeeComponent.is_active.is_(True))).all()
            monthly=[c for c in components if c.billing_frequency=="MONTHLY"]
            if assignment.monthly_amount_override is not None and len(monthly)!=1:
                raise FeeError("A monthly override requires exactly one active monthly component in each fee version.")
            for component in components:
                if component.billing_frequency=="ONE_TIME":
                    if assignment.billing_start_date:
                        if (billing_year,month)!=(assignment.billing_start_date.year,assignment.billing_start_date.month): continue
                    elif month!=assignment.start_month: continue
                exists=db.scalar(select(MonthlyFeeCharge.id).where(
                    MonthlyFeeCharge.student_fee_assignment_id==assignment_id,
                    MonthlyFeeCharge.fee_component_id==component.id,
                    MonthlyFeeCharge.billing_year==billing_year,MonthlyFeeCharge.billing_month==month))
                if exists: continue
                amount=(assignment.monthly_amount_override if assignment.monthly_amount_override is not None else component.amount) if component.billing_frequency=="MONTHLY" else component.amount
                db.add(MonthlyFeeCharge(student_fee_assignment_id=assignment_id,fee_component_id=component.id,
                    academic_year_id=academic_year_id,billing_year=billing_year,billing_month=month,
                    due_date=date(billing_year,month,due_day),amount_due=amount,created_at=_now())); count+=1
        db.flush()
    return count

def _charge_balance(db,charge_id):
    charge=db.get(MonthlyFeeCharge,charge_id)
    if not charge: raise FeeError(f"Charge {charge_id} not found.")
    adjusted=db.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount),0)).where(FeeAdjustment.monthly_fee_charge_id==charge_id)) or 0
    paid=db.scalar(select(func.coalesce(func.sum(PaymentAllocation.allocated_amount),0)).join(Payment,Payment.id==PaymentAllocation.payment_id).where(PaymentAllocation.monthly_fee_charge_id==charge_id,Payment.is_void.is_(False))) or 0
    return charge, max(Decimal(0),Decimal(charge.amount_due)-Decimal(adjusted)-Decimal(paid))

def record_payment(
    student_id,
    amount,
    allocations,
    payment_method="CASH",
    reference_no=None,
    received_by=None,
    notes=None,
    *,
    account_id: int | None = None,
    allow_unallocated: bool = False,
    paid_at: datetime | str | None = None,
):
    amount = money(amount, allow_zero=False)
    method = payment_method.upper()
    if method not in PAYMENT_METHODS:
        raise FeeError("Invalid payment method.")
    if not allocations and not allow_unallocated:
        raise FeeError("Allocate payment to at least one charge.")
    normalized = {int(cid): money(v, allow_zero=False) for cid, v in (allocations or {}).items()}
    if sum(normalized.values(), Decimal(0)) > amount:
        raise FeeError("Allocations exceed received amount.")
    ref_clean = (reference_no or "").strip() or None
    if paid_at is None:
        paid_dt = _now()
    elif isinstance(paid_at, datetime):
        paid_dt = paid_at.replace(tzinfo=None, microsecond=0)
    else:
        try:
            paid_dt = datetime.fromisoformat(str(paid_at)).replace(tzinfo=None, microsecond=0)
        except ValueError as exc:
            raise FeeError("Payment timestamp must use ISO format.") from exc
    receipt = "AMS-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
    try:
        with SessionLocal.begin() as db:
            _check_open_period(db, paid_dt.isoformat())
            student = db.get(Student, student_id)
            if not student:
                raise FeeError("Student not found.")
            if ref_clean is not None:
                dup = db.scalar(select(Payment.id).where(
                    Payment.payment_method == method,
                    func.lower(func.trim(Payment.reference_no)) == ref_clean.lower(),
                    Payment.is_void.is_(False),
                ))
                if dup:
                    raise FeeError(f"Duplicate {method} reference number '{ref_clean}'.")
            if account_id is not None:
                account = db.get(FinancialAccount, account_id)
                if not account or not account.is_active:
                    raise FeeError("Choose an active cash or bank account.")
            for charge_id, alloc in normalized.items():
                charge, balance = _charge_balance(db, charge_id)
                assignment = db.get(StudentFeeAssignment, charge.student_fee_assignment_id)
                if assignment.student_id != student_id:
                    raise FeeError("A charge belongs to a different student.")
                if alloc > balance:
                    raise FeeError(f"Allocation exceeds charge {charge_id} balance ({balance}).")
            payment = Payment(
                receipt_no=receipt,
                student_id=student_id,
                account_id=account_id,
                paid_at=paid_dt,
                amount_received=amount,
                payment_method=method,
                reference_no=ref_clean,
                received_by=(received_by or "").strip() or None,
                notes=(notes or "").strip() or None,
                is_void=False,
            )
            db.add(payment)
            db.flush()
            for charge_id, alloc in normalized.items():
                db.add(PaymentAllocation(
                    payment_id=payment.id,
                    monthly_fee_charge_id=charge_id,
                    allocated_amount=alloc,
                    created_at=paid_dt,
                ))
            if account_id is not None:
                scaled = int((amount * 100).to_integral_exact())
                db.add(CashMovement(
                    account_id=account_id,
                    occurred_at=paid_dt.isoformat(),
                    direction="IN",
                    amount_minor=scaled,
                    source_type="PAYMENT",
                    source_id=str(payment.id),
                    status="CONFIRMED",
                    reason=f"Fee receipt {receipt} ({method})",
                ))
            unalloc = amount - sum(normalized.values(), Decimal(0))
            _audit(
                db,
                "FEE_PAYMENT",
                "payments",
                payment.id,
                f"receipt={receipt}; amount={amount}; method={method}; unallocated={unalloc}",
                student_id=student_id,
                actor=received_by,
            )
            db.flush()
            return payment.id, receipt
    except IntegrityError as exc:
        raise FeeError("Duplicate receipt or transaction reference number.") from exc


def allocate_payment_credit(payment_id: int, allocations: dict[int, object], actor: str | None = None) -> Decimal:
    """Apply unallocated credit from an existing non-void payment onto open charges."""
    if not allocations:
        raise FeeError("Specify at least one charge allocation.")
    normalized = {int(cid): money(v, allow_zero=False) for cid, v in allocations.items()}
    total_to_apply = sum(normalized.values(), Decimal(0))
    now_dt = _now()
    with SessionLocal.begin() as db:
        payment = db.get(Payment, payment_id)
        if not payment or payment.is_void:
            raise FeeError("Confirmed, non-void payment not found.")
        _check_open_period(db, payment.paid_at.isoformat())
        _check_open_period(db, now_dt.isoformat())
        already_allocated = Decimal(db.scalar(
            select(func.coalesce(func.sum(PaymentAllocation.allocated_amount), 0))
            .where(PaymentAllocation.payment_id == payment_id)
        ) or 0)
        available = max(Decimal(0), Decimal(payment.amount_received) - already_allocated)
        if total_to_apply > available:
            raise FeeError(f"Requested allocation ({total_to_apply}) exceeds available credit ({available}).")
        for charge_id, alloc in normalized.items():
            charge, balance = _charge_balance(db, charge_id)
            assignment = db.get(StudentFeeAssignment, charge.student_fee_assignment_id)
            if assignment.student_id != payment.student_id:
                raise FeeError("A charge belongs to a different student.")
            dup = db.scalar(select(PaymentAllocation.id).where(
                PaymentAllocation.payment_id == payment_id,
                PaymentAllocation.monthly_fee_charge_id == charge_id,
            ))
            if dup:
                raise FeeError(f"Payment {payment.receipt_no} already has an allocation on charge {charge_id}.")
            if alloc > balance:
                raise FeeError(f"Allocation exceeds charge {charge_id} balance ({balance}).")
            db.add(PaymentAllocation(
                payment_id=payment_id,
                monthly_fee_charge_id=charge_id,
                allocated_amount=alloc,
                created_at=now_dt,
            ))
        _audit(
            db,
            "FEE_ALLOCATE_CREDIT",
            "payments",
            payment_id,
            f"receipt={payment.receipt_no}; applied={total_to_apply}",
            student_id=payment.student_id,
            actor=actor,
        )
        return available - total_to_apply


def add_adjustment(assignment_id, amount, reason, adjustment_type="DISCOUNT", charge_id=None, approved_by=None):
    amount = money(amount)
    kind = adjustment_type.upper()
    if kind not in ADJUSTMENT_TYPES:
        raise FeeError(f"Invalid adjustment type; expected one of {', '.join(ADJUSTMENT_TYPES)}.")
    if not (reason or "").strip() or not approved_by:
        raise FeeError("Reason and approver are required.")
    if charge_id is None:
        raise FeeError("Adjustments must target a specific monthly charge in this release.")
    now_dt = _now()
    with SessionLocal.begin() as db:
        assignment = db.get(StudentFeeAssignment, assignment_id)
        if not assignment:
            raise FeeError("Fee assignment not found.")
        charge, balance = _charge_balance(db, charge_id)
        if charge.student_fee_assignment_id != assignment_id:
            raise FeeError("Charge does not belong to this assignment.")
        _check_open_period(db, charge.due_date.isoformat())
        _check_open_period(db, now_dt.isoformat())
        if amount > balance:
            raise FeeError("Adjustment exceeds remaining balance.")
        row = FeeAdjustment(
            student_fee_assignment_id=assignment_id,
            monthly_fee_charge_id=charge_id,
            adjustment_type=kind,
            amount=amount,
            reason=reason.strip(),
            approved_by=str(approved_by),
            created_at=now_dt,
        )
        db.add(row)
        db.flush()
        _audit(
            db,
            "FEE_ADJUSTMENT",
            "fee_adjustments",
            row.id,
            f"type={kind}; amount={amount}; charge={charge_id}; approver={approved_by}",
            student_id=assignment.student_id,
            actor=str(approved_by),
            reason=reason.strip(),
        )
        return row.id

def charge_status(charge_id):
    with SessionLocal() as db:
        charge,balance=_charge_balance(db,charge_id)
        discount=Decimal(db.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount),0)).where(FeeAdjustment.monthly_fee_charge_id==charge_id)) or 0)
        paid=Decimal(db.scalar(select(func.coalesce(func.sum(PaymentAllocation.allocated_amount),0)).join(Payment).where(PaymentAllocation.monthly_fee_charge_id==charge_id,Payment.is_void.is_(False))) or 0)
        net=max(Decimal(0),Decimal(charge.amount_due)-discount)
        status="Waived" if net==0 and discount>0 else "Paid" if balance==0 else "Partial" if paid>0 else "Overdue" if charge.due_date<date.today() else "Unpaid"
        return {"status":status,"amount_due":Decimal(charge.amount_due),"discount":discount,"net_due":net,"paid":paid,"balance":balance}

def student_balance_summary(student_id,year_id=None,month=None):
    with SessionLocal() as db:
        stmt=select(MonthlyFeeCharge).join(StudentFeeAssignment,StudentFeeAssignment.id==MonthlyFeeCharge.student_fee_assignment_id).where(StudentFeeAssignment.student_id==student_id)
        if year_id: stmt=stmt.where(MonthlyFeeCharge.academic_year_id==year_id)
        if month: stmt=stmt.where(MonthlyFeeCharge.billing_month==month)
        charges=db.scalars(stmt).all(); total=Decimal(0); discount=Decimal(0); paid=Decimal(0)
        for charge in charges:
            total+=Decimal(charge.amount_due)
            discount+=Decimal(db.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount),0)).where(FeeAdjustment.monthly_fee_charge_id==charge.id)) or 0)
            paid+=Decimal(db.scalar(select(func.coalesce(func.sum(PaymentAllocation.allocated_amount),0)).join(Payment).where(PaymentAllocation.monthly_fee_charge_id==charge.id,Payment.is_void.is_(False))) or 0)
        net=max(Decimal(0),total-discount)
        return {"charges":total,"discounts":discount,"net_due":net,"paid":paid,"balance":net-paid}

def void_payment(payment_id, actor="", reason="Voided receipt"):
    from app.administrator_service import (
        is_session_enforcement_enabled,
        require_authenticated_session,
    )

    if is_session_enforcement_enabled():
        admin = require_authenticated_session(action="VOID_FEE_PAYMENT_DENIED")
        actor = admin.username
    cleaned_reason = (reason or "").strip() or "Voided receipt"
    with SessionLocal.begin() as db:
        payment = db.get(Payment, payment_id)
        if not payment:
            raise FeeError("Payment not found.")
        if payment.is_void:
            return
        _check_open_period(db, payment.paid_at.isoformat())
        refund_exists = db.scalar(select(Refund.refund_id).where(
            Refund.payment_id == payment_id,
            Refund.status.in_(("APPROVED", "PAID")),
        ))
        if refund_exists:
            raise FeeError("Cannot void a payment that already has an approved or paid refund; post a documented correction instead.")
        payment.is_void = True
        movements = db.scalars(select(CashMovement).where(
            CashMovement.source_type == "PAYMENT",
            CashMovement.source_id == str(payment_id),
            CashMovement.status == "CONFIRMED",
        )).all()
        for movement in movements:
            movement.status = "VOID"
            movement.reason = cleaned_reason
        _audit(
            db,
            "FEE_VOID",
            "payments",
            payment_id,
            f"receipt={payment.receipt_no}; voided_movements={len(movements)}",
            student_id=payment.student_id,
            actor=actor,
            reason=cleaned_reason,
        )


def void_payment_authorized(
    payment_id: int,
    reason: str,
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Authenticate administrator session/credentials, then void a fee receipt."""
    from app.administrator_service import require_authenticated_session

    admin = require_authenticated_session(
        action="VOID_FEE_PAYMENT_DENIED", username=username, password=password
    )
    void_payment(payment_id, actor=admin.username, reason=reason)


def student_unapplied_credit(student_id):
    """Return receipt value not yet allocated; it is a credit, not a settled fee."""
    with SessionLocal() as db:
        payments = db.scalars(select(Payment).where(Payment.student_id == student_id, Payment.is_void.is_(False))).all()
        if not payments:
            return Decimal(0)
        pids = [p.id for p in payments]
        alloc_map = {
            pid: Decimal(total or 0)
            for pid, total in db.execute(
                select(PaymentAllocation.payment_id, func.coalesce(func.sum(PaymentAllocation.allocated_amount), 0))
                .where(PaymentAllocation.payment_id.in_(pids))
                .group_by(PaymentAllocation.payment_id)
            ).all()
        }
        return sum(
            (max(Decimal(0), Decimal(p.amount_received) - alloc_map.get(p.id, Decimal(0))) for p in payments),
            Decimal(0),
        )


def list_student_payments(
    student_id: int | None = None,
    *,
    payment_method: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_void: bool = True,
) -> list[dict]:
    """List fee payments with exact allocated, unallocated credit and refund status."""
    with SessionLocal() as db:
        stmt = (
            select(Payment, Student, FinancialAccount)
            .join(Student, Student.student_id == Payment.student_id)
            .outerjoin(FinancialAccount, FinancialAccount.account_id == Payment.account_id)
        )
        if student_id is not None:
            stmt = stmt.where(Payment.student_id == student_id)
        if payment_method:
            stmt = stmt.where(Payment.payment_method == payment_method.upper())
        if start_date:
            stmt = stmt.where(Payment.paid_at >= start_date)
        if end_date:
            stmt = stmt.where(Payment.paid_at <= end_date + "T23:59:59.999999")
        if not include_void:
            stmt = stmt.where(Payment.is_void.is_(False))
        rows = db.execute(stmt.order_by(Payment.paid_at.desc(), Payment.id.desc())).all()
        if not rows:
            return []
        pids = [p.id for p, _s, _a in rows]
        alloc_map = {
            pid: Decimal(total or 0)
            for pid, total in db.execute(
                select(PaymentAllocation.payment_id, func.coalesce(func.sum(PaymentAllocation.allocated_amount), 0))
                .where(PaymentAllocation.payment_id.in_(pids))
                .group_by(PaymentAllocation.payment_id)
            ).all()
        }
        refund_map = {
            pid: Decimal(total or 0) / Decimal(100)
            for pid, total in db.execute(
                select(Refund.payment_id, func.coalesce(func.sum(Refund.amount_minor), 0))
                .where(Refund.payment_id.in_(pids), Refund.status.in_(("APPROVED", "PAID")))
                .group_by(Refund.payment_id)
            ).all()
        }
        linked = set(db.scalars(
            select(CashMovement.source_id).where(
                CashMovement.source_type == "PAYMENT",
                CashMovement.status == "CONFIRMED",
                CashMovement.source_id.in_([str(pid) for pid in pids]),
            )
        ).all())
        results = []
        for payment, student, account in rows:
            amt = Decimal(payment.amount_received)
            alloc = alloc_map.get(payment.id, Decimal(0))
            unalloc = Decimal(0) if payment.is_void else max(Decimal(0), amt - alloc)
            if payment.is_void:
                state = "VOID"
            elif alloc == 0:
                state = "UNALLOCATED"
            elif alloc < amt:
                state = "PARTIAL"
            else:
                state = "ALLOCATED"
            results.append({
                "payment": payment,
                "student": student,
                "account": account,
                "amount": amt,
                "allocated": alloc,
                "unallocated": unalloc,
                "refunded": refund_map.get(payment.id, Decimal(0)),
                "allocation_status": state,
                "reconciled": str(payment.id) in linked,
                "solar_hijri_date": calendar_utils.format_solar_hijri(payment.paid_at),
            })
        return results


def payment_receipt(payment_id: int) -> dict:
    """Build a verifiable student fee payment receipt dictionary."""
    with SessionLocal() as db:
        payment = db.get(Payment, payment_id)
        if not payment:
            raise FeeError("Payment not found.")
        student = db.get(Student, payment.student_id)
        account = db.get(FinancialAccount, payment.account_id) if payment.account_id else None
        alloc_rows = db.execute(
            select(PaymentAllocation, MonthlyFeeCharge, FeeComponent)
            .join(MonthlyFeeCharge, MonthlyFeeCharge.id == PaymentAllocation.monthly_fee_charge_id)
            .join(FeeComponent, FeeComponent.id == MonthlyFeeCharge.fee_component_id)
            .where(PaymentAllocation.payment_id == payment_id)
            .order_by(PaymentAllocation.id)
        ).all()
        items = [
            {
                "charge_id": ch.id,
                "component": comp.name,
                "period": f"{ch.billing_year:04d}-{ch.billing_month:02d}",
                "allocated": Decimal(alloc.allocated_amount),
            }
            for alloc, ch, comp in alloc_rows
        ]
        allocated_total = sum((item["allocated"] for item in items), Decimal(0))
        amount = Decimal(payment.amount_received)
        full_name = " ".join(p for p in (student.first_name, student.last_name) if p) if student else ""
        return {
            "receipt_no": payment.receipt_no,
            "is_void": bool(payment.is_void),
            "student_code": student.student_code if student else "",
            "student_name": full_name,
            "father_name": student.father_name if student else "",
            "paid_at": payment.paid_at.isoformat(sep=" "),
            "solar_hijri_date": calendar_utils.format_solar_hijri(payment.paid_at, with_month_name=True),
            "payment_method": payment.payment_method,
            "reference_no": payment.reference_no or "",
            "account_name": account.account_name if account else "Unreconciled",
            "received_by": payment.received_by or "",
            "amount_received": amount,
            "allocated_total": allocated_total,
            "unallocated_credit": Decimal(0) if payment.is_void else max(Decimal(0), amount - allocated_total),
            "items": items,
            "notes": payment.notes or "",
        }


def format_payment_receipt_html(receipt: dict) -> str:
    """Format an XSS-safe printable HTML fee receipt with dual Gregorian / Solar Hijri dates."""
    rows_html = "".join(
        f"<tr><td>{escape(it['component'])}</td><td>{escape(it['period'])}</td>"
        f"<td style='text-align:right'>{it['allocated']:,.2f} AFN</td></tr>"
        for it in receipt["items"]
    ) or "<tr><td colspan='3'><i>Unallocated advance credit deposit</i></td></tr>"
    void_banner = "<p style='color:#b00020'><b>VOID RECEIPT</b></p>" if receipt["is_void"] else ""
    return (
        f"<h2>Student Fee Receipt — {escape(receipt['receipt_no'])}</h2>"
        f"{void_banner}"
        f"<p><b>Student:</b> {escape(receipt['student_code'])} — {escape(receipt['student_name'])}"
        f" (s/o {escape(receipt['father_name'])})<br>"
        f"<b>Date (Gregorian):</b> {escape(receipt['paid_at'])}<br>"
        f"<b>Date (Solar Hijri):</b> {escape(receipt['solar_hijri_date'])}<br>"
        f"<b>Method / Ref:</b> {escape(receipt['payment_method'])}"
        + (f" / {escape(receipt['reference_no'])}" if receipt["reference_no"] else "")
        + f"<br><b>Account:</b> {escape(receipt['account_name'])}</p>"
        "<table border='1' cellspacing='0' cellpadding='4' width='100%'>"
        "<tr><th>Component</th><th>Gregorian Month</th><th>Allocated</th></tr>"
        f"{rows_html}</table>"
        f"<p><b>Total received:</b> {receipt['amount_received']:,.2f} AFN &nbsp;|&nbsp; "
        f"<b>Allocated:</b> {receipt['allocated_total']:,.2f} AFN &nbsp;|&nbsp; "
        f"<b>Unallocated credit:</b> {receipt['unallocated_credit']:,.2f} AFN</p>"
    )


def monthly_ledger(
    academic_year_id=None,
    billing_month=None,
    status_filter=None,
    *,
    student_query: str | None = None,
    course_id: int | None = None,
    payment_method: str | None = None,
    due_from: str | None = None,
    due_to: str | None = None,
):
    """Calculated monthly report using batched aggregates; never persists derived totals."""
    with SessionLocal() as db:
        stmt = (
            select(MonthlyFeeCharge, StudentFeeAssignment, Student)
            .join(StudentFeeAssignment, StudentFeeAssignment.id == MonthlyFeeCharge.student_fee_assignment_id)
            .join(Student, Student.student_id == StudentFeeAssignment.student_id)
        )
        if academic_year_id:
            stmt = stmt.where(MonthlyFeeCharge.academic_year_id == academic_year_id)
        if billing_month:
            stmt = stmt.where(MonthlyFeeCharge.billing_month == billing_month)
        if due_from:
            stmt = stmt.where(MonthlyFeeCharge.due_date >= date.fromisoformat(due_from))
        if due_to:
            stmt = stmt.where(MonthlyFeeCharge.due_date <= date.fromisoformat(due_to))
        if student_query and student_query.strip():
            like = f"%{student_query.strip()}%"
            stmt = stmt.where(or_(
                Student.student_code.ilike(like),
                Student.first_name.ilike(like),
                Student.last_name.ilike(like),
                Student.father_name.ilike(like),
            ))
        if course_id is not None:
            from app.academic_models import ClassOffering

            stmt = stmt.join(Enrollment, Enrollment.enrollment_id == StudentFeeAssignment.enrollment_id).join(
                ClassOffering, ClassOffering.class_id == Enrollment.class_id
            ).where(ClassOffering.course_id == course_id)
        raw_rows = db.execute(
            stmt.order_by(MonthlyFeeCharge.billing_year, MonthlyFeeCharge.billing_month, Student.student_code)
        ).all()
        charge_ids = [ch.id for ch, _a, _s in raw_rows]
        adj_map: dict[int, Decimal] = {}
        paid_map: dict[int, Decimal] = {}
        methods_map: dict[int, set[str]] = {}
        if charge_ids:
            for cid, amt in db.execute(
                select(FeeAdjustment.monthly_fee_charge_id, func.coalesce(func.sum(FeeAdjustment.amount), 0))
                .where(FeeAdjustment.monthly_fee_charge_id.in_(charge_ids))
                .group_by(FeeAdjustment.monthly_fee_charge_id)
            ).all():
                adj_map[cid] = Decimal(amt or 0)
            for cid, method, amt in db.execute(
                select(
                    PaymentAllocation.monthly_fee_charge_id,
                    Payment.payment_method,
                    func.coalesce(func.sum(PaymentAllocation.allocated_amount), 0),
                )
                .join(Payment, Payment.id == PaymentAllocation.payment_id)
                .where(PaymentAllocation.monthly_fee_charge_id.in_(charge_ids), Payment.is_void.is_(False))
                .group_by(PaymentAllocation.monthly_fee_charge_id, Payment.payment_method)
            ).all():
                paid_map[cid] = paid_map.get(cid, Decimal(0)) + Decimal(amt or 0)
                methods_map.setdefault(cid, set()).add(method)
        rows = []
        totals = {
            "amount_due": Decimal(0),
            "discounts": Decimal(0),
            "paid": Decimal(0),
            "balance": Decimal(0),
        }
        status_counts = {"Paid": 0, "Partial": 0, "Overdue": 0, "Unpaid": 0, "Waived": 0}
        method_filter = payment_method.upper() if payment_method else None
        for charge, assignment, student in raw_rows:
            if method_filter and method_filter not in methods_map.get(charge.id, set()):
                continue
            discount = adj_map.get(charge.id, Decimal(0))
            paid = paid_map.get(charge.id, Decimal(0))
            due = Decimal(charge.amount_due)
            net = max(Decimal(0), due - discount)
            balance = net - paid
            status = (
                "Waived" if net == 0 and discount > 0
                else "Paid" if balance <= 0
                else "Partial" if paid > 0
                else "Overdue" if charge.due_date < date.today()
                else "Unpaid"
            )
            if status_filter and status != status_filter:
                continue
            status_counts[status] += 1
            rows.append({
                "charge_id": charge.id,
                "assignment_id": assignment.id,
                "student_id": student.student_id,
                "student_code": student.student_code,
                "name": " ".join(x for x in (student.first_name, student.last_name) if x),
                "father_name": student.father_name,
                "year": charge.billing_year,
                "month": charge.billing_month,
                "due_date": charge.due_date,
                "solar_hijri_due": calendar_utils.format_solar_hijri(charge.due_date),
                "amount_due": due,
                "discount": discount,
                "paid": paid,
                "balance": balance,
                "status": status,
                "payment_methods": sorted(methods_map.get(charge.id, set())),
            })
            totals["amount_due"] += due
            totals["discounts"] += discount
            totals["paid"] += paid
            totals["balance"] += balance
        student_ids = {r["student_id"] for r in rows}
        totals["unapplied_credit"] = sum((student_unapplied_credit(sid) for sid in student_ids), Decimal(0))
        totals["net_due"] = totals["amount_due"] - totals["discounts"]
        totals["student_count"] = len(student_ids)
        totals["status_counts"] = status_counts
        totals["formula"] = "net_due = amount_due - discounts; balance = net_due - allocated_paid"
        return {"rows": rows, "totals": totals}


def fee_dashboard_summary(academic_year_id: int | None = None) -> dict:
    """Return high-level fee dashboard metrics calculated strictly from live rows."""
    ledger = monthly_ledger(academic_year_id=academic_year_id)
    totals = ledger["totals"]
    return {
        "total_charges": totals["amount_due"],
        "total_discounts": totals["discounts"],
        "net_due": totals["net_due"],
        "total_allocated_paid": totals["paid"],
        "outstanding_balance": totals["balance"],
        "unallocated_credit": totals["unapplied_credit"],
        "student_count": totals["student_count"],
        "charge_count": len(ledger["rows"]),
        "status_counts": totals["status_counts"],
    }
