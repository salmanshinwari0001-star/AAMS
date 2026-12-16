"""Tests for voice input validation, duplicate review, safety checks and TTS errors."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import voice_service as vs
from app.ai import conversation_service as conv
from app.ai import voice_input
from app.ai.voice_output import LocalSpeechOutput, VoiceOutputError
from app.student_service import save_student


def test_voice_import_validation_and_missing_local_model(tmp_path):
    bad = tmp_path / "script.exe"
    bad.write_bytes(b"not audio")
    with pytest.raises(vs.VoiceError, match="WAV"):
        voice_input.import_audio_file(bad, language="ps")

    wav = tmp_path / "sample.wav"
    wav.write_bytes(b"RIFF0000WAVEfmt ")
    sid = voice_input.import_audio_file(wav, language="ps")
    assert sid >= 1

    with pytest.raises(vs.VoiceError, match="Faster-Whisper model directory"):
        voice_input.transcribe_audio_session(sid, "", language="ps")

    with pytest.raises(vs.VoiceError, match="between 1 and 180"):
        voice_input.record_audio(0, language="ps")


def test_voice_draft_validation_highlights_missing_and_duplicates():
    today_text = date.today().isoformat()
    save_student({"first_name": "Salim", "father_name": "Wahid", "admission_date": today_text})

    # Missing required father_name & admission_date -> flagged, not ready.
    incomplete = voice_input.validate_manual_draft_payload({"first_name": "Salim"})
    assert "father_name" in incomplete["missing_fields"]
    assert "admission_date" in incomplete["missing_fields"]
    assert incomplete["ready_to_approve"] is False
    assert len(incomplete["duplicates"]) == 1

    # Future date rejected by Pydantic.
    with pytest.raises(ValueError, match="Future dates"):
        voice_input.validate_manual_draft_payload({
            "first_name": "Test",
            "father_name": "Father",
            "admission_date": (date.today() + timedelta(days=2)).isoformat(),
        })


def test_tts_handles_disabled_empty_and_missing_engine(monkeypatch):
    tts = LocalSpeechOutput()
    with pytest.raises(VoiceOutputError, match="No text"):
        tts.speak("   ")
    with pytest.raises(VoiceOutputError, match="disabled"):
        tts.speak("Hello", engine_choice="disabled")
    monkeypatch.setattr(tts, "available_engines", list)
    with pytest.raises(VoiceOutputError, match="No local text-to-speech engine"):
        tts.speak("Salam", engine_choice="auto")
    assert any(h["mode"] == "TTS" for h in conv.list_voice_history())


def test_voice_history_records_events(tmp_path):
    wav = tmp_path / "note.wav"
    wav.write_bytes(b"RIFF0000WAVEfmt ")
    voice_input.import_audio_file(wav, language="fa")
    sessions = voice_input.list_voice_sessions()
    assert len(sessions) == 1
    assert sessions[0]["language"] == "fa"
    assert any(h["mode"] == "IMPORT" for h in conv.list_voice_history())
