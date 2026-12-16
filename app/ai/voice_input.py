"""Voice input wrapper reusing ``app.voice_service`` and Pydantic schemas.

Enforces strict human-review workflow: audio -> transcript -> structured draft
-> Pydantic validation -> duplicate check -> preview form -> explicit approval.
Never auto-creates students or financial records from unconfirmed speech.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select

from app import database
from app import voice_service as vs
from app.ai import conversation_service as conv
from app.ai.ai_security import (
    inspect_for_injection,
    is_forbidden_operation,
    wrap_untrusted_content,
)
from app.models import AIExtraction, VoiceSession
from app.validation.student_schema import StudentInput
from app.validation.voice_schema import StudentVoiceExtraction

REQUIRED_STUDENT_FIELDS = ("first_name", "father_name", "admission_date")


def record_audio(duration_seconds: int = 15, language: str | None = "ps") -> int:
    try:
        session_id = vs.record_microphone(int(duration_seconds), language=language)
        conv.log_voice_event(
            "RECORD", voice_session_id=session_id, language=language,
            duration_seconds=float(duration_seconds), status="OK",
        )
        return session_id
    except Exception as exc:
        conv.log_voice_event(
            "RECORD", language=language, duration_seconds=float(duration_seconds),
            preview_text=str(exc), status="FAILED",
        )
        raise


def import_audio_file(path: str | Path, language: str | None = "ps") -> int:
    try:
        session_id = vs.import_audio(path, language=language)
        conv.log_voice_event(
            "IMPORT", voice_session_id=session_id, language=language,
            preview_text=Path(path).name, status="OK",
        )
        return session_id
    except Exception as exc:
        conv.log_voice_event(
            "IMPORT", language=language, preview_text=str(exc), status="FAILED",
        )
        raise


def transcribe_audio_session(session_id: int, model_dir: str | Path,
                             language: str | None = None) -> dict[str, Any]:
    """Transcribe locally with Faster-Whisper and flag any injection attempts."""
    if not str(model_dir or "").strip():
        raise vs.VoiceError(
            "Configure a local Faster-Whisper model directory in AI Settings first; "
            "automatic downloads are disabled."
        )
    transcript = vs.transcribe_session(session_id, model_dir, language=language)
    warnings = inspect_for_injection(transcript)
    forbidden, reason = is_forbidden_operation(transcript)
    if forbidden:
        warnings.append("forbidden_operation")
    conv.log_voice_event(
        "STT", voice_session_id=session_id, language=language,
        preview_text=transcript[:120],
        status="FLAGGED" if warnings else "OK",
    )
    return {
        "session_id": session_id,
        "transcript": transcript,
        "fenced_transcript": wrap_untrusted_content(f"voice_session:{session_id}", transcript),
        "injection_warnings": sorted(set(warnings)),
        "blocked_reason": reason if forbidden else None,
    }


def extract_and_validate_draft(session_id: int, model_name: str,
                               ollama_host: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    """Run local extraction, validate via Pydantic, detect duplicates and missing fields."""
    extraction_id = vs.extract_student_draft(session_id, model_name, ollama_host=ollama_host)
    draft = vs.get_pending_extraction(extraction_id)
    validated = StudentVoiceExtraction.model_validate(draft).model_dump(mode="json")
    return build_review_summary(extraction_id, validated)


def validate_manual_draft_payload(values: dict[str, Any]) -> dict[str, Any]:
    """Validate preview form edits against ``StudentVoiceExtraction`` + ``StudentInput``."""
    draft = StudentVoiceExtraction.model_validate(values).model_dump(mode="json")
    missing = [field for field in REQUIRED_STUDENT_FIELDS if not draft.get(field)]
    uncertain = []
    if draft.get("confidence_score") is not None and draft["confidence_score"] < 0.7:
        uncertain.append("low_confidence")
    if missing:
        uncertain.extend(missing)
    student_errors: list[str] = []
    try:
        StudentInput.model_validate(draft)
    except ValueError as exc:
        student_errors.append(str(exc))
    duplicates = vs.find_possible_duplicates(draft)
    return {
        "draft": draft,
        "missing_fields": missing,
        "uncertain_fields": sorted(set(uncertain)),
        "validation_errors": student_errors,
        "duplicates": duplicates,
        "ready_to_approve": not missing and not student_errors,
    }


def build_review_summary(extraction_id: int, draft: dict[str, Any]) -> dict[str, Any]:
    summary = validate_manual_draft_payload(draft)
    summary["extraction_id"] = extraction_id
    return summary


def assess_transcript_safety(transcript: str) -> dict[str, Any]:
    """Scan a voice transcript for unsafe commands before any preview or chat handoff."""
    warnings = inspect_for_injection(transcript)
    forbidden, reason = is_forbidden_operation(transcript)
    if forbidden:
        warnings.append("forbidden_operation")
    return {
        "safe_for_data_entry": not forbidden and "destructive_request" not in warnings,
        "warnings": sorted(set(warnings)),
        "blocked_reason": reason or (
            "Voice transcripts cannot trigger destructive database actions."
            if "destructive_request" in warnings
            else None
        ),
        "fenced_transcript": wrap_untrusted_content("voice_transcript", transcript),
    }


def list_voice_sessions(limit: int = 100) -> list[dict[str, Any]]:
    """List recorded/imported voice sessions with pending extraction IDs."""
    with database.SessionLocal() as db:
        sessions = db.scalars(
            select(VoiceSession).order_by(VoiceSession.session_id.desc()).limit(int(limit))
        ).all()
        items = []
        for s in sessions:
            ext = db.scalar(
                select(AIExtraction)
                .where(AIExtraction.session_id == s.session_id)
                .order_by(AIExtraction.extraction_id.desc())
            )
            items.append({
                "session_id": s.session_id,
                "student_id": s.student_id,
                "language": s.language or "",
                "status": s.session_status,
                "transcript": s.transcript or "",
                "created_at": s.created_at,
                "extraction_id": ext.extraction_id if ext else None,
                "review_status": ext.review_status if ext else None,
            })
        return items


def approve_reviewed_student(
    extraction_id: int,
    values: dict[str, Any],
    program_id: int,
    enrollment_start_date: str,
    *,
    guardian_name: str | None = None,
    guardian_phone: str | None = None,
    guardian_relationship: str | None = None,
    actor: str | None = None,
    confirm_possible_duplicate: bool = False,
) -> tuple[int, str]:
    """Commit only after explicit user confirmation via existing ``voice_service``."""
    return vs.approve_student_draft(
        extraction_id,
        values,
        program_id,
        enrollment_start_date,
        guardian_name=guardian_name,
        guardian_phone=guardian_phone,
        guardian_relationship=guardian_relationship,
        actor=actor,
        confirm_possible_duplicate=confirm_possible_duplicate,
    )


def reject_pending_extraction(extraction_id: int) -> None:
    vs.reject_extraction(extraction_id)
