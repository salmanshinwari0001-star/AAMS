"""Local text-to-speech and audio playback wrapper.

Uses optional ``pyttsx3`` (Windows SAPI5 / offline) when installed, or safe
parameterized Windows PowerShell ``System.Speech`` invocation on Windows.
Never interpolates user text into shell commands and never downloads models.
"""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from app.ai import conversation_service as conv
from app.ai.ai_security import redact_secrets

MAX_TTS_CHARS = 4000


class VoiceOutputError(RuntimeError):
    """Raised when local TTS or playback is unavailable or fails."""


class LocalSpeechOutput:
    """Thread-safe local TTS wrapper with stop support."""

    def __init__(self):
        self._stop_event = threading.Event()
        self._active_engine: Any = None
        self._active_proc: subprocess.Popen | None = None

    def available_engines(self) -> list[str]:
        engines: list[str] = []
        try:
            import pyttsx3  # noqa: F401
            engines.append("pyttsx3")
        except ImportError:
            pass
        if os.name == "nt":
            engines.append("windows_sapi")
        return engines

    def speak(self, text: str, *, engine_choice: str = "auto", language: str = "en",
              voice: str = "", rate: int = 165) -> dict[str, Any]:
        cleaned = redact_secrets(text).strip()
        if not cleaned:
            raise VoiceOutputError("No text provided for speech output.")
        if engine_choice == "disabled":
            raise VoiceOutputError("Text-to-speech is disabled in AI Settings.")
        if len(cleaned) > MAX_TTS_CHARS:
            cleaned = cleaned[:MAX_TTS_CHARS]

        self._stop_event.clear()
        engines = self.available_engines()
        selected = engine_choice
        if selected == "auto":
            selected = engines[0] if engines else ""
        if not selected or selected not in engines:
            conv.log_voice_event("TTS", language=language, preview_text=cleaned[:80], status="UNAVAILABLE")
            raise VoiceOutputError(
                "No local text-to-speech engine is available. Install optional 'pyttsx3' "
                "or run on Windows with System.Speech."
            )

        try:
            if selected == "pyttsx3":
                import pyttsx3
                tts = pyttsx3.init()
                self._active_engine = tts
                tts.setProperty("rate", max(80, min(int(rate), 300)))
                if voice:
                    for item in tts.getProperty("voices") or []:
                        if voice.lower() in (getattr(item, "id", "") + " " + getattr(item, "name", "")).lower():
                            tts.setProperty("voice", item.id)
                            break
                tts.say(cleaned)
                tts.runAndWait()
                self._active_engine = None
            elif selected == "windows_sapi":
                # Pass text via environment variable so no text is ever interpolated into PowerShell code.
                env = os.environ.copy()
                env["AMS_TTS_TEXT"] = cleaned
                env["AMS_TTS_RATE"] = str(max(-10, min(10, (int(rate) - 165) // 15)))
                ps_script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$s.Rate = [int]$env:AMS_TTS_RATE; "
                    "$s.Speak($env:AMS_TTS_TEXT)"
                )
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._active_proc = proc
                proc.wait(timeout=120)
                self._active_proc = None
            conv.log_voice_event("TTS", language=language, preview_text=cleaned[:80], status="OK")
            return {"ok": True, "engine": selected, "chars": len(cleaned)}
        except Exception as exc:
            self._active_engine = None
            self._active_proc = None
            conv.log_voice_event("TTS", language=language, preview_text=str(exc)[:120], status="FAILED")
            raise VoiceOutputError(f"Speech output failed: {redact_secrets(str(exc))}") from exc

    def stop(self) -> None:
        from contextlib import suppress

        self._stop_event.set()
        if self._active_engine is not None:
            with suppress(OSError, RuntimeError, AttributeError):
                self._active_engine.stop()
            self._active_engine = None
        if self._active_proc is not None:
            with suppress(OSError, RuntimeError):
                self._active_proc.terminate()
            self._active_proc = None


def play_audio_file(path: str | Path) -> dict[str, Any]:
    """Play a local WAV/audio file using optional ``sounddevice`` + ``soundfile``."""
    target = Path(path)
    if not target.is_file():
        raise VoiceOutputError("Audio file not found.")
    try:
        import sounddevice as sd
        import soundfile as sf
    except ImportError as exc:
        raise VoiceOutputError(
            "Audio playback requires optional voice dependencies (sounddevice/soundfile)."
        ) from exc
    try:
        data, sample_rate = sf.read(str(target), dtype="float32")
        sd.play(data, sample_rate)
        sd.wait()
        return {"ok": True, "file": target.name}
    except Exception as exc:
        raise VoiceOutputError(f"Audio playback failed: {exc}") from exc
