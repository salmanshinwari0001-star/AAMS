"""Additive financial-ledger and monthly-close tables (amounts in AFN integer units)."""
from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class FinancialPeriod(Base):
    __tablename__ = "financial_periods"
    __table_args__ = (CheckConstraint("period_end >= period_start", name="ck_financial_period_dates"), CheckConstraint("status IN ('OPEN','REVIEW','CLOSED')", name="ck_financial_period_status"), UniqueConstraint("period_start", "period_end", name="uq_financial_period_dates"))
    period_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_start: Mapped[str] = mapped_column(String(10), nullable=False)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OPEN")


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


class TeacherSalary(Base):
    __tablename__ = "teacher_salaries"
    __table_args__ = (CheckConstraint("commission_basis_points BETWEEN 0 AND 10000", name="ck_salary_rate"), CheckConstraint("gross_commission_minor >= 0 AND fine_minor >= 0 AND net_salary_minor >= 0", name="ck_salary_amounts"), CheckConstraint("status IN ('DRAFT','APPROVED','VOID')", name="ck_salary_status"), UniqueConstraint("teacher_id", "period_id", name="uq_salary_teacher_period"))
    salary_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.period_id", ondelete="RESTRICT"), nullable=False)
    commission_basis_points: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_commission_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    fine_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    adjustment_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    net_salary_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="DRAFT")
    calculated_at: Mapped[str] = mapped_column(String, nullable=False)
    approved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("administrator_accounts.admin_id", ondelete="RESTRICT"))
    approved_at: Mapped[str | None] = mapped_column(String)


class SalaryPayment(Base):
    __tablename__ = "salary_payments"
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_salary_payment_amount"), CheckConstraint("status IN ('CONFIRMED','VOID')", name="ck_salary_payment_status"), Index("ix_salary_payment_salary", "salary_id"))
    salary_payment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    salary_id: Mapped[int] = mapped_column(ForeignKey("teacher_salaries.salary_id", ondelete="RESTRICT"), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("financial_accounts.account_id", ondelete="RESTRICT"), nullable=False)
    receipt_no: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_at: Mapped[str] = mapped_column(String, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="CONFIRMED")
    created_at: Mapped[str] = mapped_column(String, nullable=False)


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
