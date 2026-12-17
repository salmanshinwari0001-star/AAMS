# ADEEB MANAGEMENT SYSTEM (AMS)

Offline-first Windows student, course, fee and finance management application.
Target runtime: **Python 3.10.9** (Windows 10/11), SQLite, SQLAlchemy 2.x, PySide6, Pydantic 2.x, Pillow.

The detailed operator guide («راهنمای سیستم») lives in [`README.py`](README.py) and is kept up to date with the application.

## Quick start (Windows)

```bat
python -m venv .venv
.venv\Scripts\activate
python requirements.py
python main.py
```

## Quick start (Linux/macOS development or CI)

```bash
python3 -m venv .venv
.venv/bin/python requirements.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```

On Windows the database defaults to `%LOCALAPPDATA%\AdeebManagementSystem\ams.db`; elsewhere it
defaults to `data/ams.db` in the project. Set `AMS_DATA_DIR` to choose another local folder.
Never commit live student or payment records — `data/`, `.venv/`, build outputs and caches are ignored.

## Languages and themes

- The main window toolbar has a **Language** button that cycles the whole interface between
  **English → پښتو (Pashto) → دري (Dari)** and applies right-to-left layout for Pashto and Dari.
  Every open window is retranslated immediately; the choice is saved in `app_settings` and restored on
  the next start.
- The **Theme** button switches between **Light (سپین)** and **Dark (توره)** stylesheets for all
  windows, saved the same way.

## Monthly financial closing and audit

The application enforces monthly close control at both the service and SQLite trigger layers:

- **Close a month** (`Monthly closing → Close month`): only a period under review can be closed, and the
  administrator's username and password authorize it. A hashed, immutable snapshot (`financial_close_snapshots`,
  generation 1) is stored alongside the legacy `financial_closes` row.
- **Closed months are locked**: payments, allocations, charges, adjustments, refunds, expenses, other income,
  salaries and cash movements dated inside a closed period are rejected by service checks and database triggers.
- **Correct without editing history**: use **Post correction** to record an `ADJUSTMENT` or full `REVERSAL`
  in a later open period. Each entry records the approving person, reason, posting date, target record and
  the administrator who posted it.
- **Reopen an authorized month**: only an administrator who re-authenticates with username, password and a
  documented reason can reopen a closed month. The reopen is recorded in immutable append-only
  `financial_period_reopens` history (generation, administrator, UTC time, reason). Re-closing creates
  generation 2, 3, … snapshots without altering earlier snapshots.
- **Audit trail**: every close, reopen attempt, correction and failed authorization is written to
  `student_audit_logs` with the user name, UTC timestamp and details; the audit table and snapshots are
  protected by append-only/immutability triggers.

## Teacher management

Teacher management is available from the main window toolbar:

- **Teachers** — register and edit teachers (`TCH-NNNN` codes), search, activate/deactivate.
- **Teacher profile** — profile details, effective-dated commission rates, qualifications,
  documents (stored under `teachers/documents`), attendance, leaves, course assignments and
  salary history in one window.
- **Teacher assignments** — assign one or more teachers to an Offering with optional per-offering
  commission overrides, change overrides, end assignments. The active commission total for an
  offering may never exceed 100%; the application rejects, never silently redistributes.
- **Teacher attendance** — one attendance record per teacher and date plus leave requests
  (request → approve/reject, or cancel while pending). Approved leave marks uncovered days as
  approved leave; attendance never changes commission automatically.
- **Teacher salary** — calculate monthly commission from *received* fees only (non-void payment
  allocations, net of paid refunds), review traceable commission lines, then
  approve → pay (partially or fully) from a cash/bank account → reverse payments, and post
  bonus/deduction/correction adjustments. Lifecycle: `DRAFT → APPROVED → PARTIALLY_PAID → PAID`
  or `VOID` with a documented reason; closed financial periods keep blocking salary changes and
  approved figures are protected by service checks and SQLite triggers.
- **Teacher reports** — twelve reports with CSV, PDF and print output.

## Student attendance and financial transactions

- **Student attendance** (`Student attendance` toolbar button): three-tab desktop window for daily
  roll call (atomic bulk save, "Mark all present", pre-filled from existing records), filtered
  attendance records (add, edit, delete with audit trail), and per-student/enrollment summaries
  with attendance rate `(Present + Late) / Total × 100%` and formula-safe UTF-8-SIG CSV export.
  Program and offering filters, date validation, and enrollment start/end bounds are enforced in
  `app/student_attendance_service.py`.
- **Financial transactions** (`Financial transactions` toolbar button, also reachable via
  `Center Financial Overview → Manage transactions…`): six-tab desktop window covering:
  1. **Expenses** — create (`DRAFT` or `APPROVED`), approve, pay (multiple partial payments from the
     same account are supported via versioned cash-movement legs), void unpaid expenses in open
     periods, manage expense categories, and export CSV.
  2. **Other income** — record with optional description, void in open periods (reverses linked
     cash movement), and export CSV.
  3. **Accounts & transfers** — create/edit accounts, activate/deactivate, live AFN balances, and
     atomic transfers between accounts (opening type/balance/date lock after any closed period).
  4. **Cash movements** — filtered ledger with total in, total out, net, and CSV export.
  5. **Fee reconciliation** — list confirmed unlinked fee receipts and link them to cash/bank accounts.
  6. **Refunds** — list, request, reject, or approve & pay refunds against refundable allocations.

## Adeeb AI Assistant (native PySide6 + smolagents)

Launch via the **AI Assistant** toolbar button in the main window. Everything runs inside the
native Python/PySide6 desktop application — no browser UI, JavaScript, Node.js, or web dashboard.

- **AI engine (`app/ai/agent_factory.py`, `app/ai/assistant.py`)**: integrates Hugging Face
  `smolagents` (`ToolCallingAgent`, installed via `python requirements.py --ai`). Supports local
  **Ollama** (loopback only), HTTPS **OpenAI-compatible** remote endpoints, and **Hugging Face**
  inference models, with graceful fallback when offline or unconfigured.
- **Controlled tools (`app/ai/ai_tools.py`, `app/ai/tool_registry.py`)**: 28 narrowly scoped
  tools reusing existing AAMS services (19 read-only enabled by default; 9 `write`/`admin_write`
  proposals that ALWAYS queue human approval previews). Zero raw SQL, shell, Python `eval`/`exec`,
  or unrestricted filesystem tools. Exams and Certificates accurately report planned status until
  implemented in a future schema version.
- **Defense-in-depth security (`app/ai/ai_security.py`, `app/ai/approval_service.py`)**:
  untrusted-data fencing (`<untrusted_data>`), tag-breakout neutralization, prompt-injection and
  forbidden-operation guards, SSRF checks for web fetches, secret redaction, safe HTML/Markdown
  rendering, and deterministic administrator authentication via `authenticate_administrator`.
- **Voice Assistant (`app/ai/voice_input.py`, `app/ai/voice_output.py`, `app/ui/ai/voice_widget.py`)**:
  reuses `app/voice_service.py` and Pydantic schemas. Supports microphone capture, audio import,
  local Faster-Whisper STT (no automatic model downloads), optional `pyttsx3`/Windows SAPI TTS,
  voice history, duplicate detection, missing-field highlighting, and mandatory human confirmation.
- **Online search (`app/ai/web_search_service.py`)**: stdlib-based DuckDuckGo / custom JSON
  search and safe webpage retrieval with attribution links and SSRF protection.
- **Database Manager & Safe Start Fresh (`app/ai/database_manager.py`, `app/ui/ai/database_manager_widget.py`)**:
  privacy-safe table count/integrity/schema/media/backup inventory (no student or financial rows).
  Safe Start Fresh creates and verifies a backup, preserves photos/audio and the old database,
  initializes a fresh DB with existing migrations/triggers/guards, copies required system lookup
  rows (`app_settings`, `administrator_accounts`, `program_categories`, `shifts`,
  `expense_categories`, `attendance_policies`), and switches `active_database.json` only after
  separate administrator authentication and exact typed confirmation (`START FRESH`).
- **Local storage (outside Git, unencrypted JSON)**: non-secret AI settings live in
  `DATA_DIR/ai_config.json`; optional provider API keys live in `DATA_DIR/ai_secrets.json`
  (`0600` permissions on POSIX) with environment variables taking precedence (`AMS_AI_API_KEY`,
  `OPENAI_API_KEY`, `HF_TOKEN`). Conversations, approvals, voice logs, and activity live in a
  dedicated `DATA_DIR/ai_assistant.db`. Core AAMS schema is **v11**.

## Security, backup & recovery (Phase 1, schema v11)

- **Single local administrator login**: `main.py` requires `LoginDialog` before opening `MainWindow` (first-time setup creates the account, minimum 8 characters). Passwords use PBKDF2-HMAC-SHA256 (`200,000` iterations), 5-attempt/15-minute lockout, in-memory sessions with configurable idle timeout, manual lock/sign out, and password change.
- **Service-layer authorization**: `*_authorized` functions always verify an active session or valid credentials; `set_session_enforcement(True)` (enabled in the desktop app) also guards legacy sensitive service calls (refund approval, salary approval, adjustments, monthly closing/reopening, expenses, corrections, student deactivation, backup/restore, security settings).
- **Structured append-only audit log** (`student_audit_logs`, schema v11): viewable & filterable via **Audit log** with secret redaction and formula-safe CSV export. Protected by SQLite `BEFORE UPDATE` / `BEFORE DELETE` immutability triggers.
- **Complete backup & staged restore** (**Backup / restore**): snapshots SQLite via `Connection.backup()` plus `photos/`, `audio/`, `teachers/documents/`, and non-secret metadata (`ai_config.json`, `ai_assistant.db`), excluding `ai_secrets.json`. Includes `manifest.json` v1 with SHA-256 hashes, zip-bomb/symlink/path-traversal checks, `backup_history` tracking, staged restore with recovery journal, automatic DB+media rollback on failure, and startup crash recovery.
- Local databases and backups are intentionally **unencrypted** (no hardcoded keys). See [`docs/SECURITY.md`](docs/SECURITY.md), [`docs/BACKUP_RECOVERY.md`](docs/BACKUP_RECOVERY.md), and [`docs/SECURITY_AUDIT_PHASE1.md`](docs/SECURITY_AUDIT_PHASE1.md) for encryption evaluation, key-storage risks, and Windows NTFS/BitLocker guidance.

## Tests and verification

```bash
python requirements.py --ai --voice --test
.venv/bin/python -m pytest -q            # 147 tests: services, DB invariants, backup, i18n/theme, AI/security, GUI (offscreen)
.venv/bin/ruff check app tests          # lint
python -m compileall app main.py        # byte-compile check
```

Tests cover students, guardians, programs/courses/offerings, fees, finance, backup/restore, database
constraints, monthly closing control, corrections/reversals, authorized reopen, the three-language catalog
(Pashto/Dari/English), light/dark themes and the desktop windows.
See `WINDOWS_TESTING_CHECKLIST.md` for the manual Windows 10 GUI/database/EXE acceptance checklist.

## Windows EXE build (must run on Windows)

```bat
python requirements.py --build
python windows_smoke_test.py
python build_windows.py
```

The onedir executable is produced at `dist\AMS\AMS.exe` with Qt DLLs and plugins bundled, and runs on a
Windows machine without Python installed. Build and smoke-test on a real Windows 10/11 machine before
release; a Linux environment cannot certify a Windows binary.
