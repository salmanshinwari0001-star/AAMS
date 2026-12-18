"""Staged, recoverable backup/restore state machine (Prompt 2).

Failure injection at every stage: invalid archive, invalid database, missing
media folder, staging failure, database replace failure, photo replacement,
audio replacement, final validation, and an interrupted restore recovered from
the journal on the next start.
"""
import json
import os
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from app import backup_service as backup


def _make_db(path, value="original"):
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE sample(value TEXT)")
        conn.execute("INSERT INTO sample VALUES (?)", (value,))
        conn.commit()


def _read_value(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT value FROM sample").fetchone()[0]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    db = data / "ams.db"
    _make_db(db)
    (data / "photos").mkdir()
    (data / "photos" / "p.jpg").write_bytes(b"photo-original")
    (data / "audio").mkdir()
    (data / "audio" / "a.wav").write_bytes(b"audio-original")
    monkeypatch.setattr(backup, "DATA_DIR", data)
    monkeypatch.setattr(backup, "DB_PATH", db)
    return {"data": data, "db": db, "tmp": tmp_path}


def _backup_with_changes(workspace, *, db_value="restored", photo=b"photo-restored", audio=b"audio-restored"):
    """Build a valid backup archive reflecting a different state."""
    archive_path = workspace["tmp"] / "good.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        staged = workspace["tmp"] / "staged.db"
        _make_db(staged, db_value)
        archive.write(staged, "data/ams.db")
        archive.writestr("photos/p.jpg", photo)
        archive.writestr("audio/a.wav", audio)
        manifest = {
            "backup_format": backup.BACKUP_FORMAT,
            "created_at": backup._utc_now(),
            "database": {"file": "ams.db", "integrity": "ok"},
            "media_folders": ["photos", "audio"],
            "media_inventory": [{"path": "photos/p.jpg"}, {"path": "audio/a.wav"}],
        }
        archive.writestr("manifest.json", json.dumps(manifest))
    return archive_path


def _assert_original_intact(workspace):
    assert _read_value(workspace["db"]) == "original"
    assert (workspace["data"] / "photos" / "p.jpg").read_bytes() == b"photo-original"
    assert (workspace["data"] / "audio" / "a.wav").read_bytes() == b"audio-original"


# ------------------------------------------------------------------ happy path
def test_restore_succeeds_with_journal_and_retains_recovery_snapshot(workspace):
    archive = _backup_with_changes(workspace)
    result = backup.restore_backup(archive)
    assert result == workspace["db"]
    assert _read_value(workspace["db"]) == "restored"
    assert (workspace["data"] / "photos" / "p.jpg").read_bytes() == b"photo-restored"
    assert (workspace["data"] / "audio" / "a.wav").read_bytes() == b"audio-restored"
    journal = backup.restore_status()
    assert journal["state"] == backup.STATE_COMPLETED
    assert journal["verified_at"]
    assert journal["validation"]["database"]["integrity"] == "ok"
    # The recoverable snapshot is kept until explicitly cleared.
    snapshot = workspace["data"] / backup.SNAPSHOT_DIR
    assert (snapshot / "ams.db").is_file()
    assert (snapshot / "photos" / "p.jpg").read_bytes() == b"photo-original"
    assert backup.clear_recovery_snapshot() is True
    assert not snapshot.exists()
    # The staging directory is always cleaned up.
    assert not (workspace["data"] / backup.STAGING_DIR).exists()


def test_create_backup_writes_manifest_and_roundtrips(workspace):
    archive = backup.create_backup(workspace["tmp"] / "out.zip")
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "data/ams.db", "photos/p.jpg", "audio/a.wav"} <= names
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["backup_format"] == backup.BACKUP_FORMAT
    assert manifest["database"]["integrity"] == "ok"
    assert set(manifest["media_folders"]) == {"photos", "audio"}
    assert {entry["path"] for entry in manifest["media_inventory"]} == {"photos/p.jpg", "audio/a.wav"}
    # Changing the state and restoring brings the original back.
    with closing(sqlite3.connect(workspace["db"])) as conn:
        conn.execute("UPDATE sample SET value='changed'")
        conn.commit()
    (workspace["data"] / "photos" / "p.jpg").write_bytes(b"mutated")
    backup.restore_backup(archive)
    assert _read_value(workspace["db"]) == "original"
    assert (workspace["data"] / "photos" / "p.jpg").read_bytes() == b"photo-original"


# ------------------------------------------------------------------ stage: validate archive
def test_invalid_archive_is_rejected_before_any_change(workspace):
    bad = workspace["tmp"] / "not-a-zip.zip"
    bad.write_bytes(b"this is not a zip archive")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(bad)
    _assert_original_intact(workspace)
    assert backup.restore_status()["state"] == backup.STATE_FAILED


def test_missing_archive_is_rejected(workspace):
    with pytest.raises(backup.BackupError):
        backup.restore_backup(workspace["tmp"] / "missing.zip")
    _assert_original_intact(workspace)


def test_path_traversal_member_is_rejected(workspace):
    malicious = workspace["tmp"] / "malicious.zip"
    with zipfile.ZipFile(malicious, "w") as archive:
        archive.writestr("../../outside.txt", "bad")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(malicious)
    assert not (workspace["tmp"] / "outside.txt").exists()
    _assert_original_intact(workspace)


def test_unexpected_archive_entry_is_rejected(workspace):
    archive = workspace["tmp"] / "extra.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        staged = workspace["tmp"] / "s.db"
        _make_db(staged)
        zf.write(staged, "data/ams.db")
        zf.writestr("evil/payload.exe", "MZ")
    with pytest.raises(backup.BackupError, match="Unexpected entry"):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


# ------------------------------------------------------------------ stage: validate database
def test_invalid_database_is_rejected(workspace):
    archive = workspace["tmp"] / "bad-db.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("data/ams.db", b"not a sqlite database at all")
        zf.writestr("photos/p.jpg", b"photo-restored")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


def test_corrupt_database_fails_integrity_check(workspace):
    archive = workspace["tmp"] / "corrupt-db.zip"
    source = workspace["tmp"] / "corrupt.db"
    _make_db(source, "restored")
    # Corrupt the file header/pages so PRAGMA integrity_check fails.
    raw = bytearray(source.read_bytes())
    raw[100:400] = b"\xff" * 300
    source.write_bytes(bytes(raw))
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(source, "data/ams.db")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


def test_newer_schema_backup_is_rejected(workspace):
    from app.migration_service import CURRENT_SCHEMA_VERSION

    archive = workspace["tmp"] / "future-schema.zip"
    staged = workspace["tmp"] / "future.db"
    with closing(sqlite3.connect(staged)) as conn:
        conn.execute("CREATE TABLE schema_migration_versions(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_migration_versions VALUES (?, 'now')",
                     (CURRENT_SCHEMA_VERSION + 1,))
        conn.commit()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(staged, "data/ams.db")
    with pytest.raises(backup.BackupError, match="newer than this application"):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


# ------------------------------------------------------------------ stage: media validation
def test_missing_declared_media_folder_is_rejected(workspace):
    archive = workspace["tmp"] / "missing-media.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        staged = workspace["tmp"] / "s.db"
        _make_db(staged, "restored")
        zf.write(staged, "data/ams.db")
        zf.writestr("photos/p.jpg", b"photo-restored")
        zf.writestr("manifest.json", json.dumps({"media_folders": ["photos", "audio"]}))
    with pytest.raises(backup.BackupError, match="missing its declared media folder"):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


def test_missing_listed_media_file_is_rejected(workspace):
    archive = workspace["tmp"] / "missing-file.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        staged = workspace["tmp"] / "s.db"
        _make_db(staged, "restored")
        zf.write(staged, "data/ams.db")
        zf.writestr("photos/p.jpg", b"photo-restored")
        zf.writestr("manifest.json", json.dumps({"media_inventory": [{"path": "photos/p.jpg"},
                                                                       {"path": "photos/missing.jpg"}]}))
    with pytest.raises(backup.BackupError, match="missing a listed media file"):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)


# ------------------------------------------------------------------ stage: staging failure
def test_staging_failure_leaves_no_changes(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)

    def boom(*_args, **_kwargs):
        raise OSError("disk full during extract")

    monkeypatch.setattr(backup, "_stage_validate", boom)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)
    assert backup.restore_status()["state"] == backup.STATE_FAILED


# ------------------------------------------------------------------ stage: snapshot failure
def test_snapshot_failure_leaves_no_changes(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)

    def boom(*_args, **_kwargs):
        raise OSError("cannot copy snapshot")

    monkeypatch.setattr(backup, "_stage_snapshot", boom)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)
    assert backup.restore_status()["state"] == backup.STATE_FAILED


# ------------------------------------------------------------------ stage: database replace failure
def test_database_replace_failure_rolls_back_to_original(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    real_replace = os.replace

    def failing_replace(src, dst):
        # Only the live database replacement (from .ams-restore.tmp) fails; the
        # journal writes and the rollback copy are unaffected.
        if Path(src).name == ".ams-restore.tmp":
            raise PermissionError("database file is locked by another process")
        return real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", failing_replace)
    with pytest.raises(backup.BackupError, match="Could not replace"):
        backup.restore_backup(archive)
    monkeypatch.setattr(backup.os, "replace", real_replace)
    _assert_original_intact(workspace)
    journal = backup.restore_status()
    assert journal["state"] == backup.STATE_ROLLED_BACK
    assert "locked" in journal["reason"]


# ------------------------------------------------------------------ stage: photo replace failure
def test_photo_replace_failure_rolls_back_db_and_media(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    real_replace = os.replace

    def failing_replace(src, dst):
        # Only the live photo folder swap (staging -> data/photos) fails.
        if Path(src).name == "photos" and Path(src).parent.name == backup.STAGING_DIR:
            raise PermissionError("photo folder is locked")
        return real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", failing_replace)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    monkeypatch.setattr(backup.os, "replace", real_replace)
    _assert_original_intact(workspace)
    assert backup.restore_status()["state"] == backup.STATE_ROLLED_BACK


# ------------------------------------------------------------------ stage: audio replace failure
def test_audio_replace_failure_rolls_back_everything(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    real_replace = os.replace

    def failing_replace(src, dst):
        # Only the live audio folder swap (staging -> data/audio) fails.
        if Path(src).name == "audio" and Path(src).parent.name == backup.STAGING_DIR:
            raise PermissionError("audio folder is locked")
        return real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", failing_replace)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(archive)
    monkeypatch.setattr(backup.os, "replace", real_replace)
    # Database had already been swapped before the audio failure: rollback restored it.
    assert _read_value(workspace["db"]) == "original"
    assert (workspace["data"] / "photos" / "p.jpg").read_bytes() == b"photo-original"
    assert (workspace["data"] / "audio" / "a.wav").read_bytes() == b"audio-original"
    assert backup.restore_status()["state"] == backup.STATE_ROLLED_BACK


# ------------------------------------------------------------------ stage: final validation failure
def test_final_validation_failure_rolls_back(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    monkeypatch.setattr(backup, "_final_validate",
                        lambda *_a, **_k: (_ for _ in ()).throw(backup.BackupError("final validation failed")))
    with pytest.raises(backup.BackupError, match="final validation failed"):
        backup.restore_backup(archive)
    _assert_original_intact(workspace)
    assert backup.restore_status()["state"] == backup.STATE_ROLLED_BACK


# ------------------------------------------------------------------ interrupted restore + recovery
def test_interrupted_restore_is_recovered_on_next_start(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    # Simulate a hard crash after the DB swap: the journal is left in
    # REPLACING_MEDIA and the process dies before rollback can run.
    real_replace = os.replace

    class Crash(BaseException):
        pass

    def crash_on_audio(src, dst):
        if Path(src).name == "audio" and Path(src).parent.name == backup.STAGING_DIR:
            raise Crash("simulated power loss")
        return real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", crash_on_audio)
    with pytest.raises(Crash):
        backup.restore_backup(archive)
    monkeypatch.setattr(backup.os, "replace", real_replace)
    # The crash bypassed the except-block rollback: journal stays in a non-terminal state.
    journal = backup.restore_status()
    assert journal["state"] not in backup.TERMINAL_STATES
    assert backup.is_restore_in_progress() is True
    with pytest.raises(backup.RestoreBusyError):
        backup.assert_operations_allowed()

    # Next app start recovers from the snapshot.
    recovered = backup.recover_interrupted_restore()
    assert recovered["state"] == backup.STATE_ROLLED_BACK
    _assert_original_intact(workspace)
    assert backup.is_restore_in_progress() is False
    backup.assert_operations_allowed()  # no longer blocked
    assert not (workspace["data"] / backup.STAGING_DIR).exists()


def test_operations_are_blocked_while_a_restore_is_active(workspace, monkeypatch):
    archive = _backup_with_changes(workspace)
    seen = []
    real_validate = backup._stage_validate

    def observe(stage):
        seen.append(backup.is_restore_in_progress())
        with pytest.raises(backup.RestoreBusyError):
            backup.assert_operations_allowed()
        return real_validate(stage)

    monkeypatch.setattr(backup, "_stage_validate", observe)
    backup.restore_backup(archive)
    assert seen == [True]
    backup.assert_operations_allowed()  # released after completion


def test_recovery_without_snapshot_fails_safely(workspace):
    # Journal left mid-flight but the snapshot is gone: recovery must not pretend success.
    backup._write_journal(backup.STATE_REPLACING_MEDIA, snapshot_dir=str(workspace["data"] / "missing-snapshot"))
    result = backup.recover_interrupted_restore()
    assert result["state"] == backup.STATE_FAILED
    _assert_original_intact(workspace)


def test_media_writes_are_blocked_during_an_active_restore(workspace, tmp_path, monkeypatch):
    """Normal app writes (photos, voice) are refused while a restore is in progress."""
    from app import photo_service, voice_service

    backup._write_journal(backup.STATE_REPLACING_MEDIA,
                          snapshot_dir=str(workspace["data"] / backup.SNAPSHOT_DIR))
    source = tmp_path / "input.wav"
    source.write_bytes(b"RIFF0000WAVEfmt ")
    with pytest.raises(backup.RestoreBusyError):
        voice_service.import_audio(source, language="ps")
    assert source.exists()  # the user's file is never touched by the refusal

    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"not-really-needed")
    with pytest.raises(backup.RestoreBusyError):
        photo_service.set_current_photo(1, photo)
    backup.recover_interrupted_restore() if (workspace["data"] / backup.SNAPSHOT_DIR).is_dir() else None
    # Reset journal so later tests in the session are unaffected.
    backup._write_journal(backup.STATE_ROLLED_BACK)
