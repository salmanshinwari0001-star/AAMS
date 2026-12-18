"""Schema migration 9: teacher management upgrade from a v8 database."""
from sqlalchemy import create_engine, inspect, text

import app.academic_models
import app.fee_models
import app.finance_models
import app.models  # noqa: F401
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database


def test_migration_9_adds_teacher_tables_columns_and_backfills_rates():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine, target_version=8) == 8
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO teachers(teacher_id, teacher_code, first_name, joining_date, status, "
                "commission_basis_points, created_at, updated_at) VALUES "
                "(1, 'TCH-0001', 'Legacy', '2026-01-01', 'Active', 2500, '2026-01-01T00:00:00', "
                "'2026-01-01T00:00:00')"))
            connection.execute(text(
                "INSERT INTO administrator_accounts(admin_id, username, password_hash, created_at, "
                "password_changed_at, failed_attempts) VALUES (1, 'director', "
                "'0123456789abcdef0123456789abcdef', '2026-01-01', '2026-01-01', 0)"))
            connection.execute(text(
                "INSERT INTO financial_periods(period_id, period_start, period_end, status) "
                "VALUES (1, '2026-01-01', '2026-01-31', 'OPEN')"))
            connection.execute(text(
                "INSERT INTO financial_accounts(account_id, account_name, account_type, "
                "currency_code, opening_balance_minor, opening_date, is_active) VALUES "
                "(1, 'Cash box', 'CASH', 'AFN', 0, '2026-01-01', 1)"))
            connection.execute(text(
                "INSERT INTO teacher_salaries(salary_id, teacher_id, period_id, "
                "commission_basis_points, gross_commission_minor, fine_minor, adjustment_minor, "
                "net_salary_minor, status, calculated_at) VALUES "
                "(1, 1, 1, 2500, 30000, 0, 0, 30000, 'APPROVED', '2026-01-31T00:00:00')"))
            connection.execute(text(
                "INSERT INTO salary_payments(salary_payment_id, salary_id, account_id, receipt_no, "
                "amount_minor, paid_at, payment_method, status, created_at) VALUES "
                "(1, 1, 1, 'LEG-1', 10000, '2026-01-31T10:00:00', 'CASH', 'CONFIRMED', "
                "'2026-01-31T10:00:00')"))
        assert upgrade_database(engine) == 11
        inspector = inspect(engine)
        names = set(inspector.get_table_names())
        assert {"teacher_commission_rates", "teacher_qualifications", "teacher_documents",
                "teacher_leaves", "teacher_salary_lines", "teacher_salary_adjustments",
                "student_leaves"} <= names
        teacher_columns = {col["name"] for col in inspector.get_columns("teachers")}
        assert {"gender", "date_of_birth", "email", "national_id", "province", "district",
                "education_level", "employment_type", "emergency_contact_name",
                "emergency_contact_phone", "notes"} <= teacher_columns
        assignment_columns = {col["name"] for col in inspector.get_columns(
            "offering_teacher_assignments")}
        assert "commission_basis_points" in assignment_columns
        salary_columns = {col["name"] for col in inspector.get_columns("teacher_salaries")}
        assert {"void_reason", "voided_at", "voided_by", "approved_at"} <= salary_columns
        payment_columns = {col["name"] for col in inspector.get_columns("salary_payments")}
        assert {"void_reason", "voided_at", "voided_by"} <= payment_columns
        with engine.connect() as connection:
            salary = connection.execute(text(
                "SELECT status, gross_commission_minor, net_salary_minor FROM teacher_salaries "
                "WHERE salary_id=1")).one()
            assert tuple(salary) == ("APPROVED", 30000, 30000)
            payment = connection.execute(text(
                "SELECT amount_minor, status FROM salary_payments WHERE salary_payment_id=1")).one()
            assert tuple(payment) == (10000, "CONFIRMED")
            rate = connection.execute(text(
                "SELECT commission_basis_points, effective_from, created_by "
                "FROM teacher_commission_rates WHERE teacher_id=1")).one()
            assert tuple(rate) == (2500, "2026-01-01", "Migration 9")
            # The widened CHECK now allows PARTIALLY_PAID and VOID.
            connection.execute(text(
                "UPDATE teacher_salaries SET status='PARTIALLY_PAID' WHERE salary_id=1"))
            connection.execute(text(
                "UPDATE teacher_salaries SET status='APPROVED' WHERE salary_id=1"))
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 11
        with engine.connect() as connection:
            count = connection.execute(text(
                "SELECT COUNT(*) FROM teacher_commission_rates")).scalar_one()
            assert count == 1  # migration is idempotent and does not duplicate the backfill
    finally:
        engine.dispose()


def test_migration_9_is_a_noop_on_fresh_databases():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine) == 11
        inspector = inspect(engine)
        assert "teacher_salary_lines" in inspector.get_table_names()
        assert "student_leaves" in inspector.get_table_names()
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT COUNT(*) FROM schema_migration_versions WHERE version=9")).scalar_one() == 1
            assert connection.execute(text(
                "SELECT COUNT(*) FROM schema_migration_versions WHERE version=10")).scalar_one() == 1
            assert connection.execute(text(
                "SELECT COUNT(*) FROM schema_migration_versions WHERE version=11")).scalar_one() == 1
    finally:
        engine.dispose()
