import sqlite3
import zipfile
from contextlib import closing

import pytest

from app import backup_service


def test_backup_restore_database_and_photo(tmp_path,monkeypatch):
    data=tmp_path/"data"; data.mkdir(); db=data/"ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('original')")
        conn.commit()
    (data/"photos").mkdir(); (data/"photos"/"p.jpg").write_bytes(b"photo")
    monkeypatch.setattr(backup_service,"DATA_DIR",data); monkeypatch.setattr(backup_service,"DB_PATH",db)
    archive=backup_service.create_backup(tmp_path/"backup.zip")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE sample SET value='changed'"); conn.commit()
    (data/"photos"/"p.jpg").unlink()
    backup_service.restore_backup(archive)
    with closing(sqlite3.connect(db)) as conn: assert conn.execute("SELECT value FROM sample").fetchone()[0]=="original"
    assert (data/"photos"/"p.jpg").read_bytes()==b"photo"

def test_v2_backup_manifest_has_hashes_for_database_and_teacher_documents(tmp_path, monkeypatch):
    data = tmp_path / "data"; data.mkdir(); db = data / "ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('stable')"); conn.commit()
    document = data / "teachers" / "documents" / "one.pdf"
    document.parent.mkdir(parents=True); document.write_bytes(b"teacher document")
    monkeypatch.setattr(backup_service, "DATA_DIR", data); monkeypatch.setattr(backup_service, "DB_PATH", db)
    archive_path = backup_service.create_backup(tmp_path / "verified.zip")
    with zipfile.ZipFile(archive_path) as archive:
        import json
        manifest = json.loads(archive.read(backup_service.MANIFEST_PATH))
        entries = {entry["path"]: entry for entry in manifest["files"]}
        assert manifest["format_version"] == 2
        assert entries["data/ams.db"]["sha256"]
        assert entries["teachers/documents/one.pdf"]["size"] == len(b"teacher document")


def test_restore_checksum_failure_preserves_live_database_and_media(tmp_path, monkeypatch):
    data = tmp_path / "data"; data.mkdir(); db = data / "ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('live')"); conn.commit()
    (data / "photos").mkdir(); (data / "photos" / "live.jpg").write_bytes(b"live")
    monkeypatch.setattr(backup_service, "DATA_DIR", data); monkeypatch.setattr(backup_service, "DB_PATH", db)
    archive_path = backup_service.create_backup(tmp_path / "bad-checksum.zip")
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path) as src, zipfile.ZipFile(tampered, "w") as dst:
        for name in src.namelist():
            payload = src.read(name)
            if name == "photos/live.jpg": payload = b"evil"
            dst.writestr(name, payload)
    with pytest.raises(backup_service.BackupError, match="checksum"):
        backup_service.restore_backup(tampered)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT value FROM sample").fetchone()[0] == "live"
    assert (data / "photos" / "live.jpg").read_bytes() == b"live"


def test_media_swap_failure_rolls_back_database_and_managed_files(tmp_path, monkeypatch):
    data = tmp_path / "data"; data.mkdir(); db = data / "ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('old-live')"); conn.commit()
    (data / "photos").mkdir(); (data / "photos" / "p.jpg").write_bytes(b"old-photo")
    monkeypatch.setattr(backup_service, "DATA_DIR", data); monkeypatch.setattr(backup_service, "DB_PATH", db)
    archive_path = backup_service.create_backup(tmp_path / "rollback.zip")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE sample SET value='new-live'"); conn.commit()
    (data / "photos" / "p.jpg").write_bytes(b"new-photo")
    real_replace = backup_service.os.replace
    failed = {"once": False}
    def fail_media_install(src, dst):
        if not failed["once"] and str(src).endswith("/photos") and Path(dst) == data / "photos":
            failed["once"] = True
            raise OSError("simulated media install failure")
        return real_replace(src, dst)
    from pathlib import Path
    monkeypatch.setattr(backup_service.os, "replace", fail_media_install)
    with pytest.raises(backup_service.BackupError, match="simulated media install failure"):
        backup_service.restore_backup(archive_path)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT value FROM sample").fetchone()[0] == "new-live"
    assert (data / "photos" / "p.jpg").read_bytes() == b"new-photo"


def test_database_swap_failure_preserves_live_state_and_cleans_temporary_file(tmp_path, monkeypatch):
    data = tmp_path / "data"; data.mkdir(); db = data / "ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('live')"); conn.commit()
    monkeypatch.setattr(backup_service, "DATA_DIR", data); monkeypatch.setattr(backup_service, "DB_PATH", db)
    archive_path = backup_service.create_backup(tmp_path / "db-swap.zip")
    real_replace = backup_service.os.replace
    def fail_db_swap(src, dst):
        if str(src).endswith(".ams.db.restore.tmp") and Path(dst) == db:
            raise OSError("simulated database replacement failure")
        return real_replace(src, dst)
    from pathlib import Path
    monkeypatch.setattr(backup_service.os, "replace", fail_db_swap)
    with pytest.raises(backup_service.BackupError, match="database replacement failure"):
        backup_service.restore_backup(archive_path)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT value FROM sample").fetchone()[0] == "live"
    assert not list(data.glob(".*.restore.tmp"))


def test_restore_rejects_path_traversal(tmp_path,monkeypatch):
    data=tmp_path/"data"; data.mkdir(); db=data/"ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE safe(x)"); conn.commit()
    monkeypatch.setattr(backup_service,"DATA_DIR",data); monkeypatch.setattr(backup_service,"DB_PATH",db)
    malicious=tmp_path/"malicious.zip"
    with zipfile.ZipFile(malicious,"w") as archive: archive.writestr("../../outside.txt","bad")
    with pytest.raises(backup_service.BackupError): backup_service.restore_backup(malicious)
    assert not (tmp_path/"outside.txt").exists()
