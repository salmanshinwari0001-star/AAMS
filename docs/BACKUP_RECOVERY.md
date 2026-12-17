# AAMS Backup, Restore & Disaster Recovery Guide (Phase 1)

## What Is Backed Up

Each ZIP backup archive created by `app/backup_service.py` contains:

| Archive path | Source | Notes |
|---|---|---|
| `data/ams.db` | SQLite snapshot via `sqlite3.Connection.backup()` | Consistent online snapshot; never copies a live `.db` file directly |
| `photos/...` | `DATA_DIR/photos/` | Student photos and avatars |
| `audio/...` | `DATA_DIR/audio/` | Voice assistant audio recordings |
| `teachers/documents/...` | `DATA_DIR/teachers/documents/` | Teacher certificates and uploaded documents |
| `metadata/ai_config.json` | `DATA_DIR/ai_config.json` (if present) | Non-secret AI settings only |
| `metadata/ai_assistant.db` | `DATA_DIR/ai_assistant.db` (if present) | Consistent snapshot of AI chat/approval history |
| `metadata/active_database.json` | `DATA_DIR/active_database.json` (if present) | Stored for reference; not blindly overwritten on restore |
| `manifest.json` | Generated | `manifest_version`, `app_version`, `schema_version`, UTC `created_at`, `db_sha256`, per-file size & SHA-256 checksums |

**Explicitly excluded**: `ai_secrets.json` (provider API keys / tokens). Keep API keys configured via Windows environment variables or re-enter them on a new machine.

## Archive Validation Protections

Before extraction or restore begins, `inspect_backup()` and staged extraction enforce:

- **Path traversal rejection**: blocks `..`, backslashes, drive prefixes, and absolute paths.
- **Symlink rejection**: inspects POSIX mode bits in `ZipInfo.external_attr` and rejects symlinks.
- **Zip-bomb limits**: enforces member count cap (`100,000`), total unpacked size cap (`10 GiB`), and max compression ratio (`200:1`).
- **Manifest & checksum verification**: validates `manifest_version`, required entries, exact byte size, and SHA-256 checksum for every archived file.
- **Schema compatibility**: refuses backups whose `schema_version` is newer than the installed application (`CURRENT_SCHEMA_VERSION = 11`).
- **SQLite integrity check**: runs `PRAGMA integrity_check` on the staged database copy before touching live data.

## Staged Restore with Recovery Journal & Rollback

`restore_backup()` / `restore_backup_authorized()` execute safely in stages:

1. Verify archive integrity, manifest, checksums, and schema compatibility in an isolated staging folder (`.restore-staging-*`).
2. Snapshot the current live `ams.db` (via SQLite backup API) and all media folders (`photos/`, `audio/`, `teachers/documents/`) into `.restore-rollback-*`.
3. Write `.restore-recovery-journal.json` with `status = "IN_PROGRESS"`.
4. Dispose active SQLAlchemy connections, clear stale `-wal`/`-shm` sidecars, and atomically swap `ams.db` plus media directories.
5. Restore non-secret `ai_config.json` / `ai_assistant.db` when present (existing `ai_secrets.json` is never overwritten).
6. Run post-restore `PRAGMA integrity_check` on the live database and re-verify SHA-256 hashes of every restored media file against `manifest.json`.
7. Remove the recovery journal and rollback snapshot only after post-restore verification succeeds; record `SUCCESS` in `backup_history` and `student_audit_logs`.
8. **Automatic rollback on error**: if any step fails after swap begins, the rollback snapshot restores **both** the previous database and all previous media directories, marks `backup_history` as `ROLLED_BACK`, and records a `FAILURE` audit entry.
9. **Crash recovery on next startup**: `app/ui/main_window.py:run()` invokes `recover_incomplete_restore()`. If `.restore-recovery-journal.json` indicates an interrupted restore, AAMS automatically rolls back from `.restore-rollback-*` and alerts the administrator before opening the application.

## GUI Usage

Open **Backup / restore** from the main window toolbar (or **Security settings → Backup manager**):

- **Create backup**: saves a verified ZIP archive (default folder `DATA_DIR/backups/`).
- **Verify backup**: inspects any archive's manifest, schema version, file count, and checksums without modifying live data.
- **Restore backup**: displays archive metadata, requires typing `RESTORE`, and re-authenticates administrator credentials before running the staged restore. Restart AMS after completion.
- **History table**: displays `Time`, `Action`, `Status` (`SUCCESS` / `FAILED` / `ROLLED_BACK`), `Schema version`, `File count`, `Size`, and archive path from `backup_history`.

## Migration Notes (v10 → v11)

`app/migration_service.py` upgrades older databases automatically and idempotently during `initialize_database()`:

- Adds `is_active`, `last_login_at`, and `session_timeout_minutes` to `administrator_accounts`.
- Adds structured audit columns (`administrator_id`, `action_type`, `entity_type`, `entity_id`, `description`, `reason`, `result`, `source_module`, `correlation_id`) and indexes to `student_audit_logs`.
- Creates `backup_history` with action/status/size/file-count CHECK constraints.
- Preserves all existing students, financial records, administrator accounts, and audit log history without alteration.
