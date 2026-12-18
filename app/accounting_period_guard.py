"""Service-layer mirror of the database closed-period guards.

Every financial record has an explicit accounting date (the real business date
of the record, stored in ``accounting_date``). The SQLite triggers in
``app.database.install_financial_guards`` reject writes against a row whose
accounting date lies inside a CLOSED financial period; this module applies the
same rule in the service layer so callers get a typed, explainable error before
the transaction is attempted and so no partial work is committed.
"""
from __future__ import annotations

from sqlalchemy import select

from app.finance_models import FinancialPeriod

CLOSED_PERIOD_MESSAGE = (
    "This accounting date is in a closed financial period; "
    "post a documented correction in an open period instead."
)


def accounting_date_of(value: str | None) -> str:
    """Return the ``YYYY-MM-DD`` accounting date of a timestamp or date string."""
    return (value or "")[:10]


def find_closed_period(db, accounting_date: str | None) -> FinancialPeriod | None:
    """Return the CLOSED period containing ``accounting_date``, if any."""
    day = accounting_date_of(accounting_date)
    if not day:
        return None
    return db.scalar(
        select(FinancialPeriod).where(
            FinancialPeriod.period_start <= day,
            FinancialPeriod.period_end >= day,
            FinancialPeriod.status == "CLOSED",
        )
    )


def require_open_accounting_period(
    db,
    accounting_date: str | None,
    error_cls,
    message: str | None = None,
) -> None:
    """Raise ``error_cls`` when ``accounting_date`` falls inside a closed period."""
    if find_closed_period(db, accounting_date) is not None:
        raise error_cls(message or CLOSED_PERIOD_MESSAGE)
