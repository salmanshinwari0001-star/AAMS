"""Tests for extended financial transactions, partial payments, voids, reconciliation and refunds."""
from datetime import date

import pytest

from app import administrator_service as admins
from app import fee_service as fees
from app import finance_service as fin
from app.student_service import save_student


def test_account_crud_balances_and_close_lock():
    admin_id = admins.create_administrator("finadmin", "StrongPass!9")
    cash = fin.create_financial_account("Main Cash", "CASH", "500.00", "2026-01-01")
    bank = fin.create_financial_account("Bank One", "BANK", "1000.00", "2026-01-01")

    fin.record_other_income("Donation", "250.00", "2026-01-05T09:00:00", cash, description="Books")
    fin.transfer_between_accounts(cash, bank, "150.00", "2026-01-06T10:00:00")

    accounts = {e["account"].account_id: e for e in fin.list_financial_accounts()}
    assert accounts[cash]["balance_minor"] == 60000  # 500 + 250 - 150
    assert accounts[bank]["balance_minor"] == 115000  # 1000 + 150

    # Before any financial close, opening values and name can be updated.
    fin.update_financial_account(cash, account_name="Office Cash", opening_balance="550.00")
    accounts = {e["account"].account_id: e for e in fin.list_financial_accounts()}
    assert accounts[cash]["account"].account_name == "Office Cash"
    assert accounts[cash]["balance_minor"] == 65000

    fin.set_financial_account_active(bank, False)
    assert len(fin.list_financial_accounts(include_inactive=False)) == 1
    fin.set_financial_account_active(bank, True)

    # Closing a period locks opening values but still allows renaming / toggling status.
    period = fin.create_financial_period("2026-01-01", "2026-01-31")
    fin.submit_period_for_review(period)
    fin.close_financial_period(period, admin_id)
    assert fin.has_any_financial_close() is True

    with pytest.raises(fin.FinanceError, match="locked|cannot change"):
        fin.update_financial_account(cash, opening_balance="100.00")
    fin.update_financial_account(cash, account_name="Office Cash Box")
    accounts = {e["account"].account_id: e for e in fin.list_financial_accounts()}
    assert accounts[cash]["account"].account_name == "Office Cash Box"


def test_expense_draft_approve_multiple_partial_payments_and_void():
    cash = fin.create_financial_account("Cashbox", "CASH", "1000.00", "2026-02-01")
    cat = fin.create_expense_category("UTIL", "Utilities")
    fin.set_expense_category_active(cat, False)
    assert fin.list_expense_categories(include_inactive=False) == []
    with pytest.raises(fin.FinanceError, match="Active expense category"):
        fin.create_expense(cat, "10.00", "2026-02-05", "Power bill")
    fin.set_expense_category_active(cat, True)

    draft_id = fin.create_expense(cat, "300.00", "2026-02-05", "Electricity", recipient_name="DABS", status="DRAFT")
    with pytest.raises(fin.FinanceError, match="Approved expense"):
        fin.record_expense_payment(draft_id, cash, "100.00", "2026-02-06T10:00:00", "CASH")

    fin.approve_expense(draft_id)
    # Two partial payments from the SAME account succeed cleanly without violating unique constraint.
    fin.record_expense_payment(draft_id, cash, "120.00", "2026-02-06T10:00:00", "CASH")
    fin.record_expense_payment(draft_id, cash, "80.00", "2026-02-07T10:00:00", "CASH")

    expenses = {e["expense"].expense_id: e for e in fin.list_expenses(start_date="2026-02-01", end_date="2026-02-28")}
    assert expenses[draft_id]["paid_minor"] == 20000
    assert expenses[draft_id]["remaining_minor"] == 10000

    with pytest.raises(fin.FinanceError, match="already has confirmed payments"):
        fin.void_expense(draft_id, "Mistake")

    # An unpaid expense in an open period can be voided with a documented reason.
    unpaid_id = fin.create_expense(cat, "50.00", "2026-02-08", "Wrong bill")
    fin.void_expense(unpaid_id, "Duplicate invoice")
    expenses = {e["expense"].expense_id: e for e in fin.list_expenses(start_date="2026-02-01", end_date="2026-02-28")}
    assert expenses[unpaid_id]["expense"].status == "VOID"
    assert expenses[unpaid_id]["remaining_minor"] == 0

    movements = fin.list_cash_movements(account_id=cash, source_type="EXPENSE")
    assert len(movements) == 2
    assert sum(m["movement"].amount_minor for m in movements) == 20000


def test_other_income_description_and_void_reverses_cash_movement():
    cash = fin.create_financial_account("Cash", "CASH", "100.00", "2026-02-01")
    inc_id = fin.record_other_income(
        "Hall rent", "400.00", "2026-02-05T11:00:00", cash, description="Weekend seminar"
    )
    items = fin.list_other_income(start_date="2026-02-01", end_date="2026-02-28")
    assert len(items) == 1
    assert items[0]["income"].description == "Weekend seminar"
    assert fin.list_financial_accounts()[0]["balance_minor"] == 50000

    fin.void_other_income(inc_id, "Entered twice")
    assert fin.list_other_income()[0]["income"].status == "VOID"
    assert fin.list_cash_movements(include_void=False) == []
    assert fin.list_financial_accounts()[0]["balance_minor"] == 10000


def test_fee_reconciliation_and_refund_listing_and_rejection():
    admin_id = admins.create_administrator("refadmin", "StrongPass!9")
    cash = fin.create_financial_account("Cash Box", "CASH", "1000.00", "2026-01-01")

    student_id, _ = save_student({"first_name": "Omar", "father_name": "Latif", "admission_date": "2026-01-01"})
    ay = fees.create_academic_year("2026", date(2026, 1, 1), date(2026, 12, 31), True)
    plan = fees.create_fee_plan(ay, "Monthly Tuition")
    fees.add_fee_component(plan, "Tuition", "500.00", "MONTHLY")
    assignment = fees.assign_plan(student_id, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)
    charge_id = fees.monthly_ledger()["rows"][0]["charge_id"]
    payment_id, _receipt = fees.record_payment(student_id, "500.00", {charge_id: "500.00"}, "CASH")

    unreconciled = fin.list_unreconciled_payments()
    assert len(unreconciled) == 1
    assert unreconciled[0]["payment"].id == payment_id

    fin.record_fee_payment_movement(payment_id, cash, actor="cashier")
    assert fin.list_unreconciled_payments() == []

    # Reject a refund request.
    ref1 = fin.request_refund(payment_id, "100.00", "Requested withdrawal")
    fin.reject_refund(ref1, "Student continued classes")
    assert fin.list_refunds(status="REJECTED")[0]["refund"].refund_id == ref1

    # Approve and pay a refund using allocation summary.
    allocs = fin.list_payment_allocations_summary(payment_id)
    assert allocs[0]["refundable_minor"] == 50000
    ref2 = fin.request_refund(payment_id, "125.00", "Partial scholarship adjustment")
    fin.approve_refund(
        ref2, cash, admin_id, date.today().isoformat() + "T12:00:00",
        [(allocs[0]["allocation"].id, "125.00")], actor="refadmin",
    )
    assert fin.list_refunds(status="PAID")[0]["refund"].refund_id == ref2
    assert fin.list_payment_allocations_summary(payment_id)[0]["refundable_minor"] == 37500


def test_export_finance_csv_neutralizes_formulas(tmp_path):
    target = tmp_path / "finance.csv"
    fin.export_finance_csv(["Item", "Amount"], [["=1+1", "-40.00"]], str(target))
    text = target.read_text(encoding="utf-8-sig")
    assert "'=1+1" in text
    assert ",-40.00" in text
