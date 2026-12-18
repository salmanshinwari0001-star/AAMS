# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Consistent local SQLite plus student media backup/restore helpers.

Restore is a staged, journaled state machine:

    STAGING -> VALIDATED -> SNAPSHOTTED -> REPLACING_DB -> REPLACING_MEDIA
            -> VERIFYING -> COMPLETED
    (any failure) -> ROLLING_BACK -> ROLLED_BACK

Every transition is written atomically to ``.restore-journal.json`` so an
interrupted restore (power loss, crash, kill) is detected on the next start
and rolled back from the recoverable snapshot by ``recover_interrupted_restore``.
The previous database and media are snapshotted before anything is replaced and
the snapshot is only discarded after the restored state is verified.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from app.database import DATA_DIR, DB_PATH, engine


class BackupError(ValueError):
    """Raised when a backup or restore cannot proceed safely."""


class RestoreBusyError(BackupError):
    """Raised when a restore is already running or operations are blocked."""


MAX_BACKUP_UNPACKED_BYTES = 10 * 1024 * 1024 * 1024
MAX_BACKUP_MEMBERS = 100_000
MEDIA_DIRS = ("photos", "audio")
MANIFEST_MEMBER = "manifest.json"
DATABASE_MEMBER = "data/ams.db"
JOURNAL_FILE = ".restore-journal.json"
STAGING_DIR = ".restore-staging"
SNAPSHOT_DIR = ".restore-snapshot"
BACKUP_FORMAT = 2

# Restore states. Anything other than the terminal states is "in progress".
STATE_STAGING = "STAGING"
STATE_VALIDATED = "VALIDATED"
STATE_SNAPSHOTTED = "SNAPSHOTTED"
STATE_REPLACING_DB = "REPLACING_DB"
STATE_REPLACING_MEDIA = "REPLACING_MEDIA"
STATE_VERIFYING = "VERIFYING"
STATE_COMPLETED = "COMPLETED"
STATE_ROLLING_BACK = "ROLLING_BACK"
STATE_ROLLED_BACK = "ROLLED_BACK"
STATE_FAILED = "FAILED"
TERMINAL_STATES = frozenset({STATE_COMPLETED, STATE_ROLLED_BACK, STATE_FAILED})

_restore_lock = threading.Lock()
_restore_active = threading.Event()


# --------------------------------------------------------------------- guards
def is_restore_in_progress(data_dir: Path | None = None) -> bool:
    """Return True while a restore is running in this process or left unfinished."""
    if _restore_active.is_set():
        return True
    journal = _read_journal(data_dir)
    return bool(journal and journal.get("state") not in TERMINAL_STATES)


def assert_operations_allowed(data_dir: Path | None = None) -> None:
    """Raise when normal app operations must pause because a restore is active."""
    if is_restore_in_progress(data_dir):
        raise RestoreBusyError(
            "A backup restore is in progress. Normal operations are blocked until it finishes."
        )


# --------------------------------------------------------------------- paths
def _data_dir() -> Path:
    return Path(DATA_DIR)


def _db_path() -> Path:
    return Path(DB_PATH)


def _journal_path(data_dir: Path | None = None) -> Path:
    return Path(data_dir or _data_dir()) / JOURNAL_FILE


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes(payload)
    os.replace(temp, path)


def _read_journal(data_dir: Path | None = None) -> dict | None:
    path = _journal_path(data_dir)
    try:
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _write_journal(state: str, data_dir: Path | None = None, **details) -> dict:
    base = Path(data_dir or _data_dir())
    journal = {
        "state": state,
        "updated_at": _utc_now(),
        "database_path": str(_db_path()),
        "snapshot_dir": str(base / SNAPSHOT_DIR),
        "staging_dir": str(base / STAGING_DIR),
    }
    previous = _read_journal(data_dir) or {}
    journal.update({key: value for key, value in previous.items() if key not in journal})
    journal.update(details)
    journal["state"] = state
    journal["updated_at"] = _utc_now()
    _write_bytes_atomic(_journal_path(data_dir), json.dumps(journal, indent=2).encode("utf-8"))
    return journal


def restore_status(data_dir: Path | None = None) -> dict | None:
    """Return the last restore journal entry (or None when no restore has run)."""
    return _read_journal(data_dir)


# --------------------------------------------------------------------- create
def _sqlite_backup(source_db: Path, target_db: Path) -> None:
    """Copy a SQLite database consistently using the online backup API."""
    target_db.parent.mkdir(parents=True, exist_ok=True)
    # sqlite3 connections must be explicitly closed (contextlib.closing): the
    # sqlite3 context manager only commits, and Windows keeps the file locked
    # (WinError 32) until the handle is closed, blocking temp file removal.
    with closing(sqlite3.connect(source_db)) as source, closing(sqlite3.connect(target_db)) as target:
        source.backup(target)


def _media_inventory(root: Path) -> list[dict]:
    """Sorted inventory of backup-able media files below ``root``."""
    entries = []
    for subdir in MEDIA_DIRS:
        folder = root / subdir
        if not folder.is_dir():
            continue
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                try:
                    size = file.stat().st_size
                except OSError:
                    size = None
                entries.append({"path": file.relative_to(root).as_posix(), "size": size})
    return entries


def _database_info(db_file: Path) -> dict:
    """Non-sensitive summary of a SQLite database file used in manifests."""
    info = {"file": db_file.name, "size": None, "integrity": None, "schema_version": None}
    try:
        info["size"] = db_file.stat().st_size
    except OSError:
        return info
    try:
        with closing(sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)) as connection:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            info["integrity"] = row[0] if row else None
            tables = {r[0] for r in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "schema_migration_versions" in tables:
            with closing(sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)) as connection:
                info["schema_version"] = connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migration_versions").fetchone()[0]
    except sqlite3.Error:
        pass
    return info


def create_backup(destination):
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_db = destination.with_suffix(".sqlite.tmp")
    try:
        _sqlite_backup(_db_path(), temp_db)
        manifest = {
            "backup_format": BACKUP_FORMAT,
            "created_at": _utc_now(),
            "database": _database_info(temp_db),
            "media_inventory": _media_inventory(_data_dir()),
            "media_folders": [d for d in MEDIA_DIRS if (_data_dir() / d).is_dir()],
        }
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_MEMBER, json.dumps(manifest, indent=2))
            archive.write(temp_db, DATABASE_MEMBER)
            for subdir in MEDIA_DIRS:
                folder = _data_dir() / subdir
                if folder.exists():
                    for file in folder.rglob("*"):
                        if file.is_file():
                            archive.write(file, file.relative_to(_data_dir()).as_posix())
        return destination
    finally:
        temp_db.unlink(missing_ok=True)


# --------------------------------------------------------------------- validation
def _validate_member_names(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > MAX_BACKUP_MEMBERS or sum(item.file_size for item in infos) > MAX_BACKUP_UNPACKED_BYTES:
        raise BackupError("Backup archive exceeds the safe size/member limit.")
    for info in infos:
        name = info.filename
        member = PurePosixPath(name)
        if (name.startswith(("/", "\\")) or "\\" in name or ".." in member.parts
                or (member.parts and ":" in member.parts[0])):
            raise BackupError("Unsafe path in backup archive.")
        # Only the database, the manifest and known media folders are accepted.
        if name == MANIFEST_MEMBER or name == DATABASE_MEMBER:
            continue
        if member.parts and member.parts[0] in MEDIA_DIRS:
            continue
        raise BackupError(f"Unexpected entry in backup archive: {name}")


def _read_manifest(archive: zipfile.ZipFile) -> dict | None:
    try:
        raw = archive.read(MANIFEST_MEMBER)
    except KeyError:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError("Backup manifest is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise BackupError("Backup manifest is malformed.")
    return payload


def _validate_manifest_media(manifest: dict | None, names: set[str]) -> None:
    """Reject an archive whose manifest declares media folders missing from it."""
    if not manifest:
        return
    declared = manifest.get("media_folders") or []
    if not isinstance(declared, list):
        raise BackupError("Backup manifest media list is malformed.")
    for folder in declared:
        if folder not in MEDIA_DIRS:
            raise BackupError("Backup manifest lists an unknown media folder.")
        prefix = f"{folder}/"
        if not any(name == prefix.rstrip("/") or name.startswith(prefix) for name in names):
            raise BackupError(f"Backup is missing its declared media folder: {folder}")
    inventory = manifest.get("media_inventory") or []
    if isinstance(inventory, list):
        for entry in inventory:
            path = entry.get("path") if isinstance(entry, dict) else None
            if isinstance(path, str) and path and path not in names:
                raise BackupError(f"Backup is missing a listed media file: {path}")


def _validate_staged_database(db_file: Path) -> dict:
    """Integrity, schema and app-compatibility checks on the staged database."""
    from app.migration_service import CURRENT_SCHEMA_VERSION

    if not db_file.is_file():
        raise BackupError("Backup does not contain its SQLite database.")
    try:
        with closing(sqlite3.connect(db_file)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise BackupError(f"Backup database failed integrity check: {integrity[0] if integrity else 'unknown'}")
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_keys:
                raise BackupError("Backup database failed foreign-key check.")
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            schema_version = None
            if "schema_migration_versions" in tables:
                schema_version = int(connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migration_versions").fetchone()[0])
                if schema_version > CURRENT_SCHEMA_VERSION:
                    raise BackupError(
                        f"Backup schema version {schema_version} is newer than this application "
                        f"(supported: {CURRENT_SCHEMA_VERSION})."
                    )
    except sqlite3.Error as exc:
        raise BackupError(f"Backup database is not readable SQLite: {exc}") from exc
    return {"integrity": "ok", "schema_version": schema_version, "tables": len(tables)}


# --------------------------------------------------------------------- stages
def _stage_extract(archive_path: Path, stage: Path) -> None:
    """Extract a validated archive into the staging directory."""
    stage.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        _validate_member_names(infos)
        manifest = _read_manifest(archive)
        _validate_manifest_media(manifest, {item.filename for item in infos})
        archive.extractall(stage)
    if manifest is not None:
        (stage / MANIFEST_MEMBER).write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _stage_validate(stage: Path) -> dict:
    """Validate the staged database and media folders; return validation results."""
    db_file = stage / "data" / "ams.db"
    db_results = _validate_staged_database(db_file)
    inventory = _media_inventory(stage)
    return {
        "database": db_results,
        "media_files": len(inventory),
        "media_folders": [d for d in MEDIA_DIRS if (stage / d).is_dir()],
        "validated_at": _utc_now(),
    }


def _stage_snapshot(snapshot: Path) -> None:
    """Create a recoverable snapshot of the current database and media."""
    pending = snapshot.with_name(snapshot.name + ".new")
    if pending.exists():
        shutil.rmtree(pending)
    pending.mkdir(parents=True, exist_ok=True)
    try:
        _sqlite_backup(_db_path(), pending / "ams.db")
        for subdir in MEDIA_DIRS:
            source = _data_dir() / subdir
            target = pending / subdir
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                target.mkdir(parents=True, exist_ok=True)
        # Keep the previous snapshot until this new one has been fully built.
        if snapshot.exists():
            retired = snapshot.with_name(snapshot.name + ".old")
            if retired.exists():
                shutil.rmtree(retired)
            os.replace(snapshot, retired)
            os.replace(pending, snapshot)
            shutil.rmtree(retired, ignore_errors=True)
        else:
            os.replace(pending, snapshot)
    finally:
        shutil.rmtree(pending, ignore_errors=True)


def _replace_path(source: Path, target: Path) -> None:
    """os.replace with a clear, typed error (Windows keeps open files locked)."""
    try:
        os.replace(source, target)
    except OSError as exc:
        raise BackupError(f"Could not replace {target.name}: {exc}") from exc


def _stage_replace_db(staged_db: Path) -> None:
    """Atomically replace the live database after disposing open handles."""
    replacement = _data_dir() / ".ams-restore.tmp"
    try:
        shutil.copy2(staged_db, replacement)
    except OSError as exc:
        raise BackupError(f"Could not prepare the restored database: {exc}") from exc
    try:
        engine.dispose()
        # Remove stale SQLite WAL sidecars so they cannot be replayed against the restored DB.
        for suffix in ("-wal", "-shm"):
            Path(str(_db_path()) + suffix).unlink(missing_ok=True)
        _replace_path(replacement, _db_path())
    finally:
        replacement.unlink(missing_ok=True)


def _stage_replace_media(stage: Path, subdir: str) -> None:
    """Swap one media folder into place, keeping a pre-restore copy until verified."""
    new = stage / subdir
    target = _data_dir() / subdir
    old = _data_dir() / f".{subdir}-pre-restore"
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        _replace_path(target, old)
    if new.exists():
        _replace_path(new, target)
    elif target.exists():
        shutil.rmtree(target)


def _final_validate(expected_inventory: list[dict]) -> None:
    """Verify the restored live database and media before declaring success."""
    live_db = _db_path()
    if not live_db.is_file():
        raise BackupError("Restored database is missing.")
    try:
        with closing(sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("Restored database failed its final integrity check.")
    except sqlite3.Error as exc:
        raise BackupError(f"Restored database cannot be opened: {exc}") from exc
    actual = {entry["path"] for entry in _media_inventory(_data_dir())}
    expected = {entry["path"] for entry in expected_inventory}
    if actual != expected:
        missing = sorted(expected - actual)[:5]
        raise BackupError(f"Restored media does not match the backup inventory (missing: {missing}).")


# --------------------------------------------------------------------- rollback
def _rollback_from_snapshot(snapshot: Path) -> None:
    """Restore the database and media from the recoverable snapshot."""
    if not (snapshot / "ams.db").is_file():
        raise BackupError("Recovery snapshot is missing; cannot roll back automatically.")
    replacement = _data_dir() / ".ams-rollback.tmp"
    try:
        shutil.copy2(snapshot / "ams.db", replacement)
    except OSError as exc:
        raise BackupError(f"Could not prepare rollback database: {exc}") from exc
    try:
        engine.dispose()
        for suffix in ("-wal", "-shm"):
            Path(str(_db_path()) + suffix).unlink(missing_ok=True)
        _replace_path(replacement, _db_path())
    finally:
        replacement.unlink(missing_ok=True)
    for subdir in MEDIA_DIRS:
        target = _data_dir() / subdir
        saved = snapshot / subdir
        if saved.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(saved, target)
        elif target.exists():
            shutil.rmtree(target)
    for subdir in MEDIA_DIRS:
        old = _data_dir() / f".{subdir}-pre-restore"
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)


def recover_interrupted_restore(data_dir: Path | None = None) -> dict | None:
    """Detect and roll back a restore that crashed or was interrupted.

    Returns the journal entry after recovery, or None when there is nothing to
    recover. Safe to call on every application start.
    """
    base = Path(data_dir or _data_dir())
    journal = _read_journal(base)
    if not journal or journal.get("state") in TERMINAL_STATES:
        return journal
    snapshot = Path(journal.get("snapshot_dir") or (base / SNAPSHOT_DIR))
    try:
        _write_journal(STATE_ROLLING_BACK, base, reason="interrupted restore detected")
        _rollback_from_snapshot(snapshot)
        return _write_journal(STATE_ROLLED_BACK, base, reason="interrupted restore rolled back")
    except BackupError as exc:
        return _write_journal(STATE_FAILED, base, reason=f"recovery failed: {exc}")
    finally:
        shutil.rmtree(base / STAGING_DIR, ignore_errors=True)


def _cleanup_staging(stage: Path) -> None:
    shutil.rmtree(stage, ignore_errors=True)


def restore_backup(archive_path):
    """Restore a backup with staging, validation, snapshot, rollback and verification.

    Raises BackupError on any failure; the previous database and media are
    restored from the snapshot before the error is raised.
    """
    from app.auth_session import require_authenticated_administrator

    require_authenticated_administrator()
    archive_path = Path(archive_path)
    base = _data_dir()
    if not _restore_lock.acquire(blocking=False):
        raise RestoreBusyError("Another restore is already running.")
    _restore_active.set()
    stage = base / STAGING_DIR
    snapshot = base / SNAPSHOT_DIR
    validation: dict = {}
    snapshot_ready = False
    try:
        # A previous interrupted restore must be rolled back before a new one starts.
        previous = _read_journal()
        if previous and previous.get("state") not in TERMINAL_STATES:
            recover_interrupted_restore()

        _write_journal(STATE_STAGING, archive=str(archive_path))
        if not archive_path.is_file():
            raise BackupError("Backup file not found.")
        base.mkdir(parents=True, exist_ok=True)
        if stage.exists():
            shutil.rmtree(stage)
        try:
            _stage_extract(archive_path, stage)
        except BackupError:
            raise
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            raise BackupError(f"Could not restore backup: {exc}") from exc

        _write_journal(STATE_VALIDATED, archive=str(archive_path))
        try:
            validation = _stage_validate(stage)
        except BackupError:
            raise
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise BackupError(f"Could not validate backup: {exc}") from exc
        expected_media = _media_inventory(stage)
        validation["inventory"] = expected_media
        _write_journal(
            STATE_VALIDATED, archive=str(archive_path),
            validation=validation, manifest=_read_stage_manifest(stage),
        )

        _stage_snapshot(snapshot)
        snapshot_ready = True
        _write_journal(STATE_SNAPSHOTTED, archive=str(archive_path),
                       validation=validation, snapshot_ready=True)

        _write_journal(STATE_REPLACING_DB, archive=str(archive_path), validation=validation)
        _stage_replace_db(stage / "data" / "ams.db")

        _write_journal(STATE_REPLACING_MEDIA, archive=str(archive_path), validation=validation)
        for subdir in MEDIA_DIRS:
            _stage_replace_media(stage, subdir)

        _write_journal(STATE_VERIFYING, archive=str(archive_path), validation=validation)
        _final_validate(expected_media)

        # Success: drop pre-restore media copies, keep the recoverable snapshot.
        for subdir in MEDIA_DIRS:
            old = base / f".{subdir}-pre-restore"
            if old.exists():
                shutil.rmtree(old, ignore_errors=True)
        validation["final"] = {"integrity": "ok", "media_files": len(expected_media), "verified_at": _utc_now()}
        _write_journal(STATE_COMPLETED, archive=str(archive_path), validation=validation,
                       verified_at=_utc_now(), snapshot_ready=snapshot_ready)
        return _db_path()
    except Exception as exc:
        if snapshot_ready:
            try:
                _write_journal(STATE_ROLLING_BACK, archive=str(archive_path), reason=str(exc))
                _rollback_from_snapshot(snapshot)
                _write_journal(STATE_ROLLED_BACK, archive=str(archive_path), reason=str(exc),
                               validation=validation)
            except BackupError as rollback_exc:
                _write_journal(STATE_FAILED, archive=str(archive_path),
                               reason=f"{exc}; rollback failed: {rollback_exc}")
        else:
            _write_journal(STATE_FAILED, archive=str(archive_path), reason=str(exc), validation=validation)
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Could not restore backup: {exc}") from exc
    finally:
        _cleanup_staging(stage)
        _restore_active.clear()
        _restore_lock.release()


def _read_stage_manifest(stage: Path) -> dict | None:
    path = stage / MANIFEST_MEMBER
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def clear_recovery_snapshot() -> bool:
    """Explicitly discard the retained recovery snapshot after a verified restore."""
    snapshot = _data_dir() / SNAPSHOT_DIR
    if snapshot.exists():
        shutil.rmtree(snapshot, ignore_errors=True)
        return True
    return False
