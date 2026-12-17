# AAMS Security Guide (Phase 1)

## Authentication & Single-Administrator Model

- AAMS uses a **single local administrator account** stored in `administrator_accounts` (`admin_id = 1`).
- Passwords are hashed using **PBKDF2-HMAC-SHA256** with **200,000 iterations** and a random 16-byte salt per password (`pbkdf2_sha256$<iterations>$<salt>$<digest>`). Plaintext passwords are never stored, logged, or returned.
- **Brute-force protection**: 5 consecutive failed logins lock authentication for 15 minutes and emit `AUTH_LOGIN_LOCKED` / `DENIED` audit events.
- **Startup gate**: `app/ui/main_window.py:run()` calls `administrator_service.set_session_enforcement(True)` and requires `LoginDialog` before `MainWindow` is created or shown. First-time setup forces creating an administrator account (minimum 8 characters); cancelling exits without opening the application.
- **Session lifecycle**:
  - Sessions are held **in memory only** (`AdministratorSession` with UTC login time, sliding `last_activity_at`, configurable `session_timeout_minutes` default `30`, and session `correlation_id`).
  - A 15-second idle timer in `MainWindow` detects timeout and disables/locks the window behind `LoginDialog`.
  - Users can manually lock or sign out from **Lock / sign out** or **Security settings**.
  - Changing the password requires the current password, updates `password_changed_at`, re-hashes with a fresh salt, and records an audit event without any password text.

## Service-Layer Authorization

UI checks alone are never trusted:

- Strict `*_authorized` entrypoints (`approve_refund_authorized`, `approve_salary_authorized`, `create_backup_authorized`, `restore_backup_authorized`, `update_security_settings`) **always** call `require_authenticated_session()`, requiring either an active unexpired session or valid explicit credentials, and logging `DENIED` audit records on failure.
- When `set_session_enforcement(True)` (enabled by default in the desktop app or via `AMS_REQUIRE_AUTH=1`), legacy service calls (`approve_refund`, `close_financial_period`, `approve_expense`, `approve_salary`, `decide_salary_adjustment`, `deactivate_student`, `post_financial_correction`) also verify the active administrator session.

## Structured Append-Only Audit Log

All audit records persist in `student_audit_logs` (extended in schema **v11** while keeping full compatibility with legacy rows):

- Structured fields: `administrator_id` (FK to `administrator_accounts` with `ON DELETE RESTRICT`), `action_type`, `entity_type`, `entity_id`, `description`, `reason`, `result` (`SUCCESS` / `FAILURE` / `DENIED`), `source_module`, `correlation_id`, `actor`, `action_date` (UTC ISO-8601).
- **Immutability**: SQLite triggers `trg_audit_log_no_update` and `trg_audit_log_no_delete` enforce append-only history at the database engine layer.
- **Secret redaction**: `audit_service.sanitize_log_text()` strips tokens, API keys, and passwords before saving or exporting logs.
- **Safe CSV export**: `audit_service.export_audit_csv()` prefixes formula-leading cells (`=`, `+`, `-`, `@`, tab, CR) with `'` to prevent spreadsheet formula injection.

## Database & File Protection

- Every SQLite connection runs `PRAGMA foreign_keys = ON` and `PRAGMA busy_timeout = 30000`.
- Financial history, close snapshots, payroll lines, salary payments, commission rates, and audit logs are protected by SQLite triggers against silent overwrites or deletion.
- Student deactivation uses soft-delete (`status = 'Inactive'`), preserving history.
- On startup, `initialize_database()` applies best-effort owner-only permissions (`chmod 0700`/`0600` on POSIX, `icacls` current-user-only grant with inheritance disabled on Windows) to `DATA_DIR` and `DB_PATH`.

## Local Encryption Evaluation (Not Enabled by Design)

Per user requirement, **database and backup encryption are NOT enabled in Phase 1** and no hardcoded encryption keys exist anywhere in the repository.

If encryption-at-rest is evaluated in a future phase, the design must address:

1. **Key storage**: never store keys in source code, `app_settings`, or the database itself. On Windows, protect a randomly generated data key with **Windows DPAPI** (`CryptProtectData`) tied to the local Windows user/machine, or derive a backup key solely from a user-supplied passphrase (Argon2id / scrypt).
2. **Recovery risk**: losing a DPAPI profile (OS reinstall) or forgetting a backup passphrase renders backups permanently unrecoverable. Organizations must maintain offline printed/escrowed recovery keys.
3. **Migration complexity**: converting an existing plain SQLite file to SQLCipher requires adding a native Windows dependency, rebuilding PyInstaller bundles, migrating `sqlite3.connect` / SQLAlchemy dialects, and keeping a verified unencrypted fallback rollback during transition.
4. **Current recommended controls on Windows 10/11**:
   - Store `%LOCALAPPDATA%\AdeebManagementSystem` under a dedicated standard Windows user account with NTFS inheritance restricted (applied best-effort by AAMS).
   - Enable **Windows BitLocker** (or device encryption) on the OS drive and external backup drives.
   - Store backup ZIP files outside the live `DATA_DIR` (e.g., encrypted USB or restricted organizational share).
