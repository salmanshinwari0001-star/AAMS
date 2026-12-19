# ruff: noqa: UP017 -- keep compatibility with the supported Python 3.10 runtime.
"""Verified, staged backups and rollback-capable restores for local AAMS data.

The archive is a ZIP containing ``data/ams.db``, managed media/document roots,
and (format v2+) a JSON SHA-256 manifest. Restore validates/extracts to a
private staging directory before touching live data. Replacement is coordinated
with recoverable pre-restore copies; on any replacement failure all installed
paths are rolled back.

A filesystem cannot provide a true multi-path atomic transaction. This module
therefore uses a recoverable swap protocol; the UI should run restore in
maintenance mode with application writes stopped.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from app.database import DATA_DIR, DB_PATH, engine


class BackupError(ValueError):
    """A backup or restore failed validation or could not be safely applied."""


BACKUP_FORMAT_VERSION = 2
MANIFEST_PATH = "manifest.json"
MAX_BACKUP_UNPACKED_BYTES = 10 * 1024 * 1024 * 1024
MAX_BACKUP_MEMBERS = 100_000
# These are the currently managed roots. Teacher files are stored here by
# teacher_service; student photographs and voice recordings use the other roots.
MANAGED_ROOTS = ("photos", "audio", "teachers")
DB_MEMBER = "data/ams.db"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _schema_version(db_path: Path) -> int | None:
    """Read the migration runner version without mutating the source database."""
    with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "schema_migration_versions" in names:
            row = conn.execute("SELECT MAX(version) FROM schema_migration_versions").fetchone()
            return int(row[0] or 0)
        if "schema_version" in names:
            try:
                row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
                return int(row[0] or 0)
            except sqlite3.Error:
                return None
    return None


def _validate_database(db_path: Path) -> None:
    if not db_path.is_file():
        raise BackupError("Backup does not contain its SQLite database.")
    try:
        with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise BackupError("SQLite integrity check failed.")
            violations = conn.execute("PRAGMA foreign_key_check").fetchmany(1)
            if violations:
                raise BackupError("SQLite foreign-key integrity check failed.")
    except sqlite3.Error as exc:
        raise BackupError(f"Could not validate SQLite database: {exc}") from exc


def _safe_member(name: str) -> PurePosixPath:
    if not name or "\\" in name or name.startswith(("/", "\\")):
        raise BackupError("Unsafe path in backup archive.")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("..", "") for part in path.parts) or (path.parts and ":" in path.parts[0]):
        raise BackupError("Unsafe path in backup archive.")
    if name != DB_MEMBER and name != MANIFEST_PATH and not any(name.startswith(root + "/") for root in MANAGED_ROOTS):
        raise BackupError(f"Unexpected path in backup archive: {name}")
    return path


def _validate_asset_references(db_path: Path, archived_names: set[str]) -> None:
    """Reject backups that omit files referenced by the application database."""
    references = (("student_photos", "photo_path"), ("teacher_documents", "file_path"),
                  ("voice_sessions", "audio_path"))
    try:
        with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, column in references:
                if table not in tables:
                    continue
                columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                if column not in columns:
                    continue
                for (value,) in conn.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL"):
                    if not value:
                        continue
                    normalized = str(value).replace("\\", "/")
                    candidate = PurePosixPath(normalized)
                    if candidate.is_absolute() or any(part in ("..", "") for part in candidate.parts):
                        raise BackupError(f"Database contains an unsafe managed-file reference in {table}.")
                    name = candidate.as_posix()
                    if not any(name.startswith(root + "/") for root in MANAGED_ROOTS):
                        raise BackupError(f"Database file reference is outside managed roots: {table}.{column}")
                    if name not in archived_names:
                        raise BackupError(f"Backup is missing database-referenced file: {name}")
    except sqlite3.Error as exc:
        raise BackupError(f"Could not validate database media references: {exc}") from exc


def _manifest(database_file: Path, file_entries: list[dict], schema_version: int | None) -> dict:
    return {
        "format_version": BACKUP_FORMAT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "schema_version": schema_version,
        "database_member": DB_MEMBER,
        "managed_roots": list(MANAGED_ROOTS),
        "files": file_entries,
    }


def create_backup(destination):
    """Create a consistent SQLite online-backup archive and verify it before return."""
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not Path(DB_PATH).is_file():
        raise BackupError("Live SQLite database was not found.")
    with tempfile.TemporaryDirectory(prefix="aams-backup-") as temp_dir:
        temp_db = Path(temp_dir) / "ams.db"
        # Keep the final ZIP staging file on the destination volume so the
        # final os.replace is atomic on Windows as well as POSIX.
        with tempfile.NamedTemporaryFile(prefix=f".{destination.name}.", suffix=".tmp",
                                         dir=destination.parent, delete=False) as archive_tmp:
            temp_archive = Path(archive_tmp.name)
        try:
            # SQLite online backup captures a coherent image despite WAL mode or
            # concurrent readers; writes during backup are handled by SQLite.
            with closing(sqlite3.connect(DB_PATH, timeout=30)) as source, closing(sqlite3.connect(temp_db)) as target:
                source.backup(target)
            _validate_database(temp_db)
            entries = [{"path": DB_MEMBER, "size": temp_db.stat().st_size, "sha256": _sha256(temp_db)}]
            files: list[tuple[Path, str]] = [(temp_db, DB_MEMBER)]
            data_root = Path(DATA_DIR).resolve()
            for root_name in MANAGED_ROOTS:
                folder = data_root / root_name
                if not folder.exists():
                    continue
                if not folder.is_dir():
                    raise BackupError(f"Managed data path is not a directory: {root_name}")
                for file in sorted(folder.rglob("*")):
                    if file.is_symlink():
                        raise BackupError(f"Symlinks are not allowed in managed backup data: {file.relative_to(data_root)}")
                    if file.is_file():
                        relative = file.relative_to(data_root).as_posix()
                        _safe_member(relative)
                        entries.append({"path": relative, "size": file.stat().st_size, "sha256": _sha256(file)})
                        files.append((file, relative))
            manifest = _manifest(temp_db, entries, _schema_version(temp_db))
            with zipfile.ZipFile(temp_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for source_path, arcname in files:
                    archive.write(source_path, arcname)
                archive.writestr(MANIFEST_PATH, json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2))
            _validate_archive(temp_archive, temp_db_output=Path(temp_dir) / "verify.db")
            os.replace(temp_archive, destination)
            return destination
        except (OSError, sqlite3.Error, zipfile.BadZipFile) as exc:
            raise BackupError(f"Could not create a verified backup: {exc}") from exc
        finally:
            temp_archive.unlink(missing_ok=True)


def _validate_archive(archive_path: Path, temp_db_output: Path | None = None) -> tuple[dict | None, list[str]]:
    """Validate ZIP structure, manifest and all checksums; return format and names."""
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > MAX_BACKUP_MEMBERS or sum(item.file_size for item in infos) > MAX_BACKUP_UNPACKED_BYTES:
                raise BackupError("Backup archive exceeds the safe size/member limit.")
            seen = set()
            for info in infos:
                _safe_member(info.filename)
                if info.filename in seen:
                    raise BackupError("Backup archive contains duplicate member paths.")
                seen.add(info.filename)
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise BackupError("Symlinks are not allowed in backup archives.")
                if info.is_dir():
                    continue
                # Read every member to ensure CRC validity even for legacy archives.
                with archive.open(info) as stream:
                    while stream.read(1024 * 1024):
                        pass
            if DB_MEMBER not in seen:
                raise BackupError("Backup does not contain its SQLite database.")
            if MANIFEST_PATH not in seen:
                # Backward compatibility: prior format contained data/ams.db,
                # photos/, audio/ and no manifest. Keep it usable but validate DB.
                manifest = None
            else:
                try:
                    manifest = json.loads(archive.read(MANIFEST_PATH).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise BackupError("Backup manifest is invalid.") from exc
                if not isinstance(manifest, dict) or manifest.get("format_version") != BACKUP_FORMAT_VERSION:
                    raise BackupError("Unsupported backup manifest version.")
                files = manifest.get("files")
                roots = manifest.get("managed_roots")
                if (not isinstance(files, list) or manifest.get("database_member") != DB_MEMBER
                        or not isinstance(roots, list)
                        or any(root not in MANAGED_ROOTS for root in roots)
                        or len(set(roots)) != len(roots)):
                    raise BackupError("Backup manifest is incomplete.")
                listed = set()
                for item in files:
                    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                        raise BackupError("Backup manifest file entry is invalid.")
                    name = item["path"]
                    _safe_member(name)
                    if name in listed or name == MANIFEST_PATH or name not in seen:
                        raise BackupError("Backup manifest has missing or duplicate file entries.")
                    listed.add(name)
                    payload = archive.read(name)
                    if not isinstance(item.get("size"), int) or len(payload) != item["size"]:
                        raise BackupError(f"Backup file size mismatch: {name}")
                    if item.get("sha256") != hashlib.sha256(payload).hexdigest():
                        raise BackupError(f"Backup checksum mismatch: {name}")
                archive_payloads = {n for n in seen if n != MANIFEST_PATH}
                if listed != archive_payloads:
                    raise BackupError("Backup manifest does not describe every archived file.")
            output = temp_db_output or archive_path.with_name(f".{archive_path.name}.verify.db")
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("wb") as stream:
                stream.write(archive.read(DB_MEMBER))
            _validate_database(output)
            _validate_asset_references(output, {name for name in seen if name != MANIFEST_PATH})
            archive_schema = manifest.get("schema_version") if manifest else None
            if archive_schema is not None:
                if not isinstance(archive_schema, int) or archive_schema < 0:
                    raise BackupError("Backup schema version is invalid.")
                # Newer schema cannot be safely loaded by this application.
                try:
                    from app.migration_service import CURRENT_SCHEMA_VERSION
                    if archive_schema > CURRENT_SCHEMA_VERSION:
                        raise BackupError("Backup database schema is newer than this application supports.")
                except ImportError:
                    pass
            return manifest, sorted(seen)
    except zipfile.BadZipFile as exc:
        raise BackupError("Backup archive is corrupted or not a ZIP file.") from exc
    except OSError as exc:
        raise BackupError(f"Could not read backup archive: {exc}") from exc
    finally:
        if temp_db_output is None:
            try:
                output.unlink(missing_ok=True)
            except (UnboundLocalError, OSError):
                pass


def _copy_sqlite(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source, timeout=30)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def _rollback_restore(db_live: Path, rollback_dir: Path, replaced_roots: list[str], db_replaced: bool) -> list[str]:
    errors = []
    for root in reversed(replaced_roots):
        live = Path(DATA_DIR).resolve() / root
        saved = rollback_dir / root
        try:
            if live.exists():
                shutil.rmtree(live)
            if saved.exists():
                os.replace(saved, live)
        except OSError as exc:
            errors.append(f"{root}: {exc}")
    if db_replaced:
        try:
            saved_db = rollback_dir / "live.db"
            if saved_db.is_file():
                replacement = db_live.with_name(f".{db_live.name}.rollback.tmp")
                shutil.copy2(saved_db, replacement)
                os.replace(replacement, db_live)
            else:
                db_live.unlink(missing_ok=True)
                Path(str(db_live) + "-wal").unlink(missing_ok=True)
                Path(str(db_live) + "-shm").unlink(missing_ok=True)
        except OSError as exc:
            errors.append(f"database: {exc}")
    return errors


def restore_backup(archive_path):
    """Stage, validate and swap a backup; roll back all live paths on failure.

    Call only while application writes are quiesced. This function disposes the
    process-wide SQLAlchemy engine immediately before swapping files for Windows
    handle compatibility. Older pre-v2 archives are accepted using their legacy
    path set and receive the same database/staging/rollback checks.
    """
    archive_path = Path(archive_path).resolve()
    if not archive_path.is_file():
        raise BackupError("Backup file not found.")
    data_root = Path(DATA_DIR).resolve()
    live_db = Path(DB_PATH).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".restore-stage-", dir=data_root))
    rollback_dir = Path(tempfile.mkdtemp(prefix=".restore-rollback-", dir=data_root))
    replaced_roots: list[str] = []
    db_replaced = False
    keep_recovery = False
    prepared_db: Path | None = None
    try:
        manifest, names = _validate_archive(archive_path, temp_db_output=stage / "validated.db")
        with zipfile.ZipFile(archive_path, "r") as archive:
            for name in names:
                if name == MANIFEST_PATH:
                    continue
                relative = _safe_member(name)
                target = stage.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
        staged_db = stage / DB_MEMBER
        _validate_database(staged_db)
        archived_schema = manifest.get("schema_version") if manifest else None
        if archived_schema is not None:
            try:
                from app.migration_service import CURRENT_SCHEMA_VERSION
                if archived_schema > CURRENT_SCHEMA_VERSION:
                    raise BackupError("Backup schema version is not compatible with this application.")
            except ImportError:
                pass
        # Capture recoverable live database using SQLite's online backup API.
        if live_db.exists():
            _copy_sqlite(live_db, rollback_dir / "live.db")
        # A new/isolated target with no DB can still restore. If a later swap
        # step fails, rollback removes the newly installed DB rather than
        # inventing a previous state.
        # v2 declares managed roots even when empty, so restore reproduces an
        # empty root exactly. Legacy archives have no manifest; preserve roots
        # that contain no archived files to retain old-format compatibility.
        archived_roots = (set(manifest.get("managed_roots", [])) if manifest else
                          {PurePosixPath(n).parts[0] for n in names if n not in (DB_MEMBER, MANIFEST_PATH)})
        prepared_db = live_db.with_name(f".{live_db.name}.restore.tmp")
        shutil.copy2(staged_db, prepared_db)
        engine.dispose()
        for sidecar in (Path(str(live_db) + "-wal"), Path(str(live_db) + "-shm")):
            sidecar.unlink(missing_ok=True)
        os.replace(prepared_db, live_db)
        db_replaced = True
        for root in MANAGED_ROOTS:
            if root not in archived_roots:
                continue
            live = data_root / root
            saved = rollback_dir / root
            if live.exists():
                os.replace(live, saved)
            # Track immediately after moving the old root so a later install
            # failure restores it too.
            replaced_roots.append(root)
            source = stage / root
            if source.exists():
                os.replace(source, live)
            else:
                live.mkdir(parents=True, exist_ok=True)
        # Re-open candidate DB readonly after swap. If this fails, rollback.
        _validate_database(live_db)
        for root in MANAGED_ROOTS:
            # v2 manifest checksum validation includes all media; legacy has CRC only.
            pass
        return live_db
    except Exception as exc:
        rollback_errors = _rollback_restore(live_db, rollback_dir, replaced_roots, db_replaced)
        if isinstance(exc, BackupError):
            message = str(exc)
        else:
            message = f"Could not restore backup: {exc}"
        if rollback_errors:
            keep_recovery = True
            message += f"; recovery files retained at {rollback_dir}: " + "; ".join(rollback_errors)
        raise BackupError(message) from exc
    finally:
        if prepared_db is not None:
            prepared_db.unlink(missing_ok=True)
        shutil.rmtree(stage, ignore_errors=True)
        if rollback_dir.exists() and not keep_recovery:
            shutil.rmtree(rollback_dir, ignore_errors=True)
