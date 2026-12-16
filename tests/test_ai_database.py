"""Tests for privacy-safe database inventory and controlled Safe Start Fresh on temp DBs."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import administrator_service as admins
from app import backup_service, database
from app.ai import database_manager as dm
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database


def _build_temp_file_db(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "photos").mkdir()
    (data_dir / "photos" / "student1.jpg").write_bytes(b"JPEGDATA")
    (data_dir / "audio").mkdir()
    (data_dir / "audio" / "clip1.wav").write_bytes(b"WAVDATA")

    db_path = data_dir / "ams.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    upgrade_database(engine)
    with engine.begin() as conn:
        for stmt in database._TRIGGERS:
            conn.exec_driver_sql(stmt)
        database.install_financial_guards(conn)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return data_dir, db_path, engine, factory


def test_database_inventory_is_privacy_safe_and_accurate(tmp_path):
    data_dir, db_path, engine, _ = _build_temp_file_db(tmp_path)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
            "VALUES ('ADE-2026-0001', 'SUPER_PRIVATE_NAME', 'PRIVATE_FATHER', '2026-01-01', 'Active', 'x', 'x')"
        )
        conn.commit()
    inv = dm.inspect_database_inventory(db_path=db_path, data_dir=data_dir)
    engine.dispose()

    assert inv["integrity_status"] == "ok"
    assert inv["schema_version"] == CURRENT_SCHEMA_VERSION
    assert inv["photos_count"] == 1
    assert inv["audio_count"] == 1
    table_map = {t["table"]: t["count"] for t in inv["tables"]}
    assert table_map["students"] == 1
    # Privacy check: no student data values appear anywhere in the inventory payload.
    assert "SUPER_PRIVATE_NAME" not in str(inv)
    assert "PRIVATE_FATHER" not in str(inv)


def test_safe_start_fresh_end_to_end_preserves_backup_media_and_lookups(tmp_path, monkeypatch):
    data_dir, db_path, engine, factory = _build_temp_file_db(tmp_path)
    monkeypatch.setattr(admins, "SessionLocal", factory)
    admins.create_administrator("dbadmin", "StrongPass!9")

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
            "VALUES ('ADE-2026-0001', 'OldStudent', 'OldFather', '2026-01-01', 'Active', 'x', 'x')"
        )
        conn.execute("INSERT INTO app_settings(key, value) VALUES ('ui.language', 'ps')")
        conn.execute("INSERT INTO shifts(shift_name, is_active) VALUES ('Morning', 1)")
        conn.commit()

    # Wrong confirmation phrase must abort without touching anything.
    with pytest.raises(dm.DatabaseManagerError, match="START FRESH"):
        dm.safe_start_fresh("dbadmin", "StrongPass!9", "wrong phrase", db_path=db_path, data_dir=data_dir)

    # Wrong admin password must abort.
    with pytest.raises(dm.DatabaseManagerError):
        dm.safe_start_fresh("dbadmin", "badpass", "START FRESH", db_path=db_path, data_dir=data_dir)

    # Authorized Safe Start Fresh succeeds end-to-end.
    result = dm.safe_start_fresh("dbadmin", "StrongPass!9", "START FRESH", db_path=db_path, data_dir=data_dir)
    engine.dispose()

    assert result["ok"] is True
    assert result["backup_verification"]["valid"] is True
    assert Path(result["backup_path"]).is_file()
    assert db_path.is_file()  # Previous DB preserved!
    assert (data_dir / "photos" / "student1.jpg").is_file()  # Media preserved!
    assert (data_dir / "audio" / "clip1.wav").is_file()

    new_db = Path(result["new_db_path"])
    assert new_db.is_file()
    assert database.resolve_db_path(data_dir) == new_db.resolve()

    new_inv = dm.inspect_database_inventory(db_path=new_db, data_dir=data_dir)
    new_counts = {t["table"]: t["count"] for t in new_inv["tables"]}
    assert new_counts["students"] == 0
    assert new_counts["administrator_accounts"] == 1
    assert new_counts["app_settings"] == 1
    assert new_counts["shifts"] == 1

    # Verify backup restores cleanly into an isolated target.
    restore_engine = create_engine(f"sqlite:///{data_dir / 'restored_check.db'}")
    try:
        monkeypatch.setattr(backup_service, "DATA_DIR", data_dir)
        monkeypatch.setattr(backup_service, "DB_PATH", data_dir / "restored_check.db")
        monkeypatch.setattr(backup_service, "engine", restore_engine)
        backup_service.restore_backup(result["backup_path"])
        assert dm.inspect_database_inventory(db_path=data_dir / "restored_check.db", data_dir=data_dir)["integrity_status"] == "ok"
    finally:
        restore_engine.dispose()
