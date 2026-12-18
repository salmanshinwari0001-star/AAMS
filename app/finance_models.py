"""Additive financial-ledger and monthly-close tables (amounts in AFN integer units)."""
from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class FinancialPeriod(Base):
    __tablename__ = "financial_periods"
    __table_args__ = (CheckConstraint("period_end >= period_start", name="ck_financial_period_dates"), CheckConstraint("status IN ('OPEN','REVIEW','CLOSED')", name="ck_financial_period_status"), CheckConstraint("reopen_count >= 0", name="ck_financial_period_reopen_count"), UniqueConstraint("period_start", "period_end", name="uq_financial_period_dates"))
    period_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_start: Mapped[str] = mapped_column(String(10), nullable=False)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OPEN")
    # Incremented each time an authorized administrator reopens a closed month.
    # The closed-period triggers only lock rows while the matching period is CLOSED,
    # so reopening restores write access without weakening historical immutability.
    reopen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    closed_at: Mapped[str | None] = mapped_column(String)
    reopened_at: Mapped[str | None] = mapped_column(String)


class FinancialPeriodReopen(Base):
    """Immutable history of every authorized monthly period reopen."""
    __tablename__ = "financial_period_reopens"
    __table_args__ = (
        CheckConstraint("generation >= 1", name="ck_period_reopen_generation"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_period_reopen_reason"),
        UniqueConstraint("period_id", "generation", name="uq_period_reopen_generation"),
        Index("ix_period_reopens_period", "period_id", "reopened_at"),
    )
    reopen_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    admin_id: Mapped[int] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reopened_at: Mapped[str] = mapped_column(String, nullable=False)


class FinancialCloseSnapshot(Base):
    """Immutable close snapshot for every close generation of a financial period."""
    __tablename__ = "financial_close_snapshots"
    __table_args__ = (
        CheckConstraint("generation >= 1", name="ck_close_snapshot_generation"),
        UniqueConstraint("period_id", "generation", name="uq_close_snapshot_period_generation"),
        Index("ix_close_snapshots_period", "period_id", "closed_at"),
    )
    snapshot_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    admin_id: Mapped[int] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"), nullable=False)
    closed_at: Mapped[str] = mapped_column(String, nullable=False)
    fee_income_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    refunds_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    other_income_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    expenses_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    salary_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    receivable_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    payable_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    cash_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    bank_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    profit_loss_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


TARGET_TYPES = (
    "PAYMENT",
    "MONTHLY_FEE_CHARGE",
    "FEE_ADJUSTMENT",
    "REFUND",
    "EXPENSE",
    "OTHER_INCOME",
    "TEACHER_SALARY",
)
CORRECTION_LEDGERS = (
    "FEE_INCOME",
    "REFUNDS",
    "OTHER_INCOME",
    "EXPENSES",
    "SALARY",
    "RECEIVABLE",
)


class FinancialCorrection(Base):
    """Adjustment or reversal posted in an open period against a closed-period record.

    Closed-period source rows stay immutable. Corrections add an explicit, audited
    signed entry in pul that references the original closed-period record and the
    later open period where it is posted, so later reports can explain every change.
    """
    __tablename__ = "financial_corrections"
    __table_args__ = (
        CheckConstraint(
            "correction_type IN ('ADJUSTMENT','REVERSAL')",
            name="ck_correction_type",
        ),
        CheckConstraint(
            "ledger IN ('FEE_INCOME','REFUNDS','OTHER_INCOME','EXPENSES','SALARY','RECEIVABLE')",
            name="ck_correction_ledger",
        ),
        CheckConstraint(
            "target_type IN ('PAYMENT','MONTHLY_FEE_CHARGE','FEE_ADJUSTMENT','REFUND','EXPENSE','OTHER_INCOME','TEACHER_SALARY')",
            name="ck_correction_target_type",
        ),
        CheckConstraint("amount_minor <> 0", name="ck_correction_amount_nonzero"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_correction_reason"),
        CheckConstraint("length(trim(approved_by)) > 0", name="ck_correction_approved_by"),
        CheckConstraint(
            "(correction_type='ADJUSTMENT' AND reversal_of_correction_id IS NULL)"
            " OR (correction_type='REVERSAL')",
            name="ck_correction_adjustment_shape",
        ),
        Index("ix_corrections_target", "target_type", "target_id"),
        Index("ix_corrections_period", "posting_period_id", "posted_on"),
        Index(
            "uq_financial_reversal_target",
            "target_type",
            "target_id",
            unique=True,
            sqlite_where=text("correction_type='REVERSAL' AND reversal_of_correction_id IS NULL"),
        ),
        Index(
            "uq_financial_reversal_correction",
            "reversal_of_correction_id",
            unique=True,
            sqlite_where=text("reversal_of_correction_id IS NOT NULL"),
        ),
    )
    correction_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    correction_type: Mapped[str] = mapped_column(String(12), nullable=False)
    target_type: Mapped[str] = mapped_column(String(30), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    ledger: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    closed_period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    posting_period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    posted_on: Mapped[str] = mapped_column(String(10), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(120), nullable=False)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    reversal_of_correction_id: Mapped[int | None] = mapped_column(ForeignKey("financial_corrections.correction_id", ondelete="RESTRICT"))
    notes: Mapped[str | None] = mapped_column(Text)


class FinancialAccount(Base):
    __tablename__ = "financial_accounts"
    __table_args__ = (CheckConstraint("account_type IN ('CASH','BANK')", name="ck_financial_account_type"), CheckConstraint("opening_balance_minor >= 0", name="ck_account_opening_balance"), CheckConstraint("is_active IN (0,1)", name="ck_financial_account_active"))
    account_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    account_type: Mapped[str] = mapped_column(String(10), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="AFN")
    opening_balance_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opening_date: Mapped[str] = mapped_column(String(10), nullable=False)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class OtherIncome(Base):
    __tablename__ = "other_income"
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_other_income_amount"), CheckConstraint("status IN ('PENDING','CONFIRMED','VOID')", name="ck_other_income_status"), Index("ix_other_income_date_status", "received_at", "status"))
    income_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[str] = mapped_column(String, nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("financial_accounts.account_id", ondelete="RESTRICT"))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="PENDING")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    # Accounting date (YYYY-MM-DD) is the date the income was received.
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class Refund(Base):
    __tablename__ = "fee_refunds"
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_refund_amount"), CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','PAID','VOID')", name="ck_refund_status"), Index("ix_refunds_payment_status", "payment_id", "status"))
    refund_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="PENDING")
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    approved_at: Mapped[str | None] = mapped_column(String)
    paid_at: Mapped[str | None] = mapped_column(String)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("financial_accounts.account_id", ondelete="RESTRICT"))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    # Accounting date is the refund payout date, or the request date while pending.
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class RefundAllocation(Base):
    __tablename__ = "refund_allocations"
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_refund_allocation_amount"), UniqueConstraint("refund_id", "payment_allocation_id", name="uq_refund_allocation_pair"))
    refund_allocation_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    refund_id: Mapped[int] = mapped_column(ForeignKey("fee_refunds.refund_id", ondelete="RESTRICT"), nullable=False)
    payment_allocation_id: Mapped[int] = mapped_column(ForeignKey("payment_allocations.id", ondelete="RESTRICT"), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)


class ExpenseCategory(Base):
    __tablename__ = "expense_categories"
    __table_args__ = (CheckConstraint("is_active IN (0,1)", name="ck_expense_category_active"),)
    category_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_expense_amount"), CheckConstraint("status IN ('DRAFT','APPROVED','VOID')", name="ck_expense_status"), Index("ix_expenses_date_status", "incurred_on", "status"))
    expense_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("expense_categories.category_id", ondelete="RESTRICT"), nullable=False)
    incurred_on: Mapped[str] = mapped_column(String(10), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(String(160))
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.course_id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="DRAFT")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    reason: Mapped[str | None] = mapped_column(Text)
    # Accounting date is the date the expense was incurred.
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class CashMovement(Base):
    __tablename__ = "cash_movements"
    __table_args__ = (CheckConstraint("direction IN ('IN','OUT')", name="ck_cash_movement_direction"), CheckConstraint("amount_minor > 0", name="ck_cash_movement_amount"), CheckConstraint("status IN ('CONFIRMED','VOID')", name="ck_cash_movement_status"), UniqueConstraint("source_type", "source_id", "account_id", name="uq_cash_movement_source_leg"), Index("ix_cash_movement_account_date", "account_id", "occurred_at"))
    movement_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("financial_accounts.account_id", ondelete="RESTRICT"), nullable=False)
    occurred_at: Mapped[str] = mapped_column(String, nullable=False)
    direction: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[str] = mapped_column(String(60), nullable=False)
    transfer_group_id: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="CONFIRMED")
    reason: Mapped[str | None] = mapped_column(Text)
    # Accounting date is the day the cash movement occurred.
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class TeacherSalary(Base):
    __tablename__ = "teacher_salaries"
    __table_args__ = (
        CheckConstraint("commission_basis_points BETWEEN 0 AND 10000", name="ck_salary_rate"),
        CheckConstraint("gross_commission_minor >= 0 AND fine_minor >= 0 AND net_salary_minor >= 0", name="ck_salary_amounts"),
        CheckConstraint("status IN ('DRAFT','APPROVED','PARTIALLY_PAID','PAID','VOID')", name="ck_salary_status"),
        UniqueConstraint("teacher_id", "period_id", name="uq_salary_teacher_period"),
        Index("ix_salary_period_status", "period_id", "status"),
    )
    salary_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    commission_basis_points: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_commission_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    fine_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    adjustment_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    net_salary_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    calculated_at: Mapped[str] = mapped_column(String, nullable=False)
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    approved_at: Mapped[str | None] = mapped_column(String)
    # Explicit void evidence (approved/paid salaries are never deleted or silently overwritten).
    void_reason: Mapped[str | None] = mapped_column(Text)
    voided_at: Mapped[str | None] = mapped_column(String)
    voided_by: Mapped[str | None] = mapped_column(String(120))
    # Accounting date is the salary period end date (the month the salary belongs to).
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class TeacherSalaryLine(Base):
    """Traceable commission source line for a calculated salary.

    One row per fee payment allocation (or paid refund allocation) attributed to
    the teacher for the salary period, snapshotting the received base, the
    effective commission rate and the resulting commission in pul.
    """
    __tablename__ = "teacher_salary_lines"
    __table_args__ = (
        CheckConstraint("line_type IN ('FEE_RECEIVED','REFUND_ADJUSTMENT')", name="ck_salary_line_type"),
        CheckConstraint("commission_base_minor >= 0", name="ck_salary_line_base"),
        CheckConstraint("rate_bps BETWEEN 0 AND 10000", name="ck_salary_line_rate"),
        CheckConstraint("(line_type='FEE_RECEIVED' AND refund_allocation_id IS NULL) OR (line_type='REFUND_ADJUSTMENT' AND refund_allocation_id IS NOT NULL)", name="ck_salary_line_refund_shape"),
        Index("uq_salary_line_payment_allocation", "salary_id", "payment_id", "payment_allocation_id", unique=True, sqlite_where=text("refund_allocation_id IS NULL")),
        Index("uq_salary_line_refund_allocation", "salary_id", "refund_allocation_id", unique=True, sqlite_where=text("refund_allocation_id IS NOT NULL")),
        Index("ix_salary_lines_salary", "salary_id"),
        Index("ix_salary_lines_teacher", "teacher_id"),
    )
    line_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    salary_id: Mapped[int] = mapped_column(ForeignKey("teacher_salaries.salary_id", ondelete="RESTRICT"), nullable=False)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    line_type: Mapped[str] = mapped_column(String(20), nullable=False)
    offering_id: Mapped[int | None] = mapped_column(ForeignKey("class_offerings.class_id", ondelete="RESTRICT"))
    enrollment_id: Mapped[int | None] = mapped_column(ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False)
    payment_receipt_no: Mapped[str] = mapped_column(String(40), nullable=False)
    payment_allocation_id: Mapped[int] = mapped_column(ForeignKey("payment_allocations.id", ondelete="RESTRICT"), nullable=False)
    refund_id: Mapped[int | None] = mapped_column(ForeignKey("fee_refunds.refund_id", ondelete="RESTRICT"))
    refund_allocation_id: Mapped[int | None] = mapped_column(ForeignKey("refund_allocations.refund_allocation_id", ondelete="RESTRICT"))
    monthly_fee_charge_id: Mapped[int] = mapped_column(ForeignKey("monthly_fee_charges.id", ondelete="RESTRICT"), nullable=False)
    teacher_assignment_id: Mapped[int | None] = mapped_column(ForeignKey("offering_teacher_assignments.assignment_id", ondelete="RESTRICT"))
    transaction_at: Mapped[str] = mapped_column(String, nullable=False)
    commission_base_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    rate_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    commission_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class TeacherSalaryAdjustment(Base):
    """Signed salary adjustment; approved salaries are never overwritten."""
    __tablename__ = "teacher_salary_adjustments"
    __table_args__ = (
        CheckConstraint("amount_minor <> 0", name="ck_salary_adjustment_amount"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_salary_adjustment_reason"),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED')", name="ck_salary_adjustment_status"),
        CheckConstraint("adjustment_type IN ('BONUS','DEDUCTION','CORRECTION','REVERSAL')", name="ck_salary_adjustment_type"),
        Index("ix_salary_adjustments_salary", "salary_id"),
    )
    adjustment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    salary_id: Mapped[int] = mapped_column(ForeignKey("teacher_salaries.salary_id", ondelete="RESTRICT"), nullable=False)
    adjustment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    requested_at: Mapped[str] = mapped_column(String, nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String(120))
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    approved_at: Mapped[str | None] = mapped_column(String)


class SalaryPayment(Base):
    __tablename__ = "salary_payments"
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_salary_payment_amount"),
        CheckConstraint("status IN ('CONFIRMED','VOID')", name="ck_salary_payment_status"),
        Index("ix_salary_payment_salary", "salary_id"),
    )
    salary_payment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    salary_id: Mapped[int] = mapped_column(ForeignKey("teacher_salaries.salary_id", ondelete="RESTRICT"), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("financial_accounts.account_id", ondelete="RESTRICT"), nullable=False)
    receipt_no: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_at: Mapped[str] = mapped_column(String, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="CONFIRMED")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    # Reversal keeps the original payment row and records who/when/why.
    void_reason: Mapped[str | None] = mapped_column(Text)
    voided_at: Mapped[str | None] = mapped_column(String)
    voided_by: Mapped[str | None] = mapped_column(String(120))
    # Accounting date is the day the salary payment was made.
    accounting_date: Mapped[str | None] = mapped_column(String(10))


class FinancialClose(Base):
    __tablename__ = "financial_closes"
    __table_args__ = (UniqueConstraint("period_id", name="uq_financial_close_period"),)
    close_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    admin_id: Mapped[int] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"), nullable=False)
    closed_at: Mapped[str] = mapped_column(String, nullable=False)
    fee_income_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    refunds_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    other_income_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    expenses_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    salary_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    receivable_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    payable_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    cash_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    bank_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    profit_loss_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


class SchemaVersion(Base):
    __tablename__ = "schema_version"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[str] = mapped_column(String, nullable=False)
