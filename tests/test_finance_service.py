from decimal import Decimal

import pytest
from sqlalchemy import select

from app import finance_service
from app.finance_models import CashMovement
from app.finance_service import FinanceError, _afn, _money


def test_currency_conversion_is_exact_in_afn_pul():
    assert _money(Decimal("50.00")) == 5000
    assert _money("0.01") == 1
    assert _afn(5000) == Decimal("50.00")
    with pytest.raises(FinanceError):
        _money("1.001")
    with pytest.raises(FinanceError):
        _money("-1")


def test_account_transfer_creates_two_balanced_legs_without_profit_effect():
    source = finance_service.create_financial_account("Cash box", "CASH", "1000", "2026-01-01")
    target = finance_service.create_financial_account("Bank", "BANK", "0", "2026-01-01")
    group = finance_service.transfer_between_accounts(source, target, "125.50", "2026-01-02T10:00:00")
    with finance_service.SessionLocal() as db:
        legs = db.scalars(select(CashMovement).where(CashMovement.transfer_group_id == group)).all()
        assert len(legs) == 2
        assert sum(leg.amount_minor if leg.direction == "IN" else -leg.amount_minor for leg in legs) == 0
