# Phase 1 Repository Security Audit — AAMS

Audit completed against the live repository prior to modifying any existing files.

## 1. Existing Security Features
- Single-administrator table `administrator_accounts` (`app/academic_models.py`) enforced with `CHECK (admin_id = 1)`, minimum hash length, unique username, and failed-attempt counters.
- Salted `PBKDF2-HMAC-SHA256` (`200,000` iterations) password hashing with constant-time `hmac.compare_digest` verification and 5-attempt / 15-minute lockout (`app/administrator_service.py`).
- Separate-transaction audit trail on failed administrator authentication attempts so rolled-back financial transactions cannot hide brute-force attempts.
- SQLite `PRAGMA foreign_keys=ON` and `PRAGMA busy_timeout=30000` enabled on every SQLAlchemy connection (`app/database.py`).
- Extensive SQLite immutability and balance triggers preventing deletion/mutation of `payments`, `payment_allocations`, `fee_adjustments`, `teacher_salaries`, `teacher_salary_lines`, `salary_payments`, `teacher_commission_rates`, and closed-period financial tables (`app/database.py`).
- Credential verification wired for `close_financial_period_authorized`, `reopen_financial_period`, `post_financial_correction`, AI `admin_write` tool approvals, and UI refund/salary confirmation prompts.
- Consistent SQLite online snapshot via `sqlite3.Connection.backup()` with path-traversal rejection and member/size limits in `app/backup_service.py`.
- `student_audit_logs` table recording student, attendance, teacher, finance, and payroll events.
- Defense-in-depth AI prompt-injection security layer (`app/ai/ai_security.py`) with secret redaction and untrusted content fencing.

## 2. Missing Security Features
- **No startup authentication gate**: `app/ui/main_window.py:run()` launches `MainWindow` directly without requiring Administrator login or first-time setup.
- **No authenticated server-side session**: No login/logout lifecycle, inactivity lock timeout, or `require_authorized_admin()` session check in `app/administrator_service.py`.
- **Service-layer authorization gaps**: `finance_service.approve_refund()`, `finance_service.approve_expense()`, `finance_service.close_financial_period()`, `payroll_service.approve_salary()`, and `payroll_service.decide_salary_adjustment()` accept a raw `admin_id: int` without verifying credentials or an active authenticated session. `backup_service.create_backup()`, `backup_service.restore_backup()`, and `student_service.deactivate_student()` have no administrator authorization check.
- `student_audit_logs` already has `BEFORE UPDATE` and `BEFORE DELETE` immutability triggers (`app/database.py:263-266`), **but** lacks `administrator_id` FK, `action_type`, `entity_type`, `entity_id`, `description`, `reason`, `result`, `source_module`, and `correlation_id`.
- **Missing backup manifest, hashes, teacher documents, metadata, and history**: `app/backup_service.py` omits `teachers/documents/`, has no `manifest.json`, no SHA-256 checksums, no schema/app version validation, no compression-ratio zip-bomb check, no `backup_history` table, and does not record backup/restore in the audit log.
- **Incomplete restore rollback**: `app/backup_service.py:restore_backup()` replaces `DB_PATH` before replacing `photos/` and `audio/`, immediately deletes `.{subdir}-pre-restore`, and has no recovery journal or rollback if any media move or post-restore check fails.
- **No OS file permission hardening** on the SQLite database file or backup archives.
- **Missing dedicated GUI windows**: No Administrator Login Window, Password Change Window, Backup Management Window, Restore Confirmation Window, Backup History viewer, Audit Log Viewer, or Security Settings window.

## 3. Existing Vulnerabilities & Weaknesses
1. **Unauthenticated startup**: Anyone with desktop access can open `MainWindow`, view/edit student records, record attendance/payments, and trigger backup/restore without signing in.
2. **Trusting caller-supplied `admin_id`**: Financial approval functions (`approve_refund`, `approve_expense`, `close_financial_period`, `approve_salary`, `decide_salary_adjustment`) rely on UI dialogs calling `authenticate_administrator()` instead of enforcing authorization inside the service layer.
3. **Partial backup scope**: `TEACHER_DOC_ROOT = DATA_DIR / "teachers" / "documents"` (`app/teacher_service.py:47`) is not included in `app/backup_service.py`, risking permanent loss of teacher documents on restore.
4. **Non-atomic DB/media restore**: Failure while swapping `photos` or `audio` leaves the newly restored database out of sync with media directories with no rollback.
5. **Silent audit gaps**: Logouts, backup creation/restore, and security setting changes are not recorded in a tamper-resistant structured audit log.
6. **Mutable audit table**: `student_audit_logs` has no `BEFORE UPDATE` / `BEFORE DELETE` SQLite trigger.

## 4. Files Requiring Changes
- New: `app/app_info.py`, `app/security_utils.py`, `app/audit_service.py`, `app/ui/security_dialogs.py`, `tests/test_security_phase1.py`, `docs/SECURITY_AUDIT_PHASE1.md`, `docs/SECURITY.md`, `docs/BACKUP_RECOVERY.md`.
- Modified: `app/models.py`, `app/academic_models.py`, `app/database.py`, `app/migration_service.py`, `app/administrator_service.py`, `app/backup_service.py`, `app/finance_service.py`, `app/payroll_service.py`, `app/student_service.py`, `app/ui/main_window.py`, `app/i18n.py`, `windows_smoke_test.py`, `tests/conftest.py`, `tests/test_financial_schema.py`, `tests/test_i18n_theme.py`, `tests/test_teacher_migration.py`, `tests/test_gui.py`, `README.md`, `WINDOWS_TESTING_CHECKLIST.md`.

## 5. Database Tables & Relationships Requiring Changes (Migration 11)
- `administrator_accounts`: add `is_active` (`INTEGER NOT NULL DEFAULT 1`), `last_login_at` (`TEXT`), `session_timeout_minutes` (`INTEGER NOT NULL DEFAULT 15`).
- `student_audit_logs`: add `administrator_id` (nullable FK -> `administrator_accounts.admin_id`), `action_type`, `entity_type`, `entity_id`, `description`, `reason`, `result`, `source_module`, `correlation_id`; add `BEFORE UPDATE` and `BEFORE DELETE` immutability triggers.
- New table `backup_history`: tracks `backup_id`, `action`, `archive_path`, `archive_sha256`, `schema_version`, `app_version`, `file_count`, `size_bytes`, `status`, `notes`, `administrator_id` (nullable FK -> `administrator_accounts.admin_id`), `created_at`.
- Relationship: `Administrator` 1-to-many `AuditLog` (`administrator_id`) and 1-to-many `BackupRecord` (`administrator_id`), preserving historical rows (`ON DELETE RESTRICT`).

## 6. Encryption Evaluation Decision
Per explicit project direction (**no encryption** for local storage/backups), SQLite database and ZIP backup encryption are **not** enabled in this phase. Rationale, key-storage/recovery/migration risks, and Windows BitLocker/EFS/NTFS ACL recommendations are documented in `docs/SECURITY.md`.
