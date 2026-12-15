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

## Tests and verification

```bash
.venv/bin/python -m pytest -q            # 106 tests: services, DB invariants, backup, i18n/theme, GUI (offscreen)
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
