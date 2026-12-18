# Phase 5 — AI Architecture and Tool Catalog

Adeeb Management System (AAMS) · Phase 5: Controlled AI Agent, Voice, WhatsApp & Automation

This document describes the controlled AI subsystem **as implemented** in the repository.

## 1. Layered architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│ PySide6 desktop UI (app/ui/ai/)                                      │
│  chat_widget · history_widget · voice_widget · database_manager_widget│
│  ai_settings_widget · whatsapp_widget · results_widget ·             │
│  report_export_widget · approval_dialog · ai_main_window             │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ (user text / button events)
┌───────────────────────────────▼──────────────────────────────────────┐
│ AIAssistantService (app/ai/assistant.py)                             │
│  send_message · execute_approved_action · provider_status ·          │
│  test_provider · purge_expired_history · retention_policy            │
└───────────────────────────────┬──────────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────────┐
│ ToolRegistry (app/ai/tool_registry.py)                               │
│  allowlist · Pydantic schema validation · deterministic               │
│  authorization · approval queueing · execution audit                 │
└──────┬───────────────────────┬──────────────────────┬────────────────┘
       │                       │                      │
┌──────▼───────┐   ┌───────────▼─────────┐   ┌────────▼───────────────┐
│ AIProvider   │   │ approval_service    │   │ Application services   │
│ abstraction  │   │ (human gateway)     │   │ student_service ·      │
│ (providers)  │   │                     │   │ finance_service ·      │
└──────────────┘   └─────────────────────┘   │ fee_service · payroll ·│
                                             │ whatsapp_service ·     │
                                             │ results_service ·      │
                                             │ report_export_service  │
                                             └────────────────────────┘
```

The language model **never** touches SQLAlchemy models or SQLite directly. Every
capability is exposed as an allowlisted `AIToolSpec` whose handler calls a
deterministic application service function.

## 2. Provider abstraction (`app/ai/providers.py`)

| Provider key | Class | Network | Notes |
|---|---|---|---|
| `none` | `DisabledProvider` | none | Offline-only; core AAMS keeps working. |
| `ollama` | `LocalAIProvider` | loopback only | `ollama_host` validator rejects non-loopback hosts. |
| `openai_compatible` | `RemoteOpenAICompatibleProvider` | external | Requires `AISettings.external_provider_approved=True`. |
| `huggingface` | `HuggingFaceProvider` | external | Requires `AISettings.external_provider_approved=True`. |

`get_provider(id)`, `build_model(settings)`, `provider_status(settings, test=False)`
and `test_provider_connection(settings)` are the public helpers.
`build_model` raises `AgentConfigError` for an unapproved external provider
before any HTTP call is made.

`check_model_availability` in `model_config.py` also refuses external providers
unless the operator explicitly enabled data sharing (privacy gate).

## 3. Deterministic authorization (`app/ai/authorization.py`)

`AIAuthorizationService` (singleton via `get_authorization_service()`):

* `check_read(module=..., sensitive=bool)` — sensitive read tools (fee, finance,
  payroll, WhatsApp/communication) require a configured Administrator account.
  A blocked read returns `AuthorizationDecision(allowed=False, reason=...)`; the
  registry raises `ToolRegistryError` and returns **no data**.
* `check_write(permission=...)` — `write`/`admin_write` tools are never run from
  model output; they are queued in `approval_service`.
* `authorize_approval(permission, decided_by, admin_username, admin_password, action)`
  → `(actor_name, admin_id)`; rejects any decider name in `AI_ACTOR_NAMES`
  (`ai_assistant`, `ai`, `assistant`, `model`, `agent`, `smolagents`), and
  re-verifies Administrator credentials for `admin_write` actions.
* `arguments_fingerprint(args)` — short stable hash for audit without storing
  raw personal data.

Every decision is recorded in `ai_tool_executions` / `ai_execution_audit`.

## 4. Tool catalog (42 tools: 27 read, 9 write, 6 admin_write)

### Read tools (run immediately; `sensitive=True` needs an Administrator)

| Tool | Module | Sensitive |
|---|---|---|
| `search_students` | Students | – |
| `get_student_summary` | Students | ✔ |
| `list_programs_and_offerings` | Programs | – |
| `list_teachers` | Teachers | – |
| `get_teacher_summary` | Teachers | – |
| `get_fee_ledger_summary` | Fees | ✔ |
| `get_student_fee_balance` | Fees | ✔ |
| `get_financial_summary` | Finance | ✔ |
| `list_financial_accounts` | Finance | ✔ |
| `list_expenses_summary` | Finance | ✔ |
| `list_other_income_summary` | Finance | ✔ |
| `list_financial_periods` | Finance | – |
| `list_teacher_salaries` | Payroll | ✔ |
| `get_student_attendance_summary` | Attendance | – |
| `get_teacher_attendance_summary` | Attendance | – |
| `get_student_low_attendance_alerts` | Attendance | – |
| `list_attendance_policies` | Attendance | – |
| `preview_attendance_fines` | Attendance | – |
| `list_student_leaves` | Attendance | – |
| `list_teacher_leaves` | Teachers | – |
| `get_exams_and_certificates_status` | Exams & Certificates | – |
| `get_published_results` | Exams & Certificates | – |
| `search_reports` | Reports | – |
| `get_guardian_message_history` | WhatsApp | ✔ |
| `get_database_inventory` | Database | – |
| `web_search` | Web | – |
| `fetch_webpage` | Web | – |

### Write tools (always queue human approval; never execute from the model)

| Tool | Permission | Action category |
|---|---|---|
| `propose_create_student` | write | PREPARE_DRAFT |
| `propose_deactivate_student` | admin_write | WRITE |
| `propose_create_guardian_link` | write | WRITE |
| `propose_record_student_attendance` | write | WRITE |
| `propose_record_teacher_attendance` | write | WRITE |
| `propose_request_student_leave` | write | WRITE |
| `propose_request_teacher_leave` | write | WRITE |
| `propose_create_expense` | admin_write | WRITE |
| `propose_record_other_income` | admin_write | WRITE |
| `propose_record_fee_payment` | admin_write | WRITE |
| `propose_result_entry` | admin_write | PREPARE_DRAFT |
| `propose_message_draft` | write | MESSAGE |
| `request_report_export` | write | EXPORT |
| `propose_create_backup` | write | WRITE |
| `propose_database_reset` | admin_write | WRITE (refused → Database Manager wizard) |

## 5. Registry contract (`ToolRegistry`)

```python
registry.invoke(
    name, raw_args, *,
    actor="ai_assistant",
    conversation_id=None,
    allow_write_proposals=True,
    approved_execution=False,
    approved_by=None,
) -> {"status": "ok" | "approval_required" | "blocked", ...}
```

* Unknown / disabled / forbidden tool → `ToolRegistryError` (and audited).
* Invalid Pydantic args → `ToolRegistryError`, audited as `INVALID_ARGUMENTS`.
* Sensitive read without Administrator → `ToolRegistryError`, no data returned.
* Write tool (not approved) → queues `approval_service.create_approval_request`,
  returns `approval_required` with a preview.
* Approved execution path requires `approved_by` (a human actor name), and the
  approved writing tool runs through `execute_approved(name, args, actor)`.
* Every invocation writes `ai_tool_executions` + `ai_execution_audit`.

## 6. Offline-first guarantee

If the AI provider is unavailable (or `provider=none`), `AIAssistantService.send_message`
returns an error status but raises no exception out of the UI; all core AAMS
services (students, fees, finance, payroll, attendance, reports) continue to
work without the AI subsystem.
