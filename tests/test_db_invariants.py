from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app import administrator_service as admins
from app import fee_service as fees
from app.fee_models import (
    MonthlyFeeCharge,
    Payment,
    PaymentAllocation,
    StudentFeeAssignment,
)
from app.student_service import save_student


def test_database_rejects_mismatched_plan_year():
    sid,_=save_student({"first_name":"Invariant","father_name":"Test","admission_date":"2026-12-13"})
    year1=fees.create_academic_year("I-2026",date(2026,1,1),date(2027,1,1))
    year2=fees.create_academic_year("I-2027",date(2027,1,1),date(2028,1,1))
    plan=fees.create_fee_plan(year1,"Plan")
    with pytest.raises(IntegrityError), fees.SessionLocal.begin() as db:
        db.add(StudentFeeAssignment(student_id=sid,fee_plan_id=plan,academic_year_id=year2,start_month=1,end_month=10,assigned_at=datetime.now(),is_active=True))

def test_database_prevents_silent_financial_deletion():
    sid,_=save_student({"first_name":"Immutable","father_name":"Test","admission_date":"2026-12-13"})
    year=fees.create_academic_year("Immutable-Year",date(2026,1,1),date(2027,1,1))
    plan=fees.create_fee_plan(year,"Plan"); fees.add_fee_component(plan,"Tuition",100)
    assignment=fees.assign_plan(sid,plan,1,1); fees.generate_monthly_charges(assignment,2026)
    with fees.SessionLocal() as db: charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
    payment_id,_=fees.record_payment(sid,25,{charge.id:25})
    with pytest.raises(IntegrityError), fees.SessionLocal.begin() as db:
        db.delete(db.get(Payment,payment_id))
    admins.create_administrator("director", "Correct-Horse-1")
    fees.void_payment(payment_id, actor="director", reason="security test",
                      admin_username="director", admin_password="Correct-Horse-1")
    with fees.SessionLocal() as db: assert db.get(Payment,payment_id).is_void is True

def test_database_rejects_payment_overallocation():
    sid,_=save_student({"first_name":"Allocation","father_name":"Test","admission_date":"2026-12-13"})
    year=fees.create_academic_year("Alloc-Year",date(2026,1,1),date(2027,1,1))
    plan=fees.create_fee_plan(year,"Plan"); fees.add_fee_component(plan,"Tuition",100)
    assignment=fees.assign_plan(sid,plan,1,1); fees.generate_monthly_charges(assignment,2026)
    with fees.SessionLocal.begin() as db:
        charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
        payment=Payment(receipt_no="TEST-RECEIPT",student_id=sid,paid_at=datetime.now(),amount_received=Decimal(40),payment_method="CASH",is_void=False)
        db.add(payment); db.flush(); payment_id=payment.id; charge_id=charge.id
    with pytest.raises(IntegrityError), fees.SessionLocal.begin() as db:
        db.add(PaymentAllocation(payment_id=payment_id,monthly_fee_charge_id=charge_id,allocated_amount=Decimal(50),created_at=datetime.now()))
