from datetime import date
from decimal import Decimal

import pytest

from app import administrator_service as admins
from app import fee_service as fees
from app.student_service import save_student


def setup_plan():
    sid,_=save_student({"first_name":"Ahmad","father_name":"Hadi","admission_date":"2026-12-13"})
    year=fees.create_academic_year("AY-2026",date(2026,1,1),date(2027,1,1),True)
    plan=fees.create_fee_plan(year,"Standard")
    fees.add_fee_component(plan,"Tuition",Decimal("1000.00"))
    assignment=fees.assign_plan(sid,plan,1,2)
    return sid,year,assignment

def test_generate_is_idempotent_and_partial_payment():
    sid,year,assignment=setup_plan()
    assert fees.generate_monthly_charges(assignment,2026)==2
    assert fees.generate_monthly_charges(assignment,2026)==0
    from app.fee_models import MonthlyFeeCharge
    with fees.SessionLocal() as db: charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).first()
    payment_id,receipt=fees.record_payment(sid,500,{charge.id:500},"CASH")
    assert receipt.startswith("AMS-")
    assert fees.charge_status(charge.id)["status"]=="Partial"
    assert fees.student_balance_summary(sid,year,charge.billing_month)["balance"]==Decimal("500.00")
    assert fees.monthly_ledger(year,charge.billing_month)["rows"][0]["status"]=="Partial"
    admins.create_administrator("director", "Correct-Horse-1")
    fees.void_payment(payment_id, actor="director", reason="duplicate entry",
                      admin_username="director", admin_password="Correct-Horse-1")
    assert fees.charge_status(charge.id)["balance"]==Decimal("1000.00")
    with pytest.raises(fees.FeeError): fees.record_payment(sid,1100,{charge.id:1100})

def test_discount_and_invalid_assignment_duplicate():
    sid,_,assignment=setup_plan()
    fees.generate_monthly_charges(assignment,2026)
    from app.fee_models import MonthlyFeeCharge
    with fees.SessionLocal() as db: charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).first()
    fees.add_adjustment(assignment,100,"Need based",charge_id=charge.id,approved_by="admin")
    assert fees.charge_status(charge.id)["balance"]==Decimal("900.00")
    with pytest.raises(fees.FeeError): fees.assign_plan(sid,1,1,10)
