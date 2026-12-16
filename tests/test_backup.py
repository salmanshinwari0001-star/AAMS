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

def test_restore_rejects_path_traversal(tmp_path,monkeypatch):
    data=tmp_path/"data"; data.mkdir(); db=data/"ams.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE safe(x)"); conn.commit()
    monkeypatch.setattr(backup_service,"DATA_DIR",data); monkeypatch.setattr(backup_service,"DB_PATH",db)
    malicious=tmp_path/"malicious.zip"
    with zipfile.ZipFile(malicious,"w") as archive: archive.writestr("../../outside.txt","bad")
    with pytest.raises(backup_service.BackupError): backup_service.restore_backup(malicious)
    assert not (tmp_path/"outside.txt").exists()
