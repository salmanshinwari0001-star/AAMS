# Phase 5 — Voice Workflow and Human Review Gates

Adeeb Management System (AAMS) · Phase 5

Voice input is **draft-only** and always requires explicit human review before
any record is written to the `students` table. The existing
`app/voice_service.py` pipeline is preserved and extended.

## 1. Pipeline

```
Audio recording/import
      │  voice_input.record_audio / import_audio_file  (voice_service)
      ▼
VoiceSession (app/models.py)   session_status: Captured → Transcribed → Processed/Failed
      │  voice_input.transcribe_audio_session  (local Faster-Whisper, no downloads)
      ▼
AIExtraction (app/models.py)   review_status: Pending → Approved / Rejected
      │  voice_input.extract_and_validate_draft  /  prepare_student_voice_draft
      ▼
Human review form (validate_manual_draft_payload → missing fields, duplicates, uncertainty)
      │  voice_input.approve_reviewed_student  (explicit confirmation)
      ▼
student_service / Student + Enrollment written (with AuditLog CREATE_FROM_VOICE_APPROVAL)
```

## 2. Deterministic review gates

Implemented in `app/ai/voice_input.py`:

* **`LOW_CONFIDENCE_THRESHOLD = 0.7`** — if the extracted draft's
  `confidence_score` is below `0.7`, `validate_manual_draft_payload` adds
  `"low_confidence"` to `uncertain_fields`, and `approve_reviewed_student`
  **refuses to save** unless the caller passes `confirm_low_confidence=True`
  after reviewing every field. The stored `AIExtraction.confidence_score` is
  also checked, so an unconfirmed low-confidence draft can never slip through.
* **Missing fields** — `first_name`, `father_name`, `admission_date` are required;
  missing fields block approval and are returned in `missing_fields`.
* **Pydantic validation** — `StudentInput` validation must pass on the core
  fields; validation errors block approval.
* **Possible duplicates** — `voice_service.find_possible_duplicates` flags
  candidates; `approve_reviewed_student` requires
  `confirm_possible_duplicate=True` before saving a likely duplicate.
* **Destructive / forbidden transcript** — `assess_transcript_safety` runs
  `inspect_for_injection` + `is_forbidden_operation` on the stored transcript.
  A transcript flagged as a destructive request (e.g. “delete all students”) or a
  forbidden operation is **refused outright** — `confirm_low_confidence=True`
  cannot override it, and the event is logged as `BLOCKED`.
* **Language** — `ps` / `fa` / `en` only (`LANGUAGE_NAMES`).

## 3. Helper API (Phase 5 additions)

* `voice_input.voice_workflow_guide()` — explains the review steps and gates.
* `voice_input.prepare_student_voice_draft(transcript, language=..., session_id=...)`
  — creates a DRAFT only (`AIExtraction.review_status='Pending'`), refuses unsafe
  transcripts, returns `status="DRAFT_PENDING_REVIEW"`.
* `voice_input.student_registration_draft_summary(values)` — review summary.
* `voice_input.lookup_student_by_id(student_id)` — minimal lookup for linking.
* `voice_input.approve_reviewed_student(..., confirm_low_confidence=...)` — the
  single approval entry point (now enforces the gates above).

## 4. Speech output (`app/ai/voice_output.py`)

`LocalSpeechOutput` uses only local engines (`pyttsx3`, or `windows_sapi` on
Windows). If no engine is available it raises `VoiceOutputError` — it never
falls back to a network or an unexpected shell. `MAX_TTS_CHARS = 4000`.

## 5. What a human must always do

1. Record or import audio (or paste a transcript).
2. Review the transcribed/extracted fields in the preview form.
3. Fix missing or wrong fields; acknowledge any duplicate warnings.
4. Explicitly confirm a low-confidence draft after reading it.
5. Approve — only then is the Student + Enrollment written and audited.
