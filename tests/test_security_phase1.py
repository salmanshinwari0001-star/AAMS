# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Comprehensive Phase 1 tests: auth, session lifecycle, service guards, audit log, backup/restore & v11 migration."""
from __future__ import annotations

import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app import administrator_service as admins
from app import audit_service as audit
from app import backup_service as backups
from app import database
from app import finance_service as finance
from app import payroll_service as payroll
from app import student_service as students
from app.academic_models import Administrator
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database
from app.models import AuditLog


def _make_admin(username="admin", password="StrongPassword!123"):
    return admins.create_administrator(username, password, actor="setup")


def test_admin_hashing_and_login_audit_lifecycle():
    admin_id = _make_admin()
    with database.SessionLocal() as db:
        admin = db.get(Administrator, admin_id)
    assert admin is not None
    assert "StrongPassword!123" not in admin.password_hash
    assert admin.password_hash.startswith("pbkdf2_sha256$")

    with pytest.raises(admins.AdministrationError, match="(?i)incorrect|invalid"):
        admins.login("admin", "WrongPassword")
    assert not admins.is_authenticated()

    session = admins.login("admin", "StrongPassword!123")
    assert admins.is_authenticated()
    assert session.username == "admin"
    assert session.admin_id == admin_id

    admins.logout()
    assert not admins.is_authenticated()

    rows = audit.query_audit_logs(limit=50)
    actions = [r.action_type or r.action for r in rows]
    assert "ADMINISTRATOR_LOGIN_FAILED" in actions
    assert "ADMINISTRATOR_LOGIN" in actions
    assert "ADMINISTRATOR_LOGOUT" in actions
    for row in rows:
        blob = " ".join(str(x or "") for x in (row.description, row.reason, row.changed_fields))
        assert "StrongPassword!123" not in blob
        assert "WrongPassword" not in blob


def test_admin_lockout_after_repeated_failures():
    _make_admin()
    for _ in range(admins.MAX_FAILED_ATTEMPTS):
        with pytest.raises(admins.AdministrationError):
            admins.login("admin", "BadPass999")
    with pytest.raises(admins.AdministrationError, match="locked"):
        admins.login("admin", "StrongPassword!123")
    denied_logs = audit.query_audit_logs(result="DENIED")
    assert any("locked" in (r.description or "").lower() for r in denied_logs)


def test_password_change_and_session_idle_timeout():
    _make_admin()
    admins.login("admin", "StrongPassword!123")
    admins.update_security_settings(session_timeout_minutes=5)
    assert admins.get_security_settings()["session_timeout_minutes"] == 5

    # Simulate idle timeout expiring the in-memory session.
    sess = admins.current_session()
    assert sess is not None
    old_time = datetime.now(timezone.utc) - timedelta(minutes=10)
    admins._active_session = admins.AdministratorSession(
        token=sess.token,
        admin_id=sess.admin_id,
        username=sess.username,
        login_at=sess.login_at,
        last_activity_at=old_time,
        timeout_minutes=5,
    )
    assert not admins.is_authenticated()
    with pytest.raises(admins.AdministrationError, match="(?i)login|sign in|session|auth|expired"):
        admins.require_authenticated_session(action="SENSITIVE_ACTION")

    # Change password after re-authenticating.
    admins.login("admin", "StrongPassword!123")
    with pytest.raises(admins.AdministrationError, match="(?i)incorrect|invalid"):
        admins.change_administrator_password("WrongOldPass", "NewStrongPass!456")
    admins.change_administrator_password("StrongPassword!123", "NewStrongPass!456")
    with pytest.raises(admins.AdministrationError):
        admins.login("admin", "StrongPassword!123")
    admins.login("admin", "NewStrongPass!456")
    assert admins.is_authenticated()


def test_service_layer_authorization_blocks_unauthorized_actions():
    _make_admin()
    admins.set_session_enforcement(True)

    # Without active session, all sensitive operations fail cleanly and log DENIED.
    with pytest.raises(admins.AdministrationError):
        finance.approve_refund(1, 1, 1, "2026-01-15T00:00:00Z", [(1, "10.00")])
    with pytest.raises(admins.AdministrationError):
        finance.close_financial_period(1, 1)
    with pytest.raises(admins.AdministrationError):
        finance.approve_expense(1, 1)
    with pytest.raises(admins.AdministrationError):
        payroll.approve_salary(1, 1)
    with pytest.raises(admins.AdministrationError):
        payroll.decide_salary_adjustment(1, "APPROVED", 1)
    with pytest.raises(admins.AdministrationError):
        students.deactivate_student(1)
    with pytest.raises(admins.AdministrationError):
        finance.post_financial_correction(
            "EXPENSE", 1, "EXPENSES", "10.00",
            posted_on="2026-02-01", reason="fix", approved_by="director",
        )

    denied = audit.query_audit_logs(result="DENIED", limit=50)
    assert len(denied) >= 6

    # *_authorized functions ALWAYS enforce auth even if enforcement flag is disabled.
    admins.set_session_enforcement(False)
    with pytest.raises(admins.AdministrationError):
        finance.approve_refund_authorized(1, 1, "2026-01-15T00:00:00Z", [(1, "10.00")])
    with pytest.raises(admins.AdministrationError):
        payroll.approve_salary_authorized(1)
    with pytest.raises(admins.AdministrationError):
        backups.create_backup_authorized("/tmp/should-not-exist.zip")
    with pytest.raises(admins.AdministrationError):
        backups.restore_backup_authorized("/tmp/should-not-exist.zip")
    with pytest.raises(admins.AdministrationError):
        admins.update_security_settings(session_timeout_minutes=20)


def test_student_save_structured_audit_and_immutability_and_csv_safety(tmp_path):
    admin_id = _make_admin()
    admins.login("admin", "StrongPassword!123")
    sid, code = students.save_student({
        "first_name": "Ahmad",
        "father_name": "Karim",
        "admission_date": "2026-02-01",
    })
    assert sid and code
    rows = audit.query_audit_logs(entity_type="students")
    assert rows
    row = rows[0]
    assert row.administrator_id == admin_id
    assert row.action_type == "CREATE_STUDENT"
    assert row.entity_id == str(sid)
    assert row.result == "SUCCESS"
    assert row.source_module == "student_service"

    # Append-only trigger blocks UPDATE and DELETE.
    with pytest.raises(IntegrityError), database.SessionLocal.begin() as db:
        db.execute(text("UPDATE student_audit_logs SET description='tampered' WHERE log_id=:i"), {"i": row.log_id})
    with pytest.raises(IntegrityError), database.SessionLocal.begin() as db:
        db.execute(text("DELETE FROM student_audit_logs WHERE log_id=:i"), {"i": row.log_id})

    # Secret redaction works for API keys and passwords.
    redacted = audit.sanitize_log_text("api_key=sk-1234567890abcdef password=secretvalue")
    assert "sk-1234567890abcdef" not in redacted
    assert "secretvalue" not in redacted

    # CSV export neutralizes spreadsheet formula injection.
    audit.log_audit(
        action="TEST_CSV",
        description="=cmd|' /C calc'!A0",
        result="SUCCESS",
        source_module="test",
    )
    csv_path = tmp_path / "audit.csv"
    audit.export_audit_csv(audit.query_audit_logs(limit=20), csv_path)
    content = csv_path.read_text(encoding="utf-8")
    assert "'=cmd|" in content


def _setup_backup_sandbox(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "ams.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE students_demo (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO students_demo VALUES (1, 'Original Student')")
        conn.execute("CREATE TABLE schema_migration_versions (version INTEGER PRIMARY KEY, applied_at TEXT)")
        conn.execute(
            "INSERT INTO schema_migration_versions VALUES (?, '2026-12-01')",
            (CURRENT_SCHEMA_VERSION,),
        )
        conn.commit()
    (data / "photos" / "students").mkdir(parents=True)
    (data / "photos" / "students" / "s1.jpg").write_bytes(b"student-photo-bytes")
    (data / "audio" / "sessions").mkdir(parents=True)
    (data / "audio" / "sessions" / "a1.wav").write_bytes(b"audio-bytes")
    (data / "teachers" / "documents").mkdir(parents=True)
    (data / "teachers" / "documents" / "t1.pdf").write_bytes(b"teacher-doc-bytes")
    (data / "ai_config.json").write_text('{"provider":"ollama"}', encoding="utf-8")
    (data / "ai_secrets.json").write_text('{"openai_api_key":"sk-MUST-NOT-BACKUP"}', encoding="utf-8")

    monkeypatch.setattr(backups, "DATA_DIR", data)
    monkeypatch.setattr(backups, "DB_PATH", db_path)
    return data, db_path


def test_complete_backup_includes_all_media_excludes_secrets_and_records_history(tmp_path, monkeypatch):
    data, db_path = _setup_backup_sandbox(tmp_path, monkeypatch)
    archive = backups.create_backup(tmp_path / "full-backup.zip")
    assert archive.is_file()

    with zipfile.ZipFile(archive, "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "data/ams.db" in names
        assert "photos/students/s1.jpg" in names
        assert "audio/sessions/a1.wav" in names
        assert "teachers/documents/t1.pdf" in names
        assert "metadata/ai_config.json" in names
        assert not any("ai_secrets" in n for n in names)
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["manifest_version"] == backups.MANIFEST_VERSION
        assert manifest["schema_version"] == CURRENT_SCHEMA_VERSION
        assert manifest["db_sha256"]

    info = backups.inspect_backup(archive)
    assert info["manifest_present"] is True
    assert info["schema_version"] == CURRENT_SCHEMA_VERSION
    assert info["file_count"] >= 5

    history = backups.list_backup_history(limit=10)
    assert history and history[0].action == "BACKUP" and history[0].status == "SUCCESS"

    # Modify live data & remove teacher document, then restore cleanly.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE students_demo SET name='Mutated'")
        conn.commit()
    (data / "teachers" / "documents" / "t1.pdf").unlink()
    (data / "ai_config.json").write_text('{"provider":"other"}', encoding="utf-8")

    backups.restore_backup(archive)
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT name FROM students_demo WHERE id=1").fetchone()[0] == "Original Student"
    assert (data / "photos" / "students" / "s1.jpg").read_bytes() == b"student-photo-bytes"
    assert (data / "audio" / "sessions" / "a1.wav").read_bytes() == b"audio-bytes"
    assert (data / "teachers" / "documents" / "t1.pdf").read_bytes() == b"teacher-doc-bytes"
    assert json.loads((data / "ai_config.json").read_text(encoding="utf-8")) == {"provider": "ollama"}
    # Existing secret file is untouched!
    assert "sk-MUST-NOT-BACKUP" in (data / "ai_secrets.json").read_text(encoding="utf-8")


def test_corrupted_future_schema_and_malicious_archives_rejected(tmp_path, monkeypatch):
    _setup_backup_sandbox(tmp_path, monkeypatch)
    good = backups.create_backup(tmp_path / "good.zip")

    # 1. Corrupt photo bytes inside valid archive -> SHA-256 mismatch.
    corrupt = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(good, "r") as src, zipfile.ZipFile(corrupt, "w") as dst:
        for item in src.infolist():
            payload = src.read(item.filename)
            if item.filename == "photos/students/s1.jpg":
                payload = b"corrupted!"
            dst.writestr(item, payload)
    with pytest.raises(backups.BackupError, match="(?i)checksum|hash|corrupt|mismatch|size"):
        backups.inspect_backup(corrupt)

    # 2. Future schema version rejected.
    future = tmp_path / "future.zip"
    with zipfile.ZipFile(good, "r") as src, zipfile.ZipFile(future, "w") as dst:
        for item in src.infolist():
            payload = src.read(item.filename)
            if item.filename == "manifest.json":
                mf = json.loads(payload.decode("utf-8"))
                mf["schema_version"] = CURRENT_SCHEMA_VERSION + 5
                payload = json.dumps(mf).encode("utf-8")
            dst.writestr(item, payload)
    with pytest.raises(backups.BackupError, match="newer"):
        backups.inspect_backup(future)

    # 3. Absolute path rejected.
    abs_zip = tmp_path / "abs.zip"
    with zipfile.ZipFile(abs_zip, "w") as zf:
        zf.writestr("/etc/passwd", "nope")
    with pytest.raises(backups.BackupError):
        backups.inspect_backup(abs_zip)

    # 4. Symlink entry rejected.
    sym_zip = tmp_path / "sym.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("photos/link")
        info.external_attr = (0o120777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(backups.BackupError, match="(?i)symlink|unsafe"):
        backups.inspect_backup(sym_zip)

    # 5. Zip-bomb compression ratio rejected.
    bomb_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("photos/huge.bin", b"\x00" * (2 * 1024 * 1024))
    with pytest.raises(backups.BackupError, match="(?i)ratio|large|bomb"):
        backups.inspect_backup(bomb_zip)


def test_restore_failure_rolls_back_db_and_media_consistently(tmp_path, monkeypatch):
    data, db_path = _setup_backup_sandbox(tmp_path, monkeypatch)
    archive = backups.create_backup(tmp_path / "snapshot.zip")

    # Mutate live DB and media before attempting a failing restore.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE students_demo SET name='Live Current'")
        conn.commit()
    (data / "photos" / "students" / "s1.jpg").write_bytes(b"live-photo")
    (data / "teachers" / "documents" / "t1.pdf").write_bytes(b"live-teacher-doc")

    with pytest.raises(backups.BackupError, match="Simulated failure"):
        backups.restore_backup(archive, _inject_failure_after_db=True)

    # BOTH database AND media were rolled back cleanly!
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT name FROM students_demo WHERE id=1").fetchone()[0] == "Live Current"
    assert (data / "photos" / "students" / "s1.jpg").read_bytes() == b"live-photo"
    assert (data / "teachers" / "documents" / "t1.pdf").read_bytes() == b"live-teacher-doc"
    assert not (data / backups.RECOVERY_JOURNAL_NAME).exists()

    hist = backups.list_backup_history(limit=5)
    assert any(h.action == "RESTORE" and h.status == "ROLLED_BACK" for h in hist)


def test_recover_incomplete_restore_on_startup(tmp_path, monkeypatch):
    data, db_path = _setup_backup_sandbox(tmp_path, monkeypatch)
    rollback_dir = data / ".restore-rollback-test"
    (rollback_dir / "photos" / "students").mkdir(parents=True)
    with closing(sqlite3.connect(rollback_dir / "ams.db")) as conn:
        conn.execute("CREATE TABLE students_demo (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO students_demo VALUES (1, 'Safe Pre-Restore')")
        conn.commit()
    (rollback_dir / "photos" / "students" / "s1.jpg").write_bytes(b"safe-photo")

    # Simulate partial state left after a crash.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE students_demo SET name='Half-Written'")
        conn.commit()
    (data / "photos" / "students" / "s1.jpg").write_bytes(b"broken-photo")
    journal = data / backups.RECOVERY_JOURNAL_NAME
    journal.write_text(
        json.dumps({"status": "IN_PROGRESS", "rollback_dir": str(rollback_dir)}),
        encoding="utf-8",
    )

    result = backups.recover_incomplete_restore()
    assert result["needed"] is True and result["recovered"] is True
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT name FROM students_demo WHERE id=1").fetchone()[0] == "Safe Pre-Restore"
    assert (data / "photos" / "students" / "s1.jpg").read_bytes() == b"safe-photo"
    assert not journal.exists()
    assert not rollback_dir.exists()


def test_migration_v10_to_v11_preserves_data_and_is_idempotent():
    engine = create_engine("sqlite:///:memory:")
    try:
        assert upgrade_database(engine, target_version=10) == 10
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO administrator_accounts(admin_id, username, password_hash, created_at, password_changed_at, failed_attempts) "
                "VALUES (1, 'admin', 'pbkdf2_sha256$200000$aa$bb', '2026-01-01', '2026-01-01', 0)"
            ))
            conn.execute(text(
                "INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
                "VALUES ('ADE-2026-0001', 'Tariq', 'Noor', '2026-01-01', 'Active', 'x', 'x')"
            ))
            conn.execute(text(
                "INSERT INTO student_audit_logs(student_id, action, changed_fields, action_date) "
                "VALUES (1, 'CREATE', 'first_name', '2026-01-01T00:00:00Z')"
            ))

        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 11
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 11

        insp = inspect(engine)
        assert "backup_history" in insp.get_table_names()
        admin_cols = {c["name"] for c in insp.get_columns("administrator_accounts")}
        assert {"is_active", "last_login_at", "session_timeout_minutes"} <= admin_cols
        audit_cols = {c["name"] for c in insp.get_columns("student_audit_logs")}
        assert {
            "administrator_id", "action_type", "entity_type", "entity_id",
            "description", "reason", "result", "source_module", "correlation_id",
        } <= audit_cols

        with engine.connect() as conn:
            assert conn.execute(text("SELECT username FROM administrator_accounts WHERE admin_id=1")).scalar_one() == "admin"
            assert conn.execute(text("SELECT first_name FROM students WHERE student_id=1")).scalar_one() == "Tariq"
            assert conn.execute(text("SELECT action FROM student_audit_logs WHERE log_id=1")).scalar_one() == "CREATE"
    finally:
        engine.dispose()


def test_authorized_backup_and_restore_work_with_active_session(tmp_path, monkeypatch):
    _make_admin()
    _data, db_path = _setup_backup_sandbox(tmp_path, monkeypatch)
    admins.login("admin", "StrongPassword!123")
    archive = backups.create_backup_authorized(tmp_path / "auth-backup.zip")
    assert archive.is_file()
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE students_demo SET name='Changed'")
        conn.commit()
    backups.restore_backup_authorized(archive)
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT name FROM students_demo WHERE id=1").fetchone()[0] == "Original Student"
    logs = audit.query_audit_logs(limit=20)
    assert any(r.action_type == "BACKUP_CREATED" and r.actor == "admin" for r in logs)
    assert any(r.action_type == "BACKUP_RESTORED" and r.actor == "admin" for r in logs)


def test_audit_log_model_supports_query_filters():
    _make_admin()
    audit.log_audit(action="A_OK", action_type="TEST_OK", entity_type="fee", description="ok note", result="SUCCESS", source_module="test")
    audit.log_audit(action="A_DENY", action_type="TEST_DENY", entity_type="fee", description="deny note", result="DENIED", source_module="test")
    assert len(audit.query_audit_logs(result="DENIED")) == 1
    assert len(audit.query_audit_logs(query="deny note")) == 1
    with database.SessionLocal() as db:
        assert db.scalars(select(AuditLog).where(AuditLog.entity_type == "fee")).all()
