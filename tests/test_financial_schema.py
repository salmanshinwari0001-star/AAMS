import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

import app.academic_models
import app.fee_models
import app.models  # noqa: F401
from app import finance_models, finance_service
from app.database import Base, install_financial_guards
from app.migration_service import (
    _migration_2_teacher_commission,
    _migration_3_fee_assignment_enrollment,
    _migration_4_enrollment_fee_uniqueness,
    _migration_6_fee_plan_versions,
    upgrade_database,
)


def test_financial_tables_use_integer_money_and_preserve_references():
    assert "fee_refunds" in Base.metadata.tables
    assert "salary_payments" in Base.metadata.tables
    assert "financial_closes" in Base.metadata.tables
    assert "cash_movements" in Base.metadata.tables
    for table in (finance_models.Refund.__table__, finance_models.Expense.__table__, finance_models.CashMovement.__table__):
        money_columns = [c for c in table.columns if c.name.endswith("_minor")]
        assert money_columns
        assert all("INTEGER" in str(c.type).upper() for c in money_columns)


def test_additive_schema_migration_is_versioned_and_idempotent():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine) == 11
        assert upgrade_database(engine) == 11
        inspector = inspect(engine)
        names = set(inspector.get_table_names())
        assert {"schema_migration_versions", "financial_periods", "teacher_salaries", "financial_closes",
                "fee_plan_families", "financial_period_reopens", "financial_close_snapshots",
                "financial_corrections", "student_leaves"} <= names
        with engine.connect() as connection:
            assert connection.execute(text("select count(*) from schema_migration_versions")).scalar_one() == 11
    finally:
        engine.dispose()


def test_migration_7_adds_period_closing_columns_and_preserves_legacy_close():
    engine = create_engine("sqlite:///:memory:")
    try:
        upgrade_database(engine, target_version=6)
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO administrator_accounts(admin_id, username, password_hash, created_at, password_changed_at, failed_attempts) VALUES (1,'admin','xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx','2026-01-01','2026-01-01',0)"))
            connection.execute(text("INSERT INTO financial_periods(period_start, period_end, status) VALUES ('2026-01-01','2026-01-31','CLOSED')"))
            connection.execute(text("""INSERT INTO financial_closes(period_id, admin_id, closed_at, fee_income_minor, refunds_minor,
                other_income_minor, expenses_minor, salary_minor, receivable_minor, payable_minor, cash_minor, bank_minor,
                profit_loss_minor, source_hash) VALUES (1, 1, '2026-02-01T00:00:00+00:00', 100, 0, 0, 0, 0, 0, 0, 100, 0, 100, 'abc')"""))
        assert upgrade_database(engine) == 11
        with engine.connect() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(financial_periods)")}
            assert {"reopen_count", "closed_at", "reopened_at"} <= columns
            period = connection.execute(text("SELECT reopen_count, closed_at FROM financial_periods WHERE period_id=1")).one()
            assert period.reopen_count == 0 and period.closed_at == "2026-02-01T00:00:00+00:00"
            snapshot = connection.execute(text("SELECT generation, source_hash, fee_income_minor FROM financial_close_snapshots WHERE period_id=1")).one()
            assert snapshot.generation == 1 and snapshot.source_hash == "abc" and snapshot.fee_income_minor == 100
    finally:
        engine.dispose()


def test_migration_11_refreshes_accounting_date_guards_without_rewriting_history(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    try:
        upgrade_database(engine, target_version=10)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO financial_periods(period_start, period_end, status) "
                "VALUES ('2026-01-01', '2026-01-31', 'CLOSED')"
            ))
            connection.execute(text(
                "INSERT INTO student_audit_logs(student_id, action, changed_fields, action_date, actor) "
                "VALUES (NULL, 'KEEP_HISTORY', 'unchanged', '2026-02-01', 'tester')"
            ))
            # This legacy state is precisely the case requiring human review:
            # the migration must preserve it and expose it through the diagnostic.
            connection.execute(text(
                "INSERT INTO fee_refunds(payment_id, amount_minor, reason, status, created_at) "
                "VALUES (1, 500, 'Legacy paid refund without date', 'PAID', '2026-02-01T00:00:00')"
            ))
            # Simulate v10's stale definitions so the versioned migration proves
            # that CREATE TRIGGER IF NOT EXISTS cannot leave the old source behind.
            connection.exec_driver_sql("""CREATE TRIGGER trg_lock_monthly_fee_charges_insert
                BEFORE INSERT ON monthly_fee_charges
                WHEN EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                    AND date(NEW.created_at) BETWEEN p.period_start AND p.period_end)
                BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END""")
            connection.exec_driver_sql("""CREATE TRIGGER trg_lock_payment_allocations_insert
                BEFORE INSERT ON payment_allocations
                WHEN EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                    AND date(NEW.created_at) BETWEEN p.period_start AND p.period_end)
                BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END""")
            connection.exec_driver_sql("""CREATE TRIGGER trg_lock_teacher_salaries_insert
                BEFORE INSERT ON teacher_salaries
                WHEN EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                    AND date(NEW.calculated_at) BETWEEN p.period_start AND p.period_end)
                BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END""")

        assert upgrade_database(engine) == 11
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT status FROM financial_periods WHERE period_id=1"
            )).scalar_one() == "CLOSED"
            assert connection.execute(text(
                "SELECT changed_fields FROM student_audit_logs WHERE action='KEEP_HISTORY'"
            )).scalar_one() == "unchanged"
            assert connection.execute(text(
                "SELECT COUNT(*) FROM schema_migration_versions WHERE version=11"
            )).scalar_one() == 1
            charge_sql = connection.execute(text(
                "SELECT lower(sql) FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_lock_monthly_fee_charges_insert'"
            )).scalar_one()
            allocation_sql = connection.execute(text(
                "SELECT lower(sql) FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_lock_payment_allocations_insert'"
            )).scalar_one()
            salary_sql = connection.execute(text(
                "SELECT lower(sql) FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_lock_teacher_salaries_insert'"
            )).scalar_one()
            assert "new.due_date" in charge_sql and "new.created_at" not in charge_sql
            assert "pay.paid_at" in allocation_sql and "new.created_at" not in allocation_sql
            assert "new.period_id" in salary_sql and "financial_periods" in salary_sql

        monkeypatch.setattr(
            finance_service, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False),
        )
        assert finance_service.find_paid_refunds_missing_paid_at() == [1]
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text(
                "UPDATE fee_refunds SET reason='rewritten' WHERE refund_id=1"
            ))
        with engine.connect() as connection:
            legacy_refund = connection.execute(text(
                "SELECT status, paid_at, reason FROM fee_refunds WHERE refund_id=1"
            )).one()
            assert legacy_refund.status == "PAID"
            assert legacy_refund.paid_at is None
            assert legacy_refund.reason == "Legacy paid refund without date"
    finally:
        engine.dispose()


def test_migrations_add_missing_columns_without_recreating_legacy_tables():
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE teachers (teacher_id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE student_enrollments (enrollment_id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE student_fee_assignments (id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, academic_year_id INTEGER NOT NULL, is_active INTEGER NOT NULL)")
            _migration_2_teacher_commission(connection)
            _migration_3_fee_assignment_enrollment(connection)
            _migration_4_enrollment_fee_uniqueness(connection)
            teacher_columns = {column[1] for column in connection.exec_driver_sql("PRAGMA table_info(teachers)")}
            assignment_columns = {column[1] for column in connection.exec_driver_sql("PRAGMA table_info(student_fee_assignments)")}
            assert "commission_basis_points" in teacher_columns
            assert "enrollment_id" in assignment_columns
            assert connection.exec_driver_sql("SELECT COUNT(*) FROM student_fee_assignments").scalar_one() == 0
    finally:
        engine.dispose()


def test_fee_plan_migration_preserves_legacy_ids_and_creates_one_family_per_plan():
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE academic_years (id INTEGER PRIMARY KEY, start_date DATE, end_date DATE)")
            connection.exec_driver_sql("CREATE TABLE fee_plans (id INTEGER PRIMARY KEY, academic_year_id INTEGER, name TEXT)")
            connection.exec_driver_sql("CREATE TABLE student_fee_assignments (id INTEGER PRIMARY KEY, student_id INTEGER, academic_year_id INTEGER, is_active INTEGER)")
            connection.exec_driver_sql("INSERT INTO academic_years VALUES (7,'2026-01-01','2026-12-31')")
            connection.exec_driver_sql("INSERT INTO fee_plans VALUES (21,7,'Legacy fees')")
            _migration_6_fee_plan_versions(connection)
            row=connection.execute(text("SELECT id,family_id,version_no,effective_from,effective_to FROM fee_plans WHERE id=21")).one()
            assert row.id==21 and row.family_id is not None and row.version_no==1
            assert str(row.effective_from)=="2026-01-01" and str(row.effective_to)=="2026-12-31"
    finally:
        engine.dispose()


def test_closed_financial_period_blocks_backdated_expense_at_database_layer():
    engine = create_engine("sqlite:///:memory:")
    try:
        upgrade_database(engine)
        with engine.begin() as connection:
            install_financial_guards(connection)
            connection.execute(text("INSERT INTO financial_periods(period_start,period_end,status) VALUES ('2026-01-01','2026-01-31','CLOSED')"))
            connection.execute(text("INSERT INTO expense_categories(code,name,is_active) VALUES ('RENT','Rent',1)"))
            try:
                connection.execute(text("""INSERT INTO expenses(category_id,incurred_on,description,amount_minor,status,created_at)
                    VALUES (1,'2026-01-15','Rent',100,'APPROVED','2026-01-15T10:00:00')"""))
            except DBAPIError:
                pass
            else:
                raise AssertionError("A backdated expense was accepted in a closed period.")
    finally:
        engine.dispose()
