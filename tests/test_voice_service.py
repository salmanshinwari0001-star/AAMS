import pytest

from app import voice_service


def test_import_audio_keeps_source_when_file_exceeds_size_limit(tmp_path, monkeypatch):
    source = tmp_path / "recording.wav"
    source.write_bytes(b"audio-content")
    monkeypatch.setattr(voice_service, "MAX_AUDIO_BYTES", 4)

    with pytest.raises(voice_service.VoiceError):
        voice_service.import_audio(source, language="en")

    assert source.read_bytes() == b"audio-content"


def test_import_audio_keeps_source_when_language_is_invalid(tmp_path):
    source = tmp_path / "recording.wav"
    source.write_bytes(b"audio-content")

    with pytest.raises(voice_service.VoiceError):
        voice_service.import_audio(source, language="unsupported")

    assert source.read_bytes() == b"audio-content"
