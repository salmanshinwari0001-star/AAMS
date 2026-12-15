"""Consistent local SQLite plus student media backup/restore helpers."""
import os
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath

from app.database import DATA_DIR, DB_PATH, engine


class BackupError(ValueError): pass
MAX_BACKUP_UNPACKED_BYTES = 10 * 1024 * 1024 * 1024
MAX_BACKUP_MEMBERS = 100_000

def create_backup(destination):
    destination=Path(destination).resolve(); destination.parent.mkdir(parents=True,exist_ok=True)
    temp_db=destination.with_suffix(".sqlite.tmp")
    try:
        # sqlite3 connections must be explicitly closed (contextlib.closing): the
        # sqlite3 context manager only commits, and Windows keeps the file locked
        # (WinError 32) until the handle is closed, blocking temp_db.unlink below.
        with closing(sqlite3.connect(DB_PATH)) as source, closing(sqlite3.connect(temp_db)) as target:
            source.backup(target)
        with zipfile.ZipFile(destination,"w",compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(temp_db,"data/ams.db")
            for subdir in ("photos","audio"):
                folder=DATA_DIR/subdir
                if folder.exists():
                    for file in folder.rglob("*"):
                        if file.is_file(): archive.write(file,file.relative_to(DATA_DIR).as_posix())
        return destination
    finally:
        temp_db.unlink(missing_ok=True)

def restore_backup(archive_path):
    archive_path=Path(archive_path)
    if not archive_path.is_file(): raise BackupError("Backup file not found.")
    DATA_DIR.mkdir(parents=True,exist_ok=True)
    stage=DATA_DIR/".restore-staging"
    if stage.exists(): shutil.rmtree(stage)
    stage.mkdir()
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos=archive.infolist()
            if len(infos)>MAX_BACKUP_MEMBERS or sum(item.file_size for item in infos)>MAX_BACKUP_UNPACKED_BYTES:
                raise BackupError("Backup archive exceeds the safe size/member limit.")
            for info in infos:
                name=info.filename
                member=PurePosixPath(name)
                if name.startswith(("/", "\\")) or "\\" in name or ".." in member.parts or (member.parts and ":" in member.parts[0]):
                    raise BackupError("Unsafe path in backup archive.")
            archive.extractall(stage)
        db_file=stage/"data"/"ams.db"
        if not db_file.is_file(): raise BackupError("Backup does not contain its SQLite database.")
        with closing(sqlite3.connect(db_file)) as connection:
            result=connection.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0]!="ok": raise BackupError("Backup database failed integrity check.")
        replacement=DATA_DIR/".ams-restore.tmp"
        shutil.copy2(db_file,replacement)
        # On Windows, an open SQLite handle prevents replacing the database file.
        engine.dispose()
        # Remove stale SQLite WAL sidecars so they cannot be replayed against the restored DB.
        for suffix in ("-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
        os.replace(replacement,DB_PATH)
        for subdir in ("photos","audio"):
            new=stage/subdir
            target=DATA_DIR/subdir
            old=DATA_DIR/(f".{subdir}-pre-restore")
            if old.exists(): shutil.rmtree(old)
            if target.exists(): os.replace(target,old)
            if new.exists(): os.replace(new,target)
            if old.exists(): shutil.rmtree(old)
        return DB_PATH
    except (zipfile.BadZipFile,OSError,sqlite3.Error) as exc:
        raise BackupError(f"Could not restore backup: {exc}") from exc
    finally:
        shutil.rmtree(stage,ignore_errors=True)
