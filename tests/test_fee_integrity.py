from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app import fee_service as fees
from app import administrator_service as admins
from app.student_service import save_student


def test_record_payment_can_atomically_create_cash_or_bank_movement():
    from app import finance_service as finance
    sid, _ = save_student({"first_name": "Integrated", "father_name": "Receipt", "admission_date": "2026-12-13"})
    year = fees.create_academic_year("Integrated-Year", date(2026, 1, 1), date(2027, 1, 1))
    plan = fees.create_fee_plan(year, "Plan")
    fees.add_fee_component(plan, "Tuition", 100)
    assignment = fees.assign_plan(sid, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)
    from app.fee_models import MonthlyFeeCharge
    from app.finance_models import CashMovement
    with fees.SessionLocal() as db:
        charge = db.scalar(select(MonthlyFeeCharge).where(MonthlyFeeCharge.student_fee_assignment_id == assignment))
    account_id = finance.create_financial_account("Integrated cash", "CASH", "0", "2026-01-01")
    payment_id, _ = fees.record_payment(sid, "50.00", {charge.id: "50.00"}, account_id=account_id)
    with fees.SessionLocal() as db:
        movement = db.scalar(select(CashMovement).where(CashMovement.source_type == "PAYMENT",
            CashMovement.source_id == str(payment_id)))
        assert movement.account_id == account_id
        assert movement.amount_minor == 5000 and movement.direction == "IN"


def test_unallocated_payment_credit_is_visible_and_void_reverses():
    sid,_=save_student({"first_name":"Credit","father_name":"Test","admission_date":"2026-12-13"})
    year=fees.create_academic_year("Credit-Year",date(2026,1,1),date(2027,1,1))
    plan=fees.create_fee_plan(year,"Plan")
    fees.add_fee_component(plan,"Tuition",1000)
    assignment=fees.assign_plan(sid,plan,1,1)
    fees.generate_monthly_charges(assignment,2026)
    from app.fee_models import MonthlyFeeCharge
    with fees.SessionLocal() as db: charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
    _first,_=fees.record_payment(sid,500,{charge.id:500})
    second,_=fees.record_payment(sid,600,{charge.id:500})
    assert fees.charge_status(charge.id)["status"]=="Paid"
    assert fees.student_unapplied_credit(sid)==Decimal("100.00")
    admins.create_administrator("director", "Correct-Horse-1")
    fees.void_payment(second, actor="director", reason="void unallocated receipt",
                      admin_username="director", admin_password="Correct-Horse-1")
    assert fees.charge_status(charge.id)["balance"]==Decimal("500.00")
    assert fees.student_unapplied_credit(sid)==Decimal(0)
    with pytest.raises(fees.FeeError): fees.money("0.001")
    with pytest.raises(fees.FeeError): fees.money("99999999999")

def test_fully_waived_charge_is_not_reported_as_nonpayer():
    sid,_=save_student({"first_name":"Waived","father_name":"Test","admission_date":"2026-12-13"})
    year=fees.create_academic_year("Waived-Year",date(2026,1,1),date(2027,1,1))
    plan=fees.create_fee_plan(year,"Plan")
    fees.add_fee_component(plan,"Tuition",100)
    assignment=fees.assign_plan(sid,plan,1,1); fees.generate_monthly_charges(assignment,2026)
    from app.fee_models import MonthlyFeeCharge
    with fees.SessionLocal() as db: charge=db.query(MonthlyFeeCharge).filter_by(student_fee_assignment_id=assignment).one()
    fees.add_adjustment(assignment,100,"approved waiver","WAIVER",charge.id,"manager")
    assert fees.charge_status(charge.id)["status"]=="Waived"
    assert fees.monthly_ledger(year,1)["rows"][0]["status"]=="Waived"
