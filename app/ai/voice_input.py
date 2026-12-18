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
from app.models import AIExtraction, Student, VoiceSession
from app.validation.student_schema import StudentInput
from app.validation.voice_schema import StudentVoiceExtraction

REQUIRED_STUDENT_FIELDS = ("first_name", "father_name", "admission_date")
LOW_CONFIDENCE_THRESHOLD = 0.7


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
    summary = build_review_summary(extraction_id, validated)
    with database.SessionLocal() as db:
        row = db.get(AIExtraction, int(extraction_id))
        stored_confidence = row.confidence_score if row is not None else None
    if (
        stored_confidence is not None
        and stored_confidence < LOW_CONFIDENCE_THRESHOLD
        and "low_confidence" not in summary["uncertain_fields"]
    ):
        summary["uncertain_fields"] = sorted(set(summary["uncertain_fields"]) | {"low_confidence"})
    return summary


def _student_core_fields(values: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields that belong to ``StudentInput`` (drops draft-only extras)."""
    allowed = set(StudentInput.model_fields)
    return {k: v for k, v in (values or {}).items() if k in allowed}


def validate_manual_draft_payload(values: dict[str, Any]) -> dict[str, Any]:
    """Validate preview form edits against ``StudentVoiceExtraction`` + ``StudentInput``."""
    draft = StudentVoiceExtraction.model_validate(values).model_dump(mode="json")
    missing = [field for field in REQUIRED_STUDENT_FIELDS if not draft.get(field)]
    uncertain = []
    if draft.get("confidence_score") is not None and draft["confidence_score"] < LOW_CONFIDENCE_THRESHOLD:
        uncertain.append("low_confidence")
    if missing:
        uncertain.extend(missing)
    student_errors: list[str] = []
    try:
        StudentInput.model_validate(_student_core_fields(draft))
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


def _session_transcript_for_extraction(extraction_id: int) -> str:
    """Return the stored transcript for the extraction's voice session, if any."""
    with database.SessionLocal() as db:
        extraction = db.get(AIExtraction, int(extraction_id))
        if extraction is None:
            return ""
        session = db.get(VoiceSession, extraction.session_id)
        return (session.transcript or "") if session is not None else ""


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
    confirm_low_confidence: bool = False,
) -> tuple[int, str]:
    """Commit only after explicit human confirmation via ``voice_service``.

    Deterministic review gates (never model-decided):
    * Required fields and Pydantic validation must pass.
    * A low-confidence transcript (< 0.7) cannot be saved silently; the human
      must set ``confirm_low_confidence=True`` after reviewing every field.
    * A transcript flagged as a forbidden operation or destructive request is
      refused outright and can never create a student record.
    """
    summary = validate_manual_draft_payload(values)
    with database.SessionLocal() as _db:
        _row = _db.get(AIExtraction, int(extraction_id))
        stored_conf = _row.confidence_score if _row is not None else None
    if stored_conf is not None and stored_conf < LOW_CONFIDENCE_THRESHOLD and not confirm_low_confidence:
        raise vs.VoiceError(
            "Transcription confidence is low. Review every field and explicitly confirm "
            "the low-confidence draft before saving."
        )
    if summary["missing_fields"]:
        raise vs.VoiceError(
            "Required fields are missing: " + ", ".join(summary["missing_fields"])
        )
    if summary["validation_errors"]:
        raise vs.VoiceError("Draft validation failed: " + "; ".join(summary["validation_errors"]))
    if "low_confidence" in summary["uncertain_fields"] and not confirm_low_confidence:
        raise vs.VoiceError(
            "Transcription confidence is low. Review every field and explicitly confirm "
            "the low-confidence draft before saving."
        )

    transcript = _session_transcript_for_extraction(extraction_id)
    if transcript:
        safety = assess_transcript_safety(transcript)
        if not safety["safe_for_data_entry"]:
            conv.log_voice_event(
                "STT", voice_session_id=None, language=None,
                preview_text=transcript[:120], status="BLOCKED",
            )
            raise vs.VoiceError(
                safety["blocked_reason"] or "Voice transcript was flagged as unsafe for data entry."
            )

    with database.SessionLocal() as db:
        row = db.get(AIExtraction, int(extraction_id))
        if row is None:
            raise vs.VoiceError("Pending extraction not found.")
        draft_confidence = row.confidence_score
    if draft_confidence is not None and draft_confidence < LOW_CONFIDENCE_THRESHOLD and not confirm_low_confidence:
        raise vs.VoiceError(
            "Stored extraction confidence is low. Explicit human confirmation is required before saving."
        )

    student_id, code = vs.approve_student_draft(
        extraction_id,
        _student_core_fields(values),
        program_id,
        enrollment_start_date,
        guardian_name=guardian_name,
        guardian_phone=guardian_phone,
        guardian_relationship=guardian_relationship,
        actor=actor,
        confirm_possible_duplicate=confirm_possible_duplicate,
    )
    conv.log_voice_event(
        "RECORD", voice_session_id=None, language=None,
        preview_text=f"Approved student {code} after human review", status="APPROVED",
    )
    return student_id, code


def reject_pending_extraction(extraction_id: int) -> None:
    vs.reject_extraction(extraction_id)

LANGUAGE_NAMES = {"ps": "Pashto", "fa": "Dari", "en": "English"}


def voice_workflow_guide() -> dict[str, Any]:
    """Describe the mandatory human-review voice workflow (Task 6)."""
    return {
        "languages": LANGUAGE_NAMES,
        "steps": [
            "1. Administrator records or imports audio.",
            "2. Faster-Whisper transcribes locally (no automatic model download).",
            "3. Local AI extracts proposed fields; the transcript is untrusted data.",
            "4. Pydantic validates every field and duplicates are flagged.",
            "5. The Administrator reviews and may correct every field.",
            "6. The Administrator explicitly confirms (and confirms low confidence if flagged).",
            "7. The existing voice service saves Student/Guardian/Enrollment atomically.",
            "8. The action is written to the audit log.",
        ],
        "low_confidence_threshold": LOW_CONFIDENCE_THRESHOLD,
        "silent_save_prevented": True,
    }


def prepare_student_voice_draft(
    transcript: str,
    *,
    language: str = "ps",
    session_id: int | None = None,
) -> dict[str, Any]:
    """Create a DRAFT-only voice intake record from typed/transcribed text.

    The assistant may *propose* a student draft from a transcript, but the
    draft is stored as an ``AIExtraction`` with ``review_status='Pending'``.
    Nothing is written to ``students`` until the human review in
    :func:`approve_reviewed_student` succeeds. If the transcript is flagged as
    unsafe the draft is refused.
    """
    from app.ai.ai_security import (
        inspect_for_injection,
        is_forbidden_operation,
        wrap_untrusted_content,
    )

    text_value = (transcript or "").strip()
    if not text_value:
        raise vs.VoiceError("Transcript cannot be empty.")
    if len(text_value) > 20_000:
        raise vs.VoiceError("Transcript is too long.")
    if language not in LANGUAGE_NAMES:
        raise vs.VoiceError("Language must be Pashto (ps), Dari (fa) or English (en).")
    warnings = inspect_for_injection(text_value)
    forbidden, reason = is_forbidden_operation(text_value)
    if forbidden:
        raise vs.VoiceError(reason or "Transcript contains a forbidden operation.")
    if "destructive_request" in warnings:
        raise vs.VoiceError("Voice transcripts cannot trigger destructive database actions.")

    payload = StudentVoiceExtraction().model_dump(mode="json")
    with database.SessionLocal.begin() as db:
        if session_id is not None:
            session = db.get(VoiceSession, int(session_id))
            if session is None:
                raise vs.VoiceError("Voice session not found.")
        else:
            session = VoiceSession(
                student_id=None, audio_path=None, language=language,
                transcript=text_value, session_status="Transcribed",
                created_at=vs._now().isoformat(),
            )
            db.add(session)
            db.flush()
        extraction = AIExtraction(
            session_id=session.session_id,
            extracted_data=vs.json.dumps(payload, ensure_ascii=False),
            confidence_score=None,
            review_status="Pending",
            created_at=vs._now().isoformat(),
        )
        db.add(extraction)
        db.flush()
        extraction_id = extraction.extraction_id
        session_id_value = session.session_id
    conv.log_voice_event(
        "IMPORT", voice_session_id=session_id_value, language=language,
        preview_text="draft prepared by AI assistant", status="PENDING",
    )
    return {
        "status": "DRAFT_PENDING_REVIEW",
        "extraction_id": extraction_id,
        "session_id": session_id_value,
        "language": language,
        "fenced_transcript": wrap_untrusted_content(f"voice_session:{session_id_value}", text_value),
        "injection_warnings": sorted(set(warnings)),
        "review_required": True,
        "note": "Draft only. Nothing is saved to students until the Administrator reviews every field and confirms.",
    }


def student_registration_draft_summary(values: dict[str, Any]) -> dict[str, Any]:
    """Return the review summary for a proposed student registration draft."""
    summary = validate_manual_draft_payload(values)
    summary["draft_only"] = True
    summary["requires_human_confirmation"] = True
    return summary


def lookup_student_by_id(student_id: int) -> dict[str, Any] | None:
    with database.SessionLocal() as db:
        row = db.get(Student, int(student_id))
        if row is None:
            return None
        return {
            "student_id": row.student_id,
            "student_code": row.student_code,
            "full_name": f"{row.first_name} {row.last_name or ''}".strip(),
        }
