"""\
ADEEB MANAGEMENT SYSTEM (AMS)
============================

Offline-first Windows student and fee management application. Target: Python
3.11.9 (64-bit). Core storage is SQLite; ORM is SQLAlchemy 2.1; GUI is PySide6 6.12.
Dependencies are pinned to exact versions in requirements*.txt and locked with
sha256 hashes in requirements/*.lock.

INSTALL AND RUN
---------------
    py -3.11 -m venv .venv
    .venv\\Scripts\\activate
    python -m pip install --require-hashes -r requirements\\runtime.lock
    python main.py

On Windows the database defaults to `%LOCALAPPDATA%\\AdeebManagementSystem\\ams.db`,
so the app does not need write access to Program Files. On other platforms it
uses the project `data` folder by default. Set `AMS_DATA_DIR` to choose another
local folder. Photos are stored under `photos/students`. Keep the database and files
in the same backup/restore set. Never commit live student or payment records.

STUDENT MANAGEMENT AVAILABLE
----------------------------
* Student add, edit, search, soft-deactivate; generated ADE-YYYY-NNNN codes.
* Optional text/date/gender/photo values are opt-in via checkboxes; checked but
  empty values stop saving, and unchecked optional values are not submitted.
* Student table shows a thumbnail avatar or a generated placeholder icon.
* Pydantic validation, audit log, photo choose/preview/local processing.
* Guardian records and student/guardian links, one primary guardian per student.
* Programs/plans and student enrollments with date/status validation.
* Local data backup/restore helper includes the SQLite DB, photos and audio.

FEE MANAGEMENT AVAILABLE
------------------------
* Academic years, fee plans and monthly/one-time fee components.
* Student fee-plan assignment, idempotent monthly charge generation, optional
  single-monthly-component override, payment allocation, receipt number, partial
  payments, approved charge-specific discount/waiver/correction, voided payment,
  calculated fee status and monthly ledger summaries.
* Fee window and Monthly closing window are opened from the Student register. Status is calculated from
  charges, discounts and non-void allocations rather than stored as mutable data.
* Fees use Decimal/Numeric storage. An unallocated part of a received payment is
  retained as a payment record but a credit/refund policy is not yet implemented.

TEACHER MANAGEMENT AVAILABLE
----------------------------
* Teacher registration with generated TCH-NNNN codes, full profile (contacts,
  emergency contact, education, employment type, notes), search and soft
  activate/deactivate. Every change is audited.
* Effective-dated commission rates per teacher (default rate history) and an
  optional per-offering override. Multiple teachers may work on one offering;
  the active commission total for an offering must stay within 100%.
* Qualifications (title, institution, field, level, years, grade, certificate
  number) and document uploads stored under `teachers/documents`, with size/type
  limits, hashes and removal.
* Teacher attendance (one record per teacher and date) and leave requests
  (request -> approve/reject or cancel while pending). Approved leave marks
  uncovered days as APPROVED_LEAVE; attendance never changes commission
  automatically.
* Monthly commission salary from actually received fees (non-void payment
  allocations, net of paid refunds) with traceable commission lines, refund
  adjustment lines, a DRAFT -> APPROVED -> PARTIALLY_PAID -> PAID (or VOID)
  lifecycle, bonuses/deductions/corrections/reversals, partial salary payments
  from a cash/bank account, payment reversal and immutable database guards.
* Twelve live reports (directory, profile, assignments, rates, attendance,
  leaves, monthly commission, salary register, payments, outstanding salaries,
  qualifications/documents, payroll summary) with CSV, PDF and print output.

WINDOWS BUILD AND SMOKE TEST
----------------------------
On Windows 10/11, in the activated Python 3.11.9 venv:
    python -m pip install --require-hashes -r requirements\\build.lock
    python windows_smoke_test.py
    python build_windows.py
The executable is written to `dist\\AMS\\AMS.exe`. The build must run on
Windows to collect matching Qt DLLs/plugins; this repository cannot certify a
Windows binary until that native smoke test is completed.

SCHEMA AND SECURITY CHECKS
--------------------------
Student names, guardians, programs, fee plans, charges, receipts, allocations and
adjustments are separate entities; the Student↔Guardian and Payment↔Charge
many-to-many links use junction/bridge tables. A small, deliberate query-oriented
denormalization keeps academic_year_id on assignments/charges as requested; DB
triggers ensure it matches the referenced plan/assignment, so it cannot silently
drift. SQLite foreign keys, one-primary-guardian/current-photo indexes, charge
uniqueness and financial immutability/balance triggers are enabled at startup.
Input lengths/email/dates/money and photo pixel/file limits are validated.
There is no authentication/role layer, encrypted database, or encrypted backup.
Use only trusted Windows accounts, device encryption and access-controlled backup
locations; this code is not a substitute for a security review before production.

TEST
----
    python -m pip install pytest
    python -m pytest -q

MONTHLY FINANCIAL CLOSING AND AUDIT
------------------------------------
* Create a monthly Financial Period, submit it for review, then close it.
  Closing requires the single administrator's username/password and stores an
  immutable, hashed snapshot (generation 1) plus the legacy financial_closes row.
* Closed months cannot receive direct changes: payments, allocations, charges,
  adjustments, refunds, expenses, other income, salaries and cash movements with
  dates inside a closed period are rejected by service checks and SQLite triggers.
* Corrections are posted in a later OPEN period as ADJUSTMENT (signed amount) or
  REVERSAL (exact cancellation of one closed-period record). Each correction
  records the approving person, reason, posting date and the administrator who
  posted it, and is immutable/append-only.
* An authorized administrator can reopen a closed month from the Monthly closing
  window by re-entering username/password and a documented reason. The reopen is
  stored in append-only financial_period_reopens history (generation, admin, UTC
  time, reason); re-closing creates generation 2, 3, ... snapshots without
  altering earlier snapshots.
* Every close, reopen attempt, correction and failed authorization is written to
  student_audit_logs with actor and UTC timestamp; the audit table is append-only
  and protected by triggers. Password hashes use PBKDF2-HMAC-SHA256 (never plaintext).
* The first run has no administrator account: create one from
  Monthly closing -> "Set up administrator" with a password of 8+ characters.

LIMITATIONS / NOT YET COMPLETE
------------------------------
The service and desktop coverage is still a first usable release, not a
production or institution-approved final system. Fee month names and the
calendar mapping are currently Gregorian month numbers (1–12); the institution
must configure/approve its ten-month calendar. The year is intentionally
stored on assignments/charges for the requested query path and database triggers
reject a year that does not match its plan/assignment. Multi-component monthly
overrides are rejected to avoid applying one override to every component.
Adjustments require a charge and approver name, but there is no account/role
system to authenticate that approver. Student/payment data and ZIP backups are
not encrypted; protect the Windows account/device with strong access controls
and BitLocker, and store backups only in approved secure locations. Unallocated
payment credits/refunds, fee
reports/export, receipt printing, schema migrations for existing databases,
full backup rollback hardening, voice recognition, local AI model integration,
AI human-review workflow, and an actual Windows EXE build/test remain future work (the build script is provided).
Pashto speech accuracy requires offline model selection and real-user tests.
Validate backups on a separate copy before relying on them for production data.


LANGUAGES AND THEMES
--------------------
* The main window toolbar shows a language button (cycle English -> Pashto
  (پښتو) -> Dari (دري)).  The whole interface, including open child windows,
  is retranslated immediately and Pashto/Dari switch to right-to-left layout.
* The theme button switches between the light (سپین) and dark (توره) themes.
* Both choices are stored in the `app_settings` table (keys `ui.language` and
  `ui.theme`) and restored at the next start.
"""
