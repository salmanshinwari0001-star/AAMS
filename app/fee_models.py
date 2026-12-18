"""Fee module schema; student links target the existing students.student_id."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AcademicYear(Base):
    __tablename__ = "academic_years"
    __table_args__ = (CheckConstraint("months_count = 10", name="ck_academic_year_months"), CheckConstraint("end_date > start_date", name="ck_academic_year_dates"), Index("uq_one_active_academic_year", "is_active", unique=True, sqlite_where=text("is_active = 1")))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    months_count: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

class FeePlanFamily(Base):
    __tablename__ = "fee_plan_families"
    family_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    family_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    family_name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

class FeePlan(Base):
    __tablename__ = "fee_plans"
    __table_args__ = (
        CheckConstraint("version_no >= 1", name="ck_fee_plan_version_no"),
        CheckConstraint("effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from", name="ck_fee_plan_effective_dates"),
        UniqueConstraint("family_id", "version_no", name="uq_fee_plan_family_version"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    family_id: Mapped[int | None] = mapped_column(ForeignKey("fee_plan_families.family_id", ondelete="RESTRICT"))
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    approved_by: Mapped[str | None] = mapped_column(String(100))
    academic_year_id: Mapped[int] = mapped_column(ForeignKey("academic_years.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    grade_or_program: Mapped[str | None] = mapped_column(String(80))
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="AFN")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

class FeeComponent(Base):
    __tablename__ = "fee_components"
    __table_args__ = (CheckConstraint("amount >= 0 AND amount <= 9999999999.99", name="ck_fee_component_amount"), CheckConstraint("billing_frequency IN ('MONTHLY','ONE_TIME')", name="ck_fee_component_frequency"), Index("ix_fee_components_plan", "fee_plan_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fee_plan_id: Mapped[int] = mapped_column(ForeignKey("fee_plans.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    billing_frequency: Mapped[str] = mapped_column(String(20), nullable=False, default="MONTHLY")
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

class StudentFeeAssignment(Base):
    __tablename__ = "student_fee_assignments"
    __table_args__ = (CheckConstraint("monthly_amount_override IS NULL OR (monthly_amount_override >= 0 AND monthly_amount_override <= 9999999999.99)", name="ck_assignment_override"), CheckConstraint("start_month BETWEEN 1 AND 12", name="ck_assignment_start_month"), CheckConstraint("end_month BETWEEN 1 AND 12", name="ck_assignment_end_month"), CheckConstraint("end_month >= start_month", name="ck_assignment_month_range"), Index("uq_active_legacy_fee_assignment", "student_id", "academic_year_id", unique=True, sqlite_where=text("is_active = 1 AND enrollment_id IS NULL")), Index("uq_active_enrollment_fee_assignment", "enrollment_id", "academic_year_id", unique=True, sqlite_where=text("is_active = 1 AND enrollment_id IS NOT NULL")), Index("ix_fee_assignment_enrollment", "enrollment_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id"), nullable=False)
    enrollment_id: Mapped[int | None] = mapped_column(ForeignKey("student_enrollments.enrollment_id", ondelete="RESTRICT"))
    fee_plan_id: Mapped[int] = mapped_column(ForeignKey("fee_plans.id"), nullable=False)
    academic_year_id: Mapped[int] = mapped_column(ForeignKey("academic_years.id"), nullable=False)
    monthly_amount_override: Mapped[Decimal | None] = mapped_column(Numeric(12,2))
    start_month: Mapped[int] = mapped_column(Integer, nullable=False)
    end_month: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    billing_start_date: Mapped[date | None] = mapped_column(Date)
    billing_end_date: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

class MonthlyFeeCharge(Base):
    __tablename__ = "monthly_fee_charges"
    __table_args__ = (UniqueConstraint("student_fee_assignment_id", "fee_component_id", "billing_year", "billing_month", name="uq_fee_charge_month"), CheckConstraint("billing_month BETWEEN 1 AND 12", name="ck_charge_month"), CheckConstraint("amount_due >= 0 AND amount_due <= 9999999999.99", name="ck_charge_amount"), Index("ix_charges_year_month", "academic_year_id", "billing_year", "billing_month"), Index("ix_charges_assignment", "student_fee_assignment_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_fee_assignment_id: Mapped[int] = mapped_column(ForeignKey("student_fee_assignments.id"), nullable=False)
    fee_component_id: Mapped[int] = mapped_column(ForeignKey("fee_components.id"), nullable=False)
    academic_year_id: Mapped[int] = mapped_column(ForeignKey("academic_years.id"), nullable=False)
    billing_year: Mapped[int] = mapped_column(Integer, nullable=False)
    billing_month: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_due: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # Accounting date (YYYY-MM-DD) is the first day of the billing month; closed-period
    # guards key off this real accounting date, never the row-entry timestamp.
    accounting_date: Mapped[str | None] = mapped_column(String(10))

class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount_received > 0 AND amount_received <= 9999999999.99", name="ck_payment_amount"), CheckConstraint("payment_method IN ('CASH','BANK','MOBILE','OTHER')", name="ck_payment_method"), Index("ix_payments_student_paid_at", "student_id", "paid_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.student_id"), nullable=False)
    paid_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    amount_received: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    reference_no: Mapped[str | None] = mapped_column(String(80))
    received_by: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    is_void: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Accounting date is the receipt date (day part of paid_at).
    accounting_date: Mapped[str | None] = mapped_column(String(10))

class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (UniqueConstraint("payment_id", "monthly_fee_charge_id", name="uq_payment_charge_allocation"), CheckConstraint("allocated_amount > 0 AND allocated_amount <= 9999999999.99", name="ck_allocation_amount"), Index("ix_allocations_charge", "monthly_fee_charge_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), nullable=False)
    monthly_fee_charge_id: Mapped[int] = mapped_column(ForeignKey("monthly_fee_charges.id"), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # Accounting date follows the receipt date of the payment being allocated.
    accounting_date: Mapped[str | None] = mapped_column(String(10))

class FeeAdjustment(Base):
    __tablename__ = "fee_adjustments"
    __table_args__ = (CheckConstraint("amount >= 0 AND amount <= 9999999999.99", name="ck_adjustment_amount"), CheckConstraint("adjustment_type IN ('DISCOUNT','WAIVER','CORRECTION')", name="ck_adjustment_type"), Index("ix_adjustments_assignment", "student_fee_assignment_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_fee_assignment_id: Mapped[int] = mapped_column(ForeignKey("student_fee_assignments.id"), nullable=False)
    monthly_fee_charge_id: Mapped[int | None] = mapped_column(ForeignKey("monthly_fee_charges.id"))
    adjustment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # Accounting date follows the accounting month of the adjusted charge.
    accounting_date: Mapped[str | None] = mapped_column(String(10))
