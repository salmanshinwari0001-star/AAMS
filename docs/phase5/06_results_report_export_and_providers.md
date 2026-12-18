# Phase 5 — Results, Report Export, and Provider Status

Adeeb Management System (AAMS) · Phase 5

## 1. Published results and result entry (`app/ai/results_service.py`)

Backed by the `exam_results` table (`app/results_models.py`).

| Function | Purpose |
|---|---|
| `published_results_for_student(student_id, limit=50)` | PUBLISHED results only |
| `list_published_results(program_id=None, limit=50)` | PUBLISHED results (optionally by program) |
| `list_drafts(limit=50)` | DRAFT results for administrator review (not visible to students) |
| `create_result_draft(enrollment_id, exam_title, exam_date, total_marks, marks_obtained, subject, grade, remarks, actor, publish=False)` | validate + persist a DRAFT (or PUBLISHED only when `publish=True`), audited via `AuditLog` |
| `publish_result(result_id, actor)` | publish a DRAFT (administrator action) |
| `student_lookup(student_id)` | minimal student identity |

Validation rules: exam title required; `exam_date` must be `YYYY-MM-DD` and not
in the future; marks are numeric and stored in minor units (×100); total > 0 and
`0 ≤ marks_obtained ≤ total`; enrollment must exist and be `Active`/`Completed`.

AI path: tool `propose_result_entry` (permission `admin_write`, category
`PREPARE_DRAFT`) always queues approval and **never auto-publishes**
(`publish=False`); publishing a draft is a separate explicit `publish_result`
call recorded as `PUBLISH_EXAM_RESULT`.

## 2. Report export (`app/ai/report_export_service.py`)

Backed by the `report_exports` table (`app/export_models.py`).

* `ALLOWED_REPORTS` = the codes in `teacher_reports.REPORT_DEFINITIONS`:
  `TEACHER_DIRECTORY`, `TEACHER_PROFILE`, `TEACHER_ASSIGNMENTS`,
  `COMMISSION_RATES`, `TEACHER_ATTENDANCE`, `TEACHER_LEAVES`,
  `MONTHLY_COMMISSION`, `SALARY_REGISTER`, `SALARY_PAYMENTS`,
  `OUTSTANDING_SALARIES`, `QUALIFICATIONS_DOCUMENTS`, `PAYROLL_SUMMARY`.
* `request_export(report_code, params, export_format, requested_by)` — validate
  code + format (`CSV`/`PDF`) and create a `REQUESTED` row; **nothing is written
  to disk**.
* `get_export`, `list_exports`, `reject_export`.
* `execute_export(export_id, actor)` — writes the file **only** under
  `DATA_DIR/exports` (CSV via `teacher_reports.export_csv`, PDF via
  `export_pdf`), records `EXPORTED` + `file_path`, or `FAILED` with a redacted error.

AI path: tool `request_report_export` (permission `write`, category `EXPORT`)
queues approval; the approved execution performs request + execute together.

## 3. Provider status and offline behaviour (`app/ai/providers.py`)

`AIAssistantService.provider_status()` returns a dict including
`provider`, `external`, `configured`, `reason`, `privacy_approval_required`.
`AIAssistantService.test_provider()` runs `test_provider_connection` (network
probe only for local/approved providers).

Rules:

* `provider="none"` → disabled, offline-only, core AAMS unaffected.
* Ollama → loopback only.
* External providers → refused unless `external_provider_approved=True`.
* Provider failure raises `AgentConfigError` / returns an error status; the AI
  chat shows an error but the rest of AAMS continues to work. Tested by
  `test_ai_provider_failure_does_not_break_core_aams`.

## 4. GUI exposure

* **Published results** screen (`app/ui/ai/results_widget.py`) — view published
  results per student and prepare a DRAFT result entry.
* **Export report** screen (`app/ui/ai/report_export_widget.py`) — request an
  export, then explicitly approve-and-execute or reject.
* **AI Settings** (`app/ui/ai/ai_settings_widget.py`) — external-provider
  privacy approval checkbox, WhatsApp provider fields, retention day spinners,
  and **Purge expired history**.
* **AI Assistant top bar** — provider badge (Offline / Local (Ollama) / External
  approved/not approved) and an **AI language** selector (Follow UI language /
  English / پښتو / دري) passed to `AIAssistantService.send_message(language=...)`.
