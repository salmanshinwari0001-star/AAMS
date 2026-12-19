"""Database persistence, backup/restore and file-backed operational tests."""
import sqlite3
from contextlib import closing
from datetime import date

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import sessionmaker

from app import administrator_service as admins
from app import (
    backup_service,
    fee_service,
    finance_service,
    student_relations,
    student_service,
)
from app.database import _TRIGGERS, Base, install_financial_guards
from app.finance_models import (
    FinancialCloseSnapshot,
    FinancialCorrection,
    FinancialPeriod,
)
from app.models import AuditLog
from app.student_service import save_student


def _file_engine(path):
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for statement in _TRIGGERS:
            connection.exec_driver_sql(statement)
        install_financial_guards(connection)
    return engine


def test_records_survive_reopening_file_database(tmp_path):
    """Create, edit, relate and reload data through a fresh engine/session."""
    db_path = tmp_path / "ams.db"
    engine = _file_engine(db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    original = (student_service.SessionLocal, student_relations.SessionLocal)
    student_service.SessionLocal = factory
    student_relations.SessionLocal = factory
    try:
        student_id, code = save_student({"first_name": "Persist", "father_name": "Test", "admission_date": "2026-01-01"})
        save_student({"first_name": "Persist", "last_name": "Edited", "father_name": "Test", "admission_date": "2026-01-01"}, student_id)
        guardian = student_relations.create_guardian("Guardian", "0700000001")
        student_relations.link_guardian(student_id, guardian, "Father", True)
        program = student_relations.create_program("English")
        student_relations.enroll_student(student_id, program, "2026-01-01")
    finally:
        student_service.SessionLocal, student_relations.SessionLocal = original
        engine.dispose()

    reopened = _file_engine(db_path)
    try:
        with reopened.connect() as connection:
            row = connection.execute(text("SELECT student_code, first_name, last_name FROM students")).one()
            assert row.student_code == code and row.first_name == "Persist" and row.last_name == "Edited"
            assert connection.execute(text("SELECT COUNT(*) FROM student_guardians WHERE student_id=:s AND is_primary=1"), {"s": student_id}).scalar_one() == 1
            assert connection.execute(text("SELECT COUNT(*) FROM student_enrollments WHERE student_id=:s AND program_id=:p"), {"s": student_id, "p": program}).scalar_one() == 1
            actions = [r[0] for r in connection.execute(text("SELECT action FROM student_audit_logs ORDER BY log_id")).all()]
            assert "CREATE" in actions and "UPDATE" in actions and "ENROLL" in actions
            assert connection.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        reopened.dispose()


def test_backup_restore_preserves_closed_month_corrections_and_audit(tmp_path, monkeypatch):
    """A full backup/restore round trip keeps closing snapshots, corrections and triggers."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "ams.db"
    (data_dir / "photos" / "students").mkdir(parents=True)
    (data_dir / "photos" / "students" / "student-1.jpg").write_bytes(b"jpeg-bytes")

    engine = _file_engine(db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    original = {m: m.SessionLocal for m in (finance_service, admins)}
    finance_service.SessionLocal = factory
    admins.SessionLocal = factory
    try:
        admins.create_administrator("director", "Correct-Horse-1")
        account = finance_service.create_financial_account("Cash box", "CASH", "500", "2026-01-01")
        period = finance_service.create_financial_period("2026-01-01", "2026-01-31")
        finance_service.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")
        finance_service.submit_period_for_review(period, "tester")
        finance_service.close_financial_period(period, 1, "director")
        finance_service.create_financial_period("2026-02-01", "2026-02-28")
        finance_service.post_financial_correction(
            "OTHER_INCOME", 1, "OTHER_INCOME", "-10.00", reason="Overstated",
            approved_by="Accountant", posted_on="2026-02-05", username="director", password="Correct-Horse-1",
        )
        finance_service.reopen_financial_period(period, "director", "Correct-Horse-1", "Add missed bill")
        with factory() as db:
            expected = {
                "snapshots": db.query(FinancialCloseSnapshot).count(),
                "corrections": db.query(FinancialCorrection).count(),
                "period_status": db.get(FinancialPeriod, period).status,
                "audit": db.query(AuditLog).count(),
            }
    finally:
        for module, value in original.items():
            module.SessionLocal = value
        engine.dispose()

    monkeypatch.setattr(backup_service, "DATA_DIR", data_dir)
    monkeypatch.setattr(backup_service, "DB_PATH", db_path)
    archive = backup_service.create_backup(tmp_path / "ams-backup.zip")
    assert archive.is_file()
    # Simulate data loss/corruption after the backup.
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute("DELETE FROM financial_periods")
        connection.execute("UPDATE other_income SET amount_minor=1")
        connection.commit()
    (data_dir / "photos" / "students" / "student-1.jpg").unlink()
    backup_service.restore_backup(archive)
    assert (data_dir / "photos" / "students" / "student-1.jpg").read_bytes() == b"jpeg-bytes"

    restored = _file_engine(db_path)
    try:
        with restored.connect() as connection:
            assert connection.execute(text("SELECT COUNT(*) FROM financial_close_snapshots")).scalar_one() == expected["snapshots"]
            assert connection.execute(text("SELECT COUNT(*) FROM financial_corrections")).scalar_one() == expected["corrections"]
            assert connection.execute(text("SELECT status FROM financial_periods WHERE period_id=:p"), {"p": period}).scalar_one() == expected["period_status"]
            assert connection.execute(text("SELECT COUNT(*) FROM student_audit_logs")).scalar_one() == expected["audit"]
            assert connection.execute(text("SELECT amount_minor FROM other_income")).scalar_one() == 10000
            assert connection.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
            guard = connection.execute(text(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND name='trg_lock_expenses_update'"
            )).scalar_one_or_none()
            assert guard is not None
    finally:
        restored.dispose()


def test_backup_rejects_archive_without_database(tmp_path, monkeypatch):
    import zipfile
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "ams.db").write_bytes(b"")
    monkeypatch.setattr(backup_service, "DATA_DIR", data_dir)
    monkeypatch.setattr(backup_service, "DB_PATH", data_dir / "ams.db")
    archive = tmp_path / "empty.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("photos/students/a.jpg", "x")
    with pytest.raises(backup_service.BackupError):
        backup_service.restore_backup(archive)


def test_duplicate_receipt_and_foreign_key_violations_are_rejected(tmp_path):
    """Database constraints prevent duplicate receipts and orphan links."""
    engine = _file_engine(tmp_path / "constraints.db")
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) VALUES ('ADE-2026-0001','A','B','2026-01-01','Active','x','x')"))
            connection.execute(text("INSERT INTO payments(receipt_no, student_id, paid_at, amount_received, payment_method, is_void) VALUES ('R-1', 1, '2026-01-01 10:00:00.000000', 10, 'CASH', 0)"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("INSERT INTO payments(receipt_no, student_id, paid_at, amount_received, payment_method, is_void) VALUES ('R-1', 1, '2026-01-02 10:00:00.000000', 20, 'CASH', 0)"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("INSERT INTO payments(receipt_no, student_id, paid_at, amount_received, payment_method, is_void) VALUES ('R-2', 999, '2026-01-02 10:00:00.000000', 20, 'CASH', 0)"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) VALUES ('ADE-2026-0001','Dup','Code','2026-01-01','Active','x','x')"))
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text("DELETE FROM payments WHERE receipt_no='R-1'"))
    finally:
        engine.dispose()


def test_fee_and_finance_workflow_persists_consistent_balances(tmp_path):
    """End-to-end fee payment, cancellation/void, and financial summary consistency."""
    engine = _file_engine(tmp_path / "workflow.db")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    modules = [student_service, student_relations, fee_service, finance_service, admins]
    original = {m: m.SessionLocal for m in modules}
    for module in modules:
        module.SessionLocal = factory
    try:
        student_id, _ = save_student({"first_name": "Ledger", "father_name": "Student", "admission_date": "2026-01-01"})
        year = fee_service.create_academic_year("AY-2026", date(2026, 1, 1), date(2027, 1, 1))
        plan = fee_service.create_fee_plan(year, "Standard")
        fee_service.add_fee_component(plan, "Tuition", "100.00")
        assignment = fee_service.assign_plan(student_id, plan, 1, 2)
        assert fee_service.generate_monthly_charges(assignment, 2026) == 2
        assert fee_service.generate_monthly_charges(assignment, 2026) == 0  # idempotent
        from app.fee_models import MonthlyFeeCharge
        with factory() as db:
            charges = db.scalars(select(MonthlyFeeCharge).where(
                MonthlyFeeCharge.student_fee_assignment_id == assignment).order_by(MonthlyFeeCharge.billing_month)).all()
            first_charge = charges[0].id
            second_charge = charges[1].id
        payment_id, receipt = fee_service.record_payment(student_id, "150.00", {first_charge: "100.00", second_charge: "50.00"})
        assert receipt.startswith("AMS-")
        assert fee_service.charge_status(first_charge)["status"] == "Paid"
        assert fee_service.charge_status(second_charge)["status"] == "Partial"
        second_payment, _ = fee_service.record_payment(student_id, "25.00", {second_charge: "25.00"})
        from app.administrator_service import create_administrator
        create_administrator("director", "Correct-Horse-1")
        fee_service.void_payment(second_payment, actor="director", reason="test void",
                                 admin_username="director", admin_password="Correct-Horse-1")
        assert fee_service.charge_status(second_charge)["balance"] == fee_service.Decimal("50.00")
        summary = fee_service.student_balance_summary(student_id, year)
        assert summary["charges"] == 200 and summary["paid"] == 150 and summary["balance"] == 50
        assert fee_service.monthly_ledger(year, 2)["rows"][0]["status"] == "Partial"
        assert fee_service.student_unapplied_credit(student_id) == 0

        # Reconcile the real receipt to a cash account and verify finance summary.
        # Receipts are dated today, so the financial period covers the current month.
        today = date.today()
        month_start = today.replace(day=1)
        next_month = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        month_end = date.fromordinal(next_month.toordinal() - 1)
        account = finance_service.create_financial_account("Cash box", "CASH", "0", month_start.isoformat())
        period = finance_service.create_financial_period(month_start.isoformat(), month_end.isoformat())
        finance_service.record_fee_payment_movement(payment_id, account, "tester")
        finance_service.submit_period_for_review(period, "tester")
        # The administrator created to authorize the receipt void also closes the period.
        finance_service.close_financial_period(period, 1, "director")
        overview = finance_service.financial_summary(month_start.isoformat(), month_end.isoformat())
        assert overview["fee_income_minor"] == 15000
    finally:
        for module, value in original.items():
            module.SessionLocal = value
        engine.dispose()
