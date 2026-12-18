# Phase 5 — Database Schema and Audit Entities

Adeeb Management System (AAMS) · Phase 5

All storage is **unencrypted local SQLite/json** (as requested: no encryption layer).
Two SQLite files are used:

1. **Main AAMS database** (`data/ams.db` on Linux/macOS, `%LOCALAPPDATA%…` on Windows)
   — business data + new Phase 5 tables (`schema_version = 11`).
2. **AI assistant database** (`data/ai_assistant.db`) — conversation history,
   approvals, tool-execution audit, voice history (raw SQLite, managed by
   `app/ai/conversation_service.py`).

## 1. Schema version

`app/migration_service.py`: `CURRENT_SCHEMA_VERSION = 11`.
Migration **11** (`_migration_11_ai_communications`) runs `create_all` for the
four new tables and installs one guard trigger.

## 2. New Phase 5 tables (migration 11)

### `whatsapp_consents` — `app/messaging_models.py` → `WhatsAppConsent`

| Column | Type | Notes |
|---|---|---|
| `consent_id` | Integer PK | |
| `guardian_id` | FK `guardians.guardian_id` (nullable) | optional link |
| `phone` | String | normalized E.164 `+<cc><number>` |
| `status` | String | `OPT_IN` \| `OPT_OUT` \| `UNKNOWN` (CHECK) |
| `consent_source` | String | e.g. `parent_visit`, `phone_call` |
| `consent_at` | String (ISO) | |
| `recorded_by` | String | human actor |
| `notes` | Text nullable | |

### `whatsapp_messages` — `WhatsAppMessage`

| Column | Type | Notes |
|---|---|---|
| `message_id` | Integer PK | |
| `student_id` | FK `students.student_id` | |
| `guardian_id` | FK `guardians.guardian_id` nullable | |
| `recipient_phone` | String | must be verified E.164 |
| `recipient_name` | String | snapshot |
| `template_kind` | String | CHECK: `FEE_REMINDER`, `COURSE_ANNOUNCEMENT`, `EXAM_RESULT`, `CERTIFICATE_READY`, `GENERAL` |
| `language` | String | CHECK `ps` \| `fa` \| `en` |
| `body` | Text | rendered message (redacted) |
| `status` | String | CHECK: `DRAFT`, `APPROVED`, `REJECTED`, `CANCELLED`, `QUEUED`, `SUBMITTED`, `SENT`, `DELIVERED`, `READ`, `FAILED` |
| `provider` | String | `draft_only` \| `meta_cloud` |
| `provider_message_id` | String nullable | provider receipt id |
| `dedupe_key` | String UNIQUE | sha256-based duplicate guard |
| `consent_snapshot` | Integer | 1 when recipient was OPT_IN at creation/approval |
| `conversation_id` | Integer nullable | AI conversation link |
| `created_by`, `created_at` | String | |
| `approved_by`, `approved_at` | String nullable | human approver |
| `submitted_at`, `provider_status_at` | String nullable | |
| `error` | Text nullable | |
| `updated_at` | String | |

Guard trigger: **`trg_whatsapp_message_no_delete_sent`** — prevents deleting a
row once it has been submitted/sent (`provider_message_id IS NOT NULL`).

### `exam_results` — `app/results_models.py` → `ExamResult`

| Column | Type | Notes |
|---|---|---|
| `result_id` | Integer PK | |
| `enrollment_id` | FK `student_enrollments.enrollment_id` | |
| `exam_title` | String(160) | |
| `exam_date` | String | YYYY-MM-DD, no future dates |
| `subject` | String nullable | |
| `total_marks_minor` | Integer | marks stored ×100 |
| `marks_obtained_minor` | Integer | 0 ≤ obtained ≤ total |
| `grade` | String nullable | |
| `status` | String | CHECK `DRAFT` \| `PUBLISHED` \| `REVOKED` |
| `remarks` | Text nullable | |
| `recorded_by`, `recorded_at` | String | |
| `published_at` | String nullable | only set by `publish_result` |

### `report_exports` — `app/export_models.py` → `ReportExport`

| Column | Type | Notes |
|---|---|---|
| `export_id` | Integer PK | |
| `report_code` | String | must be in `report_export_service.ALLOWED_REPORTS` |
| `export_format` | String | `CSV` \| `PDF` |
| `params_json` | Text | JSON params (period_id, teacher_id, …) |
| `status` | String | CHECK `REQUESTED` \| `APPROVED` \| `EXPORTED` \| `REJECTED` \| `FAILED` |
| `requested_by`, `created_at` | String | |
| `completed_at` | String nullable | set on EXPORTED / REJECTED / FAILED |
| `file_path` | Text nullable | under `DATA_DIR/exports` only |
| `error` | Text nullable | redacted failure reason |

Execution is claimed atomically: the row moves `REQUESTED → APPROVED` inside the
first transaction (so a second concurrent execution is refused), then
`APPROVED → EXPORTED` or `APPROVED → FAILED` after the file is written.

## 3. AI assistant database tables (`conversation_service.py`)

Created in `ai_assistant.db` (raw SQLite; indexes included):

### `ai_conversations`
`conversation_id` PK, `title`, `module_context`, `language`, `created_at`, `updated_at`.

### `ai_messages`
`message_id` PK, `conversation_id` FK→ai_conversations (ON DELETE CASCADE),
`role`, `content`, `created_at`, …

### `ai_approvals` (existing, retained)
`approval_id` PK, `conversation_id`, `tool_name`, `module`, `permission`,
`args_json`, `preview_text`, `status` (`PENDING`/`APPROVED`/`REJECTED`/`EXECUTED`/`FAILED`),
`requested_by`, `created_at`, `decided_by`, `decision_note`, `decided_at`,
`result_json`, `executed_at`.

### `ai_activity_logs`, `ai_voice_history` (existing)
Append-only activity / voice event trails.

### `ai_tool_executions` (NEW — Phase 5 required entity `AIToolExecution`)

| Column | Notes |
|---|---|
| `execution_id` | PK AUTOINCREMENT |
| `conversation_id` | nullable link to conversation |
| `actor_administrator_id` | authenticated Administrator id (when available) |
| `tool_name` | |
| `action_category` | `READ` \| `PREPARE_DRAFT` \| `WRITE` \| `EXPORT` \| `MESSAGE` \| `BLOCKED` \| `APPROVAL` |
| `permission` | `read` \| `write` \| `admin_write` |
| `target_entity_type` | e.g. `students`, `enrollments`, `WhatsApp` |
| `target_entity_id` | string id |
| `arguments_fingerprint` | sha256[:16] (no raw PII) |
| `parameters` | redacted JSON snapshot, ≤2000 chars |
| `status` | `RUNNING` \| `QUEUED` \| `EXECUTED` \| `FAILED` \| `REJECTED` \| `BLOCKED` |
| `approval_status` | `PENDING` \| `APPROVED` \| `REJECTED` (nullable) |
| `approval_id` | link to `ai_approvals` |
| `error_code` | e.g. `UNKNOWN_TOOL`, `INVALID_ARGUMENTS`, `ADMIN_AUTHORIZATION_REQUIRED`, `TOOL_DISABLED` |
| `duration_ms` | |
| `created_at`, `completed_at` | |

### `ai_execution_audit` (NEW — Phase 5 required entity `AIExecutionAudit`)

Append-only audit copy of each execution lifecycle event:

`audit_id` PK, `execution_id`, `conversation_id`, `actor_administrator_id`,
`tool_name`, `action_category`, `target_entity_type`, `target_entity_id`,
`status`, `approval_status`, `error_code`, `detail` (redacted), `created_at`,
`completed_at`.

## 4. `AIApprovalRequest` (Phase 5 entity → `ai_approvals`)

Required attributes are present: `approval_id` (id), `conversation_id`,
`tool_name`, `module`, `permission`, `args_json`, `preview_text`, `status`,
`requested_by` (actor), `created_at`, `decided_by`, `decision_note`,
`decided_at`, `result_json`, `executed_at`.

`actor_administrator_id` is recorded on the linked `ai_tool_executions` row
(`mark_approval_executed`).

## 5. Relationship summary

```
ai_conversations 1 ── * ai_messages
ai_conversations 1 ── * ai_tool_executions 1 ── * ai_execution_audit
ai_approvals 1 ── 1 ai_tool_executions (approval_id)
students 1 ── * whatsapp_messages （guardian_id optional）
students 1 ── * student_enrollments 1 ── * exam_results
report_exports (standalone; requested_by is an actor string, execution actor is logged to activity)
```

## 6. Retention and deletion policy

Implemented in `conversation_service.retention_policy()` and
`purge_expired_history(conversation_days, activity_days, now)`:

* Default conversation retention: `AISettings.ai_conversation_retention_days` (**90 days**).
* Default audit/activity retention: `AISettings.ai_audit_retention_days` (**365 days**).
* Purgeable tables: `ai_messages`, `ai_conversations`, `ai_voice_history`, `ai_activity_logs`.
* **Preserved audit tables (never auto-purged):** `ai_approvals`,
  `ai_tool_executions`, `ai_execution_audit`.
* Purge logs an audit event `RETENTION_PURGE` in `ai_activity_logs`.
* API keys/tokens are never written to `ai_assistant.db`; they live in
  `DATA_DIR/ai_secrets.json` or environment variables only.
* The GUI exposes **Purge expired history** in AI Settings with an explicit
  confirmation dialog.
