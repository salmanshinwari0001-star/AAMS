import sqlite3
from app import backup_service

def test_backup_restore_database_and_photo(tmp_path,monkeypatch):
    data=tmp_path/"data"; data.mkdir(); db=data/"ams.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)"); conn.execute("INSERT INTO sample VALUES ('original')")
    (data/"photos").mkdir(); (data/"photos"/"p.jpg").write_bytes(b"photo")
    monkeypatch.setattr(backup_service,"DATA_DIR",data); monkeypatch.setattr(backup_service,"DB_PATH",db)
    archive=backup_service.create_backup(tmp_path/"backup.zip")
    with sqlite3.connect(db) as conn: conn.execute("UPDATE sample SET value='changed'")
    (data/"photos"/"p.jpg").unlink()
    backup_service.restore_backup(archive)
    with sqlite3.connect(db) as conn: assert conn.execute("SELECT value FROM sample").fetchone()[0]=="original"
    assert (data/"photos"/"p.jpg").read_bytes()==b"photo"
