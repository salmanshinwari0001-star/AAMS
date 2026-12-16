# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Privacy-safe database inventory and controlled Safe Start Fresh workflow.

Never displays private student or financial records in inventory output.
Never deletes backups, previous databases, source code, tests, migrations,
or media files automatically. Never executes a reset during startup.
"""
from __future__ import annotations

import shutil
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL

from app import backup_service, database
from app.ai import conversation_service as conv
from app.ai.ai_security import AISecurityError, verify_admin_authorization
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database

CONFIRMATION_PHRASE = "START FRESH"

# Non-transactional system lookup/configuration tables preserved during Safe Start Fresh.
PRESERVED_LOOKUP_TABLES: tuple[str, ...] = (
    "app_settings",
    "administrator_accounts",
    "program_categories",
    "shifts",
    "expense_categories",
    "attendance_policies",
)


class DatabaseManagerError(ValueError):
    """Raised when inventory verification or Safe Start Fresh cannot proceed."""


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _backups_dir(data_dir: Path | None = None) -> Path:
    return Path(data_dir or database.DATA_DIR).resolve() / "backups"


def _count_files(folder: Path) -> int:
    if not folder.exists():
        return 0
    return sum(1 for entry in folder.rglob("*") if entry.is_file())


def verify_backup_archive(archive_path: str | Path) -> dict[str, Any]:
    """Validate ZIP structure and SQLite integrity inside a backup archive."""
    path = Path(archive_path).resolve()
    if not path.is_file():
        return {"valid": False, "path": str(path), "error": "Backup file not found."}
    temp_dir = path.parent / f".verify-{path.stem}"
    try:
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            if "data/ams.db" not in names:
                return {"valid": False, "path": str(path), "error": "Archive does not contain data/ams.db."}
            extracted = zf.extract("data/ams.db", temp_dir)
        with closing(sqlite3.connect(extracted)) as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
        ok = bool(row and row[0] == "ok")
        return {
            "valid": ok,
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "integrity": row[0] if row else "unknown",
            "error": None if ok else f"Integrity check failed: {row}",
        }
    except (zipfile.BadZipFile, OSError, sqlite3.Error) as exc:
        return {"valid": False, "path": str(path), "error": str(exc)}
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def inspect_database_inventory(db_path: Path | None = None,
                               data_dir: Path | None = None) -> dict[str, Any]:
    """Return privacy-safe schema, integrity, count, media and backup inventory."""
    base = Path(data_dir or database.DATA_DIR).resolve()
    target = Path(db_path or database.DB_PATH).resolve()
    exists = target.is_file()
    size_bytes = target.stat().st_size if exists else 0
    integrity = "missing"
    schema_version = 0
    tables: list[dict[str, Any]] = []
    total_records = 0

    if exists:
        uri = target.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            res = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = res[0] if res else "unknown"
            table_names = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]
            if "schema_migration_versions" in table_names:
                ver_row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migration_versions"
                ).fetchone()
                schema_version = int(ver_row[0]) if ver_row else 0
            for name in table_names:
                count = conn.execute(f"SELECT COUNT(*) FROM {_quote_ident(name)}").fetchone()[0]
                tables.append({"table": name, "count": int(count)})
                total_records += int(count)

    photos_count = _count_files(base / "photos")
    audio_count = _count_files(base / "audio")
    backup_folder = _backups_dir(base)
    backups = sorted(backup_folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) if backup_folder.is_dir() else []
    latest_backup = backups[0] if backups else None

    return {
        "db_path": str(target),
        "exists": exists,
        "file_size_bytes": size_bytes,
        "integrity_status": integrity,
        "schema_version": schema_version,
        "expected_schema_version": CURRENT_SCHEMA_VERSION,
        "tables": tables,
        "table_count": len(tables),
        "total_records": total_records,
        "photos_count": photos_count,
        "audio_count": audio_count,
        "backup_count": len(backups),
        "latest_backup_path": str(latest_backup) if latest_backup else None,
        "latest_backup_size_bytes": latest_backup.stat().st_size if latest_backup else 0,
        "preserved_lookup_tables": list(PRESERVED_LOOKUP_TABLES),
    }


def preview_start_fresh(db_path: Path | None = None,
                        data_dir: Path | None = None) -> dict[str, Any]:
    """Build a pre-reset summary without modifying any files."""
    inv = inspect_database_inventory(db_path=db_path, data_dir=data_dir)
    preserved_counts = {
        row["table"]: row["count"]
        for row in inv["tables"]
        if row["table"] in PRESERVED_LOOKUP_TABLES
    }
    return {
        "inventory": inv,
        "preserved_tables": preserved_counts,
        "required_confirmation_phrase": CONFIRMATION_PHRASE,
        "warning": (
            "Creates a verified backup, preserves photos/audio and the previous database file, "
            "initializes a separate fresh database, preserves system lookup rows, and switches "
            "the active database pointer. Nothing is permanently deleted."
        ),
    }


def _copy_lookup_rows(source_db: Path, target_db: Path) -> dict[str, int]:
    """Copy non-transactional system lookup rows that match columns in both DBs."""
    copied: dict[str, int] = {}
    with closing(sqlite3.connect(source_db)) as src, closing(sqlite3.connect(target_db)) as dst:
        dst.execute("PRAGMA foreign_keys = OFF")
        src_tables = {
            r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        dst_tables = {
            r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for table in PRESERVED_LOOKUP_TABLES:
            if table not in src_tables or table not in dst_tables:
                continue
            src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()]
            dst_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()]
            common = [c for c in src_cols if c in dst_cols]
            if not common:
                continue
            col_sql = ", ".join(_quote_ident(c) for c in common)
            rows = src.execute(f"SELECT {col_sql} FROM {_quote_ident(table)}").fetchall()
            if not rows:
                copied[table] = 0
                continue
            placeholders = ", ".join("?" for _ in common)
            dst.executemany(
                f"INSERT OR REPLACE INTO {_quote_ident(table)} ({col_sql}) VALUES ({placeholders})",
                rows,
            )
            copied[table] = len(rows)
        dst.commit()
        dst.execute("PRAGMA foreign_keys = ON")
    return copied


def _initialize_new_db(target_db: Path) -> int:
    """Create a fresh SQLite DB using existing migrations, triggers and guards."""
    fresh_engine = create_engine(
        URL.create("sqlite", database=str(target_db)),
        future=True,
        connect_args={"timeout": 30},
    )

    @event.listens_for(fresh_engine, "connect")
    def _pragmas(dbapi_connection, _record):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    try:
        version = upgrade_database(fresh_engine)
        with fresh_engine.begin() as conn:
            conn.execute(
                database.text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_one_primary_guardian ON student_guardians(student_id) WHERE is_primary = 1"
                )
            )
            conn.execute(
                database.text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_one_current_photo ON student_photos(student_id) WHERE is_current = 1"
                )
            )
            conn.execute(database.text("CREATE INDEX IF NOT EXISTS ix_students_name ON students(first_name, father_name)"))
            conn.execute(database.text("CREATE INDEX IF NOT EXISTS ix_students_phone ON students(phone)"))
            for statement in database._TRIGGERS:
                conn.exec_driver_sql(statement)
            database.install_financial_guards(conn)
        return version
    finally:
        fresh_engine.dispose()


def safe_start_fresh(
    admin_username: str,
    admin_password: str,
    confirmation_text: str,
    *,
    db_path: Path | None = None,
    data_dir: Path | None = None,
    switch_pointer: bool = True,
) -> dict[str, Any]:
    """Execute the controlled 12-step Safe Start Fresh workflow.

    Requires separate administrator authentication AND the exact typed
    confirmation phrase ``START FRESH``. Never deletes the old database,
    backups, photos, audio files, source code, tests, or migrations.
    """
    base = Path(data_dir or database.DATA_DIR).resolve()
    current_db = Path(db_path or database.DB_PATH).resolve()

    if (confirmation_text or "").strip() != CONFIRMATION_PHRASE:
        conv.log_activity(
            "SAFE_RESET_BLOCKED", module="database", status="BLOCKED",
            detail="Missing or invalid typed confirmation phrase.",
        )
        raise DatabaseManagerError(
            f"Type the exact confirmation phrase '{CONFIRMATION_PHRASE}' to continue."
        )

    try:
        identity = verify_admin_authorization(
            admin_username, admin_password, action="SAFE_START_FRESH_AUTH_FAILED"
        )
    except AISecurityError as exc:
        conv.log_activity(
            "SAFE_RESET_BLOCKED", module="database", status="BLOCKED",
            detail="Administrator authentication failed.",
        )
        raise DatabaseManagerError(str(exc)) from exc

    # Steps 1-2: Inspect and count records.
    before_inv = inspect_database_inventory(db_path=current_db, data_dir=base)
    if not current_db.is_file():
        raise DatabaseManagerError("Current database file does not exist.")
    if before_inv["integrity_status"] != "ok":
        raise DatabaseManagerError(
            f"Refusing reset because current database failed integrity check: {before_inv['integrity_status']}"
        )

    # Steps 4-5: Consistent backup + integrity verification (never deletes photos/audio).
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_folder = _backups_dir(base)
    backup_folder.mkdir(parents=True, exist_ok=True)
    backup_path = backup_folder / f"pre-fresh-{stamp}.zip"

    orig_db_path, orig_data_dir = backup_service.DB_PATH, backup_service.DATA_DIR
    try:
        backup_service.DB_PATH = current_db
        backup_service.DATA_DIR = base
        backup_service.create_backup(backup_path)
    finally:
        backup_service.DB_PATH = orig_db_path
        backup_service.DATA_DIR = orig_data_dir

    verification = verify_backup_archive(backup_path)
    if not verification["valid"]:
        conv.log_activity(
            "SAFE_RESET_FAILED", module="database", status="FAILED",
            detail=f"Backup verification failed: {verification.get('error')}",
        )
        raise DatabaseManagerError(
            f"Backup verification failed; reset aborted: {verification.get('error')}"
        )

    # Steps 7-9: Create new separate empty DB, initialize schema, copy required lookups.
    new_db = base / f"ams_fresh_{stamp}.db"
    counter = 1
    while new_db.exists():
        new_db = base / f"ams_fresh_{stamp}_{counter}.db"
        counter += 1

    try:
        schema_version = _initialize_new_db(new_db)
        copied_rows = _copy_lookup_rows(current_db, new_db)
        after_inv = inspect_database_inventory(db_path=new_db, data_dir=base)
        if after_inv["integrity_status"] != "ok":
            raise DatabaseManagerError("Fresh database failed integrity check after initialization.")
        if after_inv["schema_version"] != CURRENT_SCHEMA_VERSION:
            raise DatabaseManagerError("Fresh database schema version mismatch.")
    except Exception:
        new_db.unlink(missing_ok=True)
        raise

    # Step 10: Switch active database via explicit application setting file.
    pointer_path = None
    if switch_pointer:
        pointer_path = str(database.write_active_db_pointer(new_db, data_dir=base))

    conv.log_activity(
        "SAFE_START_FRESH",
        module="database",
        status="EXECUTED",
        detail=(
            f"by={identity.username} old={current_db.name} new={new_db.name} "
            f"backup={backup_path.name} preserved={copied_rows}"
        ),
    )
    return {
        "ok": True,
        "administrator": identity.username,
        "previous_db_path": str(current_db),
        "new_db_path": str(new_db),
        "backup_path": str(backup_path),
        "backup_verification": verification,
        "schema_version": schema_version,
        "copied_lookup_rows": copied_rows,
        "pointer_path": pointer_path,
        "before_total_records": before_inv["total_records"],
        "after_total_records": after_inv["total_records"],
        "photos_preserved": before_inv["photos_count"],
        "audio_preserved": before_inv["audio_count"],
        "restart_required": bool(switch_pointer),
    }


def create_managed_backup(label: str = "manual") -> dict[str, Any]:
    """Create and verify a backup archive under ``DATA_DIR/backups``."""
    safe_label = "".join(ch for ch in (label or "manual") if ch.isalnum() or ch in "-_")[:32] or "manual"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    folder = _backups_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"ams-{safe_label}-{stamp}.zip"
    backup_service.create_backup(target)
    verification = verify_backup_archive(target)
    conv.log_activity(
        "BACKUP_CREATED",
        module="database",
        status="OK" if verification["valid"] else "FAILED",
        detail=f"file={target.name} valid={verification['valid']}",
    )
    return {"backup_path": str(target), "verification": verification}
