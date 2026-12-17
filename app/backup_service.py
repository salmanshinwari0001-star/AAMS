# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Consistent local SQLite + full media backup, manifest verification and staged restore.

Includes:
- Consistent SQLite snapshot via ``sqlite3.Connection.backup()`` (never copies a live file).
- Student photos (``photos/``), voice audio (``audio/``), teacher documents (``teachers/documents/``),
  and non-secret metadata (``ai_config.json``, ``ai_assistant.db`` if present).
  Never includes ``ai_secrets.json`` (API keys remain outside backups).
- ``manifest.json`` with ``app_version``, ``schema_version``, ``created_at``, ``db_sha256``,
  and per-file size + SHA-256 hashes.
- Zip-bomb / path-traversal / symlink validation during archive inspection & extraction.
- Staged restore with recovery journal and automatic rollback of BOTH database and
  media directories if any replacement or post-restore verification step fails.
- Audit log and ``backup_history`` recording.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import zipfile
from contextlib import closing, suppress
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.app_info import APP_VERSION
from app.audit_service import log_audit
from app.database import DATA_DIR, DB_PATH, SessionLocal, engine
from app.migration_service import CURRENT_SCHEMA_VERSION
from app.security_utils import restrict_file_permissions, sha256_file

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
RECOVERY_JOURNAL_NAME = ".restore-recovery-journal.json"
MEDIA_SUBDIRS = ("photos", "audio", "teachers/documents")
METADATA_FILES = ("ai_config.json", "active_database.json")

MAX_BACKUP_UNPACKED_BYTES = 10 * 1024 * 1024 * 1024
MAX_BACKUP_MEMBERS = 100_000
MAX_COMPRESSION_RATIO = 200.0


class BackupError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _db_schema_version(db_path: Path) -> int:
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "schema_migration_versions" not in tables:
            return 0
        row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migration_versions").fetchone()
        return int(row[0] or 0) if row else 0


def _verify_sqlite_file(db_path: Path) -> tuple[bool, str, int]:
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return False, "SQLite database file is missing or empty.", 0
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()
            ok = bool(result and result[0] == "ok")
            if not ok:
                return False, f"SQLite integrity check failed: {result[0] if result else 'unknown'}", 0
        version = _db_schema_version(db_path)
        return True, "ok", version
    except sqlite3.Error as exc:
        return False, f"SQLite error: {exc}", 0


def _record_backup_history(
    *,
    action: str,
    archive_path: str,
    status: str,
    archive_sha256: str | None = None,
    schema_version: int | None = None,
    file_count: int = 0,
    size_bytes: int = 0,
    notes: str | None = None,
    administrator_id: int | None = None,
) -> None:
    from app.academic_models import BackupRecord

    try:
        with SessionLocal.begin() as db:
            db.add(BackupRecord(
                action=action,
                archive_path=str(archive_path),
                archive_sha256=archive_sha256,
                schema_version=schema_version,
                app_version=APP_VERSION,
                file_count=max(0, int(file_count)),
                size_bytes=max(0, int(size_bytes)),
                status=status,
                notes=(notes or "").strip() or None,
                administrator_id=administrator_id,
                created_at=_now(),
            ))
    except SQLAlchemyError:
        # Legacy test databases without backup_history table should not crash backup/restore.
        pass


def list_backup_history(limit: int = 100) -> list:
    from app.academic_models import BackupRecord

    with SessionLocal() as db:
        return list(
            db.scalars(
                select(BackupRecord).order_by(BackupRecord.backup_id.desc()).limit(max(1, min(int(limit), 500)))
            ).all()
        )


def _validate_archive_member(info: zipfile.ZipInfo) -> str:
    name = info.filename
    member = PurePosixPath(name)
    if (
        not name
        or name.startswith(("/", "\\"))
        or "\\" in name
        or "\x00" in name
        or ".." in member.parts
        or (member.parts and ":" in member.parts[0])
    ):
        raise BackupError("Unsafe path in backup archive.")
    # Reject symlinks / special Unix file modes stored in ZIP external_attr.
    mode = (info.external_attr >> 16) & 0o170000
    if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
        raise BackupError("Unsupported special file or symlink in backup archive.")
    return name


def create_backup(
    destination,
    *,
    actor: str | None = None,
    administrator_id: int | None = None,
) -> Path:
    """Create a consistent SQLite + media + metadata ZIP backup with manifest and SHA-256 hashes."""
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_db = destination.with_name(f".{destination.stem}-{uuid4().hex[:8]}.sqlite.tmp")
    temp_zip = destination.with_name(f".{destination.stem}-{uuid4().hex[:8]}.zip.tmp")
    temp_ai_db = destination.with_name(f".{destination.stem}-{uuid4().hex[:8]}.ai.tmp")
    try:
        # sqlite3 connections must be explicitly closed (contextlib.closing): Windows
        # keeps file locks until close(), which would block temp_db.unlink below.
        with closing(sqlite3.connect(DB_PATH)) as source, closing(sqlite3.connect(temp_db)) as target:
            source.backup(target)
        ok, msg, schema_version = _verify_sqlite_file(temp_db)
        if not ok:
            raise BackupError(f"Source database failed verification before backup: {msg}")

        db_hash = sha256_file(temp_db)
        manifest_files: list[dict] = [{
            "path": "data/ams.db",
            "size": temp_db.stat().st_size,
            "sha256": db_hash,
        }]

        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(temp_db, "data/ams.db")
            for subdir in MEDIA_SUBDIRS:
                folder = DATA_DIR / subdir
                if folder.exists():
                    for file in sorted(folder.rglob("*")):
                        if file.is_file() and not file.is_symlink():
                            rel = file.relative_to(DATA_DIR).as_posix()
                            archive.write(file, rel)
                            manifest_files.append({
                                "path": rel,
                                "size": file.stat().st_size,
                                "sha256": sha256_file(file),
                            })
            # Non-secret metadata files (explicitly excludes ai_secrets.json!)
            for meta_name in METADATA_FILES:
                meta_path = DATA_DIR / meta_name
                if meta_path.is_file() and not meta_path.is_symlink():
                    rel = f"metadata/{meta_name}"
                    archive.write(meta_path, rel)
                    manifest_files.append({
                        "path": rel,
                        "size": meta_path.stat().st_size,
                        "sha256": sha256_file(meta_path),
                    })
            ai_db = DATA_DIR / "ai_assistant.db"
            if ai_db.is_file() and not ai_db.is_symlink():
                with closing(sqlite3.connect(ai_db)) as ai_src, closing(sqlite3.connect(temp_ai_db)) as ai_dst:
                    ai_src.backup(ai_dst)
                rel = "metadata/ai_assistant.db"
                archive.write(temp_ai_db, rel)
                manifest_files.append({
                    "path": rel,
                    "size": temp_ai_db.stat().st_size,
                    "sha256": sha256_file(temp_ai_db),
                })

            manifest = {
                "manifest_version": MANIFEST_VERSION,
                "app_version": APP_VERSION,
                "schema_version": schema_version,
                "created_at": _now(),
                "db_path": "data/ams.db",
                "db_sha256": db_hash,
                "file_count": len(manifest_files),
                "files": manifest_files,
            }
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False))

        os.replace(temp_zip, destination)
        restrict_file_permissions(destination)

        archive_sha = sha256_file(destination)
        size_bytes = destination.stat().st_size
        _record_backup_history(
            action="BACKUP",
            archive_path=str(destination),
            status="SUCCESS",
            archive_sha256=archive_sha,
            schema_version=schema_version,
            file_count=len(manifest_files),
            size_bytes=size_bytes,
            notes="Verified backup with SHA-256 manifest",
            administrator_id=administrator_id,
        )
        log_audit(
            action="CREATE_BACKUP",
            action_type="BACKUP_CREATED",
            entity_type="backup_history",
            administrator_id=administrator_id,
            actor=actor or "Administrator",
            description=f"archive={destination.name}; files={len(manifest_files)}; schema=v{schema_version}",
            result="SUCCESS",
            source_module="backup_service",
        )
        return destination
    except (zipfile.BadZipFile, OSError, sqlite3.Error, BackupError) as exc:
        _record_backup_history(
            action="BACKUP",
            archive_path=str(destination),
            status="FAILED",
            notes=str(exc)[:300],
            administrator_id=administrator_id,
        )
        log_audit(
            action="CREATE_BACKUP_FAILED",
            action_type="BACKUP_FAILED",
            entity_type="backup_history",
            administrator_id=administrator_id,
            actor=actor or "Administrator",
            description=f"archive={destination.name}; error={exc}",
            result="FAILURE",
            source_module="backup_service",
        )
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Could not create backup: {exc}") from exc
    finally:
        temp_db.unlink(missing_ok=True)
        temp_zip.unlink(missing_ok=True)
        temp_ai_db.unlink(missing_ok=True)


def create_backup_authorized(
    destination,
    *,
    username: str | None = None,
    password: str | None = None,
) -> Path:
    """Create a backup after verifying administrator session or credentials."""
    from app.administrator_service import require_authenticated_session

    identity = require_authenticated_session(
        action="CREATE_BACKUP_DENIED", username=username, password=password
    )
    return create_backup(destination, actor=identity.username, administrator_id=identity.admin_id)


def _extract_and_validate_stage(archive_path: Path, stage: Path) -> dict:
    """Extract archive into ``stage``, validate traversal/limits/manifest/hashes/SQLite integrity."""
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_BACKUP_MEMBERS:
            raise BackupError("Backup archive exceeds the safe member limit.")
        total_unpacked = 0
        member_names: set[str] = set()
        for info in infos:
            name = _validate_archive_member(info)
            member_names.add(name)
            total_unpacked += info.file_size
            if total_unpacked > MAX_BACKUP_UNPACKED_BYTES:
                raise BackupError("Backup archive exceeds the safe size limit.")
            if info.file_size > 1024 * 1024 and info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > MAX_COMPRESSION_RATIO:
                    raise BackupError("Backup archive rejected due to unsafe compression ratio.")
            elif info.file_size > 10 * 1024 * 1024 and info.compress_size == 0:
                raise BackupError("Backup archive rejected due to invalid compressed size.")
        stage_root = stage.resolve()
        for info in infos:
            target = (stage_root / info.filename).resolve()
            if stage_root not in target.parents and target != stage_root:
                raise BackupError("Unsafe path in backup archive.")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)

    db_file = stage / "data" / "ams.db"
    if not db_file.is_file():
        raise BackupError("Backup does not contain its SQLite database.")

    manifest: dict | None = None
    manifest_file = stage / MANIFEST_NAME
    if manifest_file.is_file():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            raise BackupError("Backup manifest is corrupted or unreadable.") from exc
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
            raise BackupError("Backup manifest structure is invalid.")
        for entry in manifest["files"]:
            rel = entry.get("path")
            expected_hash = entry.get("sha256")
            if not isinstance(rel, str) or not isinstance(expected_hash, str):
                raise BackupError("Backup manifest contains invalid file entries.")
            staged_file = (stage.resolve() / rel).resolve()
            if stage.resolve() not in staged_file.parents or not staged_file.is_file():
                raise BackupError(f"Backup is missing manifest file: {rel}")
            actual_hash = sha256_file(staged_file)
            if actual_hash != expected_hash:
                raise BackupError(f"Backup file checksum mismatch: {rel}")
        if manifest.get("db_sha256") and sha256_file(db_file) != manifest["db_sha256"]:
            raise BackupError("Backup database checksum mismatch.")
        manifest_schema = manifest.get("schema_version")
        if isinstance(manifest_schema, int) and manifest_schema > CURRENT_SCHEMA_VERSION:
            raise BackupError(
                f"Backup manifest schema version (v{manifest_schema}) is newer than this application (v{CURRENT_SCHEMA_VERSION})."
            )

    ok, msg, schema_version = _verify_sqlite_file(db_file)
    if not ok:
        raise BackupError(f"Backup database failed integrity check: {msg}")
    if schema_version > CURRENT_SCHEMA_VERSION:
        raise BackupError(
            f"Backup schema version (v{schema_version}) is newer than this application (v{CURRENT_SCHEMA_VERSION})."
        )

    return {
        "manifest_present": manifest is not None,
        "manifest": manifest,
        "app_version": manifest.get("app_version") if manifest else None,
        "created_at": manifest.get("created_at") if manifest else None,
        "schema_version": schema_version,
        "file_count": len(manifest["files"]) if manifest else len([n for n in member_names if not n.endswith("/")]),
        "db_sha256": sha256_file(db_file),
    }


def inspect_backup(archive_path) -> dict:
    """Validate a backup archive without touching any live data; returns preview metadata."""
    path = Path(archive_path)
    if not path.is_file():
        raise BackupError("Backup file not found.")
    stage = DATA_DIR / f".inspect-{uuid4().hex[:8]}"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stage.mkdir()
    try:
        info = _extract_and_validate_stage(path, stage)
        info["archive_path"] = str(path.resolve())
        info["archive_size"] = path.stat().st_size
        info["archive_sha256"] = sha256_file(path)
        info["valid"] = True
        return info
    except (zipfile.BadZipFile, OSError, sqlite3.Error) as exc:
        raise BackupError(f"Invalid backup archive: {exc}") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _write_journal(journal_path: Path, payload: dict) -> None:
    tmp = journal_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, journal_path)


def _copy_if_exists(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _rollback_from_snapshot(rollback_dir: Path, journal_path: Path) -> None:
    """Restore previous complete DB + media state from rollback snapshot."""
    engine.dispose()
    for suffix in ("-wal", "-shm"):
        Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
    prev_db = rollback_dir / "ams.db"
    if prev_db.is_file():
        tmp = DATA_DIR / ".ams-rollback.tmp"
        shutil.copy2(prev_db, tmp)
        os.replace(tmp, DB_PATH)
    for subdir in MEDIA_SUBDIRS:
        saved = rollback_dir / subdir
        target = DATA_DIR / subdir
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        if saved.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(saved, target)
    _write_journal(journal_path, {"status": "ROLLED_BACK", "updated_at": _now(), "rollback_dir": str(rollback_dir)})


def recover_incomplete_restore() -> dict:
    """Check for a lingering recovery journal left by an interrupted restore."""
    journal_path = DATA_DIR / RECOVERY_JOURNAL_NAME
    if not journal_path.is_file():
        return {"needed": False}
    try:
        payload = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"needed": False, "corrupt_journal": True}
    if payload.get("status") == "IN_PROGRESS":
        rb = Path(payload.get("rollback_dir", ""))
        if rb.is_dir():
            _rollback_from_snapshot(rb, journal_path)
            journal_path.unlink(missing_ok=True)
            shutil.rmtree(rb, ignore_errors=True)
            return {"needed": True, "recovered": True}
    journal_path.unlink(missing_ok=True)
    return {"needed": False}


def restore_backup(
    archive_path,
    *,
    actor: str | None = None,
    administrator_id: int | None = None,
    _inject_failure_after_db: bool = False,
) -> Path:
    """Perform a staged, verified restore with full DB+media rollback on any failure."""
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise BackupError("Backup file not found.")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stage = DATA_DIR / f".restore-staging-{uuid4().hex[:8]}"
    rollback_dir = DATA_DIR / f".restore-rollback-{uuid4().hex[:8]}"
    journal_path = DATA_DIR / RECOVERY_JOURNAL_NAME
    stage.mkdir()
    archive_sha = None
    info: dict = {}
    swapped = False
    try:
        archive_sha = sha256_file(archive_path)
        info = _extract_and_validate_stage(archive_path, stage)
        db_file = stage / "data" / "ams.db"

        # Step 6: preserve existing DB and ALL media directories before swapping anything.
        rollback_dir.mkdir(parents=True, exist_ok=True)
        if DB_PATH.is_file():
            with closing(sqlite3.connect(DB_PATH)) as src, closing(sqlite3.connect(rollback_dir / "ams.db")) as dst:
                src.backup(dst)
        for subdir in MEDIA_SUBDIRS:
            _copy_if_exists(DATA_DIR / subdir, rollback_dir / subdir)
        _write_journal(journal_path, {
            "status": "IN_PROGRESS",
            "started_at": _now(),
            "archive": str(archive_path),
            "rollback_dir": str(rollback_dir),
        })

        # Step 7–8: dispose connections, clean WAL sidecars, replace DB + media cleanly.
        swapped = True
        engine.dispose()
        for suffix in ("-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
        replacement = DATA_DIR / ".ams-restore.tmp"
        shutil.copy2(db_file, replacement)
        os.replace(replacement, DB_PATH)
        restrict_file_permissions(DB_PATH)

        if _inject_failure_after_db:
            raise OSError("Simulated failure during media swap.")

        for subdir in MEDIA_SUBDIRS:
            new_dir = stage / subdir
            target = DATA_DIR / subdir
            if target.exists():
                shutil.rmtree(target)
            if new_dir.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new_dir), str(target))

        # Restore non-secret metadata only when present (never overwrites ai_secrets.json).
        for meta_name in ("ai_config.json", "ai_assistant.db"):
            staged_meta = stage / "metadata" / meta_name
            if staged_meta.is_file():
                os.replace(staged_meta, DATA_DIR / meta_name)
                restrict_file_permissions(DATA_DIR / meta_name)

        # Step 9: post-restore verification of database AND manifest media hashes.
        ok, msg, restored_version = _verify_sqlite_file(DB_PATH)
        if not ok:
            raise BackupError(f"Restored database failed post-restore verification: {msg}")
        manifest = info.get("manifest")
        if manifest:
            for entry in manifest["files"]:
                rel = entry["path"]
                if rel == "data/ams.db" or rel.startswith("metadata/"):
                    continue
                restored_file = DATA_DIR / rel
                if not restored_file.is_file():
                    raise BackupError(f"Restored media file missing after restore: {rel}")
                if sha256_file(restored_file) != entry["sha256"]:
                    raise BackupError(f"Restored media file failed checksum check: {rel}")

        journal_path.unlink(missing_ok=True)
        shutil.rmtree(rollback_dir, ignore_errors=True)
        _record_backup_history(
            action="RESTORE",
            archive_path=str(archive_path.resolve()),
            status="SUCCESS",
            archive_sha256=archive_sha,
            schema_version=restored_version,
            file_count=info.get("file_count", 0),
            size_bytes=archive_path.stat().st_size,
            notes="Staged restore verified",
            administrator_id=administrator_id,
        )
        log_audit(
            action="RESTORE_BACKUP",
            action_type="BACKUP_RESTORED",
            entity_type="backup_history",
            administrator_id=administrator_id,
            actor=actor or "Administrator",
            description=f"archive={archive_path.name}; schema=v{restored_version}; files={info.get('file_count', 0)}",
            result="SUCCESS",
            source_module="backup_service",
        )
        return DB_PATH
    except (zipfile.BadZipFile, OSError, sqlite3.Error, BackupError) as exc:
        status = "FAILED"
        if swapped and rollback_dir.is_dir():
            with suppress(OSError, sqlite3.Error):
                _rollback_from_snapshot(rollback_dir, journal_path)
                status = "ROLLED_BACK"
                journal_path.unlink(missing_ok=True)
                shutil.rmtree(rollback_dir, ignore_errors=True)
        _record_backup_history(
            action="RESTORE",
            archive_path=str(archive_path),
            status=status,
            archive_sha256=archive_sha,
            schema_version=info.get("schema_version"),
            notes=str(exc)[:300],
            administrator_id=administrator_id,
        )
        log_audit(
            action="RESTORE_BACKUP_FAILED",
            action_type="BACKUP_RESTORE_FAILED",
            entity_type="backup_history",
            administrator_id=administrator_id,
            actor=actor or "Administrator",
            description=f"archive={archive_path.name}; status={status}; error={exc}",
            result="FAILURE",
            source_module="backup_service",
        )
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Could not restore backup: {exc}") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def restore_backup_authorized(
    archive_path,
    *,
    username: str | None = None,
    password: str | None = None,
) -> Path:
    """Restore a backup strictly after verifying administrator session or credentials."""
    from app.administrator_service import require_authenticated_session

    identity = require_authenticated_session(
        action="RESTORE_BACKUP_DENIED", username=username, password=password
    )
    return restore_backup(archive_path, actor=identity.username, administrator_id=identity.admin_id)
