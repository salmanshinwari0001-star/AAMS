"""Original audio preservation (Prompt 4).

The user's source audio is read-only: it is copied into an app-owned temp file
before any validation/processing, only our own temp files are cleaned up, and a
failure at any point leaves the original byte-for-byte unchanged.
"""
from pathlib import Path

import pytest

from app import voice_service as vs


def _source(tmp_path, name="lesson.wav", payload=b"RIFF0000WAVEfmt ORIGINAL-BYTES"):
    folder = tmp_path / "user-files"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(payload)
    return path


def _managed_files():
    root = Path(vs.AUDIO_ROOT)
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_file())


def _unrelated_file():
    other = Path(vs.DATA_DIR) / "photos" / "keep.jpg"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"unrelated")
    return other


# ------------------------------------------------------------------ happy path
def test_import_copies_audio_and_leaves_the_original_unchanged(tmp_path):
    source = _source(tmp_path)
    before = source.read_bytes()
    unrelated = _unrelated_file()
    session_id = vs.import_audio(source, language="ps")
    assert session_id >= 1
    assert source.exists() and source.read_bytes() == before  # original unchanged
    assert unrelated.read_bytes() == b"unrelated"  # nothing unrelated was touched
    assert len(_managed_files()) == 1  # exactly one managed copy
    with vs.SessionLocal() as db:
        from app.models import VoiceSession

        session = db.get(VoiceSession, session_id)
        assert session.audio_path.startswith("audio/sessions/")
        assert session.language == "ps"


def test_no_temp_files_remain_after_success(tmp_path):
    source = _source(tmp_path)
    vs.import_audio(source)
    leftovers = [name for name in _managed_files() if name.startswith((".staging-", "recording-"))]
    assert leftovers == []


# ------------------------------------------------------------------ validation failures keep original
def test_oversized_file_is_rejected_and_original_kept(tmp_path):
    source = tmp_path / "big.wav"
    source.write_bytes(b"x" * (vs.MAX_AUDIO_BYTES + 1))
    with pytest.raises(vs.VoiceError):
        vs.import_audio(source)
    assert source.exists() and source.stat().st_size == vs.MAX_AUDIO_BYTES + 1
    assert _managed_files() == []


def test_empty_file_is_rejected_and_original_kept(tmp_path):
    source = _source(tmp_path, "empty.wav", b"")
    with pytest.raises(vs.VoiceError):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == b""
    assert _managed_files() == []


def test_unsupported_language_is_rejected_and_original_kept(tmp_path):
    source = _source(tmp_path)
    with pytest.raises(vs.VoiceError, match="Language"):
        vs.import_audio(source, language="de")
    assert source.exists()
    with pytest.raises(vs.VoiceError):
        vs.import_audio(source, language="klingon")
    assert source.exists()
    assert _managed_files() == []


def test_invalid_extension_is_rejected_and_original_kept(tmp_path):
    source = _source(tmp_path, "notes.txt", b"plain text")
    with pytest.raises(vs.VoiceError, match="WAV, MP3"):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == b"plain text"
    assert _managed_files() == []


def test_missing_source_is_rejected_without_creating_anything(tmp_path):
    with pytest.raises(vs.VoiceError, match="does not exist"):
        vs.import_audio(tmp_path / "nope.wav")
    assert _managed_files() == []


# ------------------------------------------------------------------ destination / permission / temp failures
def test_invalid_destination_path_keeps_the_original(tmp_path, monkeypatch):
    source = _source(tmp_path)
    before = source.read_bytes()
    # Force the destination resolution outside AUDIO_ROOT.
    monkeypatch.setattr(vs, "_target_path", lambda *_a, **_k: (Path(vs.DATA_DIR) / "outside.wav").resolve())
    # The resolved path is outside the root, so the ownership check must refuse to delete it.
    with pytest.raises(vs.VoiceError):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == before
    assert not (Path(vs.DATA_DIR) / "outside.wav").exists()


def test_nonexistent_audio_root_is_a_clear_error_and_keeps_original(tmp_path, monkeypatch):
    source = _source(tmp_path)
    bad_root = tmp_path / "a-file-not-a-dir"
    bad_root.write_bytes(b"blocker")
    monkeypatch.setattr(vs, "AUDIO_ROOT", bad_root)
    with pytest.raises(vs.VoiceError, match="managed audio folder|could not|Invalid"):
        vs.import_audio(source)
    assert source.exists()


def test_permission_error_while_staging_keeps_original(tmp_path, monkeypatch):
    source = _source(tmp_path)
    before = source.read_bytes()

    def denied(*_a, **_k):
        raise PermissionError("cannot read the source file")

    monkeypatch.setattr(vs.shutil, "copyfile", denied)
    with pytest.raises(vs.VoiceError, match="Could not copy"):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == before
    assert [name for name in _managed_files() if name.startswith(".staging-")] == []


def test_processing_exception_keeps_original_and_cleans_temp(tmp_path, monkeypatch):
    source = _source(tmp_path)
    before = source.read_bytes()

    def explode(*_a, **_k):
        raise RuntimeError("transcoder blew up")

    monkeypatch.setattr(vs, "_process_copy", explode)
    with pytest.raises(vs.VoiceError, match="Could not store"):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == before
    assert [name for name in _managed_files() if name.startswith(".staging-")] == []
    assert _managed_files() == []


def test_database_failure_after_copy_removes_only_our_managed_file(tmp_path, monkeypatch):
    source = _source(tmp_path)
    before = source.read_bytes()
    unrelated = _unrelated_file()

    class Boom(Exception):
        pass

    from app import voice_service

    class BrokenSession:
        def begin(self):
            raise Boom("database is unavailable")

        def __enter__(self):
            raise Boom("database is unavailable")

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(voice_service, "SessionLocal", lambda: BrokenSession())
    with pytest.raises(vs.VoiceError, match="Could not store"):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == before
    assert unrelated.read_bytes() == b"unrelated"
    assert _managed_files() == []  # our managed copy was cleaned up, nothing else


def test_source_temp_guard_never_deletes_a_user_file_outside_the_managed_folder(tmp_path):
    source = _source(tmp_path)
    vs._discard_own_temp(source)  # path-validation failure must never delete a source
    assert source.exists()


# ------------------------------------------------------------------ repeated processing
def test_repeated_processing_with_same_capture_id_reuses_the_managed_copy(tmp_path):
    source = _source(tmp_path)
    before = source.read_bytes()
    capture_id = "a" * 32
    first = vs.import_audio(source, language="ps", capture_id=capture_id)
    second = vs.import_audio(source, language="ps", capture_id=capture_id)
    assert first == second  # one session, not duplicates
    assert source.exists() and source.read_bytes() == before
    assert len(_managed_files()) == 1


def test_repeated_processing_without_capture_id_keeps_each_copy(tmp_path):
    source = _source(tmp_path)
    first = vs.import_audio(source)
    second = vs.import_audio(source)
    assert first != second
    assert len(_managed_files()) == 2
    assert source.exists()


def test_invalid_capture_id_is_rejected(tmp_path):
    source = _source(tmp_path)
    for bad in ("../escape", "abc", "A" * 32, "z" * 32):
        with pytest.raises(vs.VoiceError, match="capture identifier"):
            vs.import_audio(source, capture_id=bad)
    assert source.exists()
    assert _managed_files() == []


def test_copy_failure_via_os_replace_keeps_original_and_staging_clean(tmp_path, monkeypatch):
    source = _source(tmp_path)
    before = source.read_bytes()

    def failing_replace(src, dst):
        raise PermissionError("destination is locked")

    monkeypatch.setattr(vs.os, "replace", failing_replace)
    with pytest.raises(vs.VoiceError, match="Could not store"):
        vs.import_audio(source)
    assert source.exists() and source.read_bytes() == before
    assert _managed_files() == []


def test_microphone_temp_is_cleaned_even_when_storing_fails(tmp_path, monkeypatch):
    """record_microphone's own temp file is removed, and the failure keeps nothing behind."""
    import sys
    import types

    written = {}

    class FakeSoundFile:
        @staticmethod
        def write(path, frames, rate, format="WAV", subtype="PCM_16"):
            Path(path).write_bytes(b"RIFF-fake-wav")
            written["path"] = Path(path)

    class FakeSoundDevice:
        @staticmethod
        def rec(*_a, **_k):
            return [[0.0]]

        @staticmethod
        def wait():
            return None

    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(**{k: getattr(FakeSoundDevice, k) for k in ("rec", "wait")}))
    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace(write=FakeSoundFile.write))
    monkeypatch.setattr(vs, "_store_audio", lambda *_a, **_k: (_ for _ in ()).throw(vs.VoiceError("storage refused")))
    with pytest.raises(vs.VoiceError, match="storage refused"):
        vs.record_microphone(1, language="ps")
    assert written["path"].exists() is False
    assert _managed_files() == []
