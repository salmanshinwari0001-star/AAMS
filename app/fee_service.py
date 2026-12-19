"""Fee assignment, monthly billing, payment, adjustment and balance operations."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from sqlalchemy import func, select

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
from app.models import AuditLog, Enrollment, Student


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

def record_payment(student_id, amount, allocations, payment_method="CASH", reference_no=None,
                   received_by=None, notes=None, account_id=None):
    amount=money(amount,allow_zero=False); method=payment_method.upper()
    if method not in {"CASH","BANK","MOBILE","OTHER"}: raise FeeError("Invalid payment method.")
    if not allocations: raise FeeError("Allocate payment to at least one charge.")
    normalized={int(cid):money(v,allow_zero=False) for cid,v in allocations.items()}
    if sum(normalized.values(),Decimal(0))>amount: raise FeeError("Allocations exceed received amount.")
    receipt="AMS-"+datetime.now().strftime("%Y%m%d%H%M%S%f")
    with SessionLocal.begin() as db:
        student=db.get(Student,student_id)
        if not student: raise FeeError("Student not found.")
        account = None
        if account_id is not None:
            from app.finance_models import CashMovement, FinancialAccount
            account = db.get(FinancialAccount, int(account_id))
            if not account or not account.is_active or account.currency_code != "AFN":
                raise FeeError("Choose an active AFN cash/bank account for this receipt.")
        for charge_id,alloc in normalized.items():
            charge,balance=_charge_balance(db,charge_id)
            assignment=db.get(StudentFeeAssignment,charge.student_fee_assignment_id)
            if assignment.student_id!=student_id: raise FeeError("A charge belongs to a different student.")
            if alloc>balance: raise FeeError(f"Allocation exceeds charge {charge_id} balance ({balance}).")
        paid_at = _now()
        payment=Payment(receipt_no=receipt,student_id=student_id,paid_at=paid_at,amount_received=amount,payment_method=method,reference_no=reference_no,received_by=received_by,notes=notes,is_void=False)
        db.add(payment); db.flush()
        for charge_id,alloc in normalized.items(): db.add(PaymentAllocation(payment_id=payment.id,monthly_fee_charge_id=charge_id,allocated_amount=alloc,created_at=paid_at))
        if account is not None:
            from app.finance_service import _check_open_period
            _check_open_period(db, paid_at.isoformat())
            db.add(CashMovement(account_id=account.account_id, occurred_at=paid_at.isoformat(), direction="IN",
                amount_minor=int((amount * 100).quantize(Decimal(1))), source_type="PAYMENT",
                source_id=str(payment.id), status="CONFIRMED", reason=f"Fee receipt {receipt}"))
        db.add(AuditLog(student_id=student_id,action="FEE_PAYMENT",changed_fields=f"receipt={receipt}; amount={amount}; account_id={account_id or 'unreconciled'}",action_date=paid_at.isoformat(),actor=received_by))
        db.flush(); return payment.id,receipt

def add_adjustment(assignment_id,amount,reason,adjustment_type="DISCOUNT",charge_id=None,approved_by=None):
    amount=money(amount); kind=adjustment_type.upper()
    if kind not in {"DISCOUNT","WAIVER","CORRECTION"}: raise FeeError("Invalid adjustment type.")
    if not reason.strip() or not approved_by: raise FeeError("Reason and approver are required.")
    if charge_id is None: raise FeeError("Adjustments must target a specific monthly charge in this release.")
    with SessionLocal.begin() as db:
        assignment=db.get(StudentFeeAssignment,assignment_id)
        if not assignment: raise FeeError("Fee assignment not found.")
        charge,balance=_charge_balance(db,charge_id)
        if charge.student_fee_assignment_id!=assignment_id: raise FeeError("Charge does not belong to this assignment.")
        if amount>balance: raise FeeError("Adjustment exceeds remaining balance.")
        row=FeeAdjustment(student_fee_assignment_id=assignment_id,monthly_fee_charge_id=charge_id,adjustment_type=kind,amount=amount,reason=reason.strip(),approved_by=str(approved_by),created_at=_now())
        db.add(row); db.add(AuditLog(student_id=assignment.student_id,action="FEE_ADJUSTMENT",changed_fields=f"type={kind}; amount={amount}; approver={approved_by}",action_date=_now().isoformat())); db.flush(); return row.id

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

def void_payment(payment_id, actor="", reason=None, *, admin_username=None, admin_password=None):
    """Void a receipt and post an opposite cash/bank movement atomically.

    The original payment/allocation/movement rows remain available for audit.
    When a payment has an explicit PAYMENT cash movement, a new PAYMENT_VOID
    movement reverses its account and amount at the void timestamp. Legacy
    receipts without a movement remain voidable but are audited as unreconciled.
    The operation is idempotent for an already-void receipt.
    """
    from app.finance_models import CashMovement

    reason = (reason or "").strip()
    if not reason:
        raise FeeError("A documented reason is required to void a payment.")
    if not admin_username or not admin_password:
        raise FeeError("Administrator authentication is required to void a payment.")
    from app.administrator_service import (
        AdministrationError,
        authenticate_administrator,
    )
    try:
        admin = authenticate_administrator(admin_username, admin_password, action="VOID_PAYMENT_AUTH_FAILED")
    except AdministrationError as exc:
        raise FeeError("Administrator authentication failed.") from exc
    actor = admin.username
    with SessionLocal.begin() as db:
        payment=db.get(Payment,payment_id)
        if not payment: raise FeeError("Payment not found.")
        if payment.is_void:
            return
        movements = db.scalars(select(CashMovement).where(
            CashMovement.source_type == "PAYMENT", CashMovement.source_id == str(payment_id),
            CashMovement.status == "CONFIRMED")).all()
        if len(movements) > 1:
            raise FeeError("Payment has multiple confirmed cash movements; reconcile before voiding.")
        now = _now()
        if movements:
            original = movements[0]
            if original.amount_minor != int((Decimal(payment.amount_received) * 100).quantize(Decimal(1))):
                raise FeeError("Payment amount does not match its cash movement; reconcile before voiding.")
            exists = db.scalar(select(CashMovement.movement_id).where(
                CashMovement.source_type == "PAYMENT_VOID", CashMovement.source_id == str(payment_id),
                CashMovement.account_id == original.account_id))
            if exists:
                raise FeeError("A payment reversal movement already exists while the receipt is still active.")
            db.add(CashMovement(
                account_id=original.account_id, occurred_at=now.isoformat(),
                direction="OUT" if original.direction == "IN" else "IN",
                amount_minor=original.amount_minor, source_type="PAYMENT_VOID",
                source_id=str(payment_id), status="CONFIRMED", reason=reason,
            ))
            db.flush()
        payment.is_void=True
        db.add(AuditLog(student_id=payment.student_id, action="FEE_VOID",
            changed_fields=f"receipt={payment.receipt_no}; actor={actor}; reason={reason}; "
                           f"movement_reversed={bool(movements)}",
            action_date=now.isoformat(), actor=(actor or None)))
        db.flush()

def student_unapplied_credit(student_id):
    """Return receipt value not yet allocated; it is a credit, not a settled fee."""
    with SessionLocal() as db:
        payments=db.scalars(select(Payment).where(Payment.student_id==student_id,Payment.is_void.is_(False))).all()
        credit=Decimal(0)
        for payment in payments:
            allocated=Decimal(db.scalar(select(func.coalesce(func.sum(PaymentAllocation.allocated_amount),0)).where(PaymentAllocation.payment_id==payment.id)) or 0)
            credit+=max(Decimal(0),Decimal(payment.amount_received)-allocated)
        return credit

def monthly_ledger(academic_year_id=None,billing_month=None,status_filter=None):
    """Calculated monthly report; does not persist fee status as mutable data."""
    with SessionLocal() as db:
        stmt=(select(MonthlyFeeCharge,StudentFeeAssignment,Student).join(StudentFeeAssignment,StudentFeeAssignment.id==MonthlyFeeCharge.student_fee_assignment_id).join(Student,Student.student_id==StudentFeeAssignment.student_id))
        if academic_year_id: stmt=stmt.where(MonthlyFeeCharge.academic_year_id==academic_year_id)
        if billing_month: stmt=stmt.where(MonthlyFeeCharge.billing_month==billing_month)
        rows=[]; totals={"amount_due":Decimal(0),"discounts":Decimal(0),"paid":Decimal(0),"balance":Decimal(0)}
        for charge,assignment,student in db.execute(stmt.order_by(MonthlyFeeCharge.billing_year,MonthlyFeeCharge.billing_month,Student.student_code)):
            discount=Decimal(db.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount),0)).where(FeeAdjustment.monthly_fee_charge_id==charge.id)) or 0)
            paid=Decimal(db.scalar(select(func.coalesce(func.sum(PaymentAllocation.allocated_amount),0)).join(Payment).where(PaymentAllocation.monthly_fee_charge_id==charge.id,Payment.is_void.is_(False))) or 0)
            net=max(Decimal(0),Decimal(charge.amount_due)-discount); balance=net-paid
            status="Waived" if net==0 and discount>0 else "Paid" if balance<=0 else "Partial" if paid>0 else "Overdue" if charge.due_date<date.today() else "Unpaid"
            if status_filter and status!=status_filter: continue
            rows.append({"charge_id":charge.id,"assignment_id":assignment.id,"student_id":student.student_id,"student_code":student.student_code,"name":" ".join(x for x in (student.first_name,student.last_name) if x),"father_name":student.father_name,"year":charge.billing_year,"month":charge.billing_month,"due_date":charge.due_date,"amount_due":Decimal(charge.amount_due),"discount":discount,"paid":paid,"balance":balance,"status":status})
            for key,value in (("amount_due",Decimal(charge.amount_due)),("discounts",discount),("paid",paid),("balance",balance)): totals[key]+=value
        student_ids={r["student_id"] for r in rows}
        totals["unapplied_credit"]=sum((student_unapplied_credit(sid) for sid in student_ids),Decimal(0))
        totals["net_due"]=totals["amount_due"]-totals["discounts"]; totals["student_count"]=len(student_ids)
        return {"rows":rows,"totals":totals}
