"""AAMS Examination/Results, Certificates, Backup, Settings & Audit design.

DESIGN ONLY — prepared from the supplied requirements and the current repository.
No schema or application modules for these features are implemented by this file.
Approval is required before implementation, as specified by the supplied prompt.
"""

AAMS_MODULE_DESIGN = r'''
# AAMS Phase 1–3: repository assessment, data model and safe migration proposal

## 1. Scope and evidence

The supplied master prompt requires examination/results, certificates, backup and
recovery, centralized system settings, and centralized audit. It explicitly says to
complete modeling first and wait for Administrator approval before implementation.
This document is that design proposal; it does not claim the requested modules are
implemented.

Repository facts inspected:
- Desktop application: Python, PySide6, SQLite, SQLAlchemy; database initialization
  enables SQLite `foreign_keys=ON` and uses additive, numbered migrations (current
  schema version 9).
- Existing records/models include `students`, `guardians`, `student_guardians`,
  `student_photos`, `programs`, `courses`, `course_levels`, `class_offerings`,
  `student_enrollments`, `teachers`, `offering_schedules`,
  `offering_teacher_assignments`, `student_attendance`, `academic_years`, fee/payment
  tables, finance tables, and `administrator_accounts`.
- `administrator_accounts` already represents one administrator: primary key is
  constrained to 1; username is unique; password hash and lockout counters exist.
  No additional administrator entity is proposed.
- Existing `student_audit_logs` is student-oriented (`student_id`, action,
  changed_fields, action_date, actor). It cannot reliably represent every module,
  typed entity IDs, old/new values, reason, source screen, or outcome. Preserve it;
  propose a new generic append-only audit table and a compatibility/transition plan.
- Existing `app/backup_service.py` archives the SQLite DB, `photos/` and `audio/`.
  It currently lacks backup metadata/checksum verification/backup history, does not
  cover future certificate and exam attachments or configuration, and restore does
  not yet implement a fully recoverable before-restore snapshot/atomic multi-file
  transaction. These are gaps, not assumed capabilities.
- `data/ams.db` exists in this checkout but is 0 bytes. It is not a usable copy of a
  production database. No production data was inspected or migrated. A verified
  backup and a real database copy are prerequisites to deployment migration.
- Existing attendance tables are present; no attendance threshold policy/service
  was identified that can establish certificate eligibility. No course completion
  state or result module exists yet. Eligibility policy therefore needs approval.

## 2. Proposed conceptual model and rules

Entities/responsibilities:
1. ExaminationType: configurable kind (monthly/final/etc.), not a hard-coded enum.
2. GradeScale and GradeBand: a named grading scheme and ordered percentage intervals.
   Keeping bands separate permits more than one scale and avoids repeating ranges.
3. Examination: one scheduled assessment for one offering. Its course/program are
   derivable through `class_offerings -> courses -> programs`; do not store duplicate
   course/program FKs. For a legacy enrollment with `class_id IS NULL`, do not infer
   an offering. Such an enrollment cannot join a new offering examination until an
   administrator explicitly resolves it.
4. ExaminationParticipant: explicit snapshot of which enrollment is expected to
   participate; unique per examination/enrollment. Enrollment is the source of the
   student identity. Store no separate student_id.
5. ExaminationResult: current calculated result for one participant. A unique
   participant FK prevents duplicates. Percent/grade/pass status are derived on save
   from obtained marks, examination marks configuration and the selected grade scale;
   they are retained as a historical calculation snapshot. Percentage is not input.
6. ResultRevision: immutable before/after snapshot with reason, actor and timestamp
   for every permitted post-entry correction. One row per change; no silent overwrite.
7. ExaminationWorkflowEvent: append-only state transition (submitted/reviewed/
   approved/published/archived, and rejection/return). Holds reason and actor. A
   separate event table is needed because repeated transitions and corrections have
   history; do not overload current status.
8. CertificateType: configurable issuance purpose and eligibility policy reference.
9. CertificateTemplate: managed relative file, language, page settings and active
   revision. Templates are not embedded in certificates.
10. Certificate: one issued credential linked to the existing enrollment and (where
    applicable) the approved final result. Student/program/course are derived through
    enrollment. Certificate number is globally unique and never reused, including
    revoked numbers. Revocation changes state and appends history; it never deletes.
11. CertificateEvent: append-only issuance/reprint/revocation/verification history.
12. SystemSetting: centralized key/value settings with typed validation and category.
    Use a constrained key registry in service code; do not let individual modules
    introduce duplicate settings tables. Values are configuration, not user secrets.
13. BackupRecord and RestoreEvent: metadata/history only; payloads are verified
    archive files. Restore records survive independently of the replaced database
    (write an external recovery journal or preserve an exported event record).
14. AuditLog: generic append-only administrator action record, with allowlisted,
    redacted before/after JSON. Audit entries share the same transaction as successful
    DB mutations. Failed-operation logging is written separately after rollback and
    must not expose secrets.

Core policy proposals needing approval:
- Result workflow is Draft -> Marks Entered -> Reviewed -> Approved -> Published ->
  Archived. Only valid forward transitions; rejected/returned transitions must be
  explicit. Published marks cannot be edited in place; correction creates a revision
  and requires reason and re-approval. Confirm whether approved results may be
  corrected before publication without revision events.
- Grade band boundaries use non-overlapping intervals `[min, max)` except the last
  inclusive upper bound (or another explicitly selected convention); all boundaries
  and complete coverage are validated. Passing is based on obtained marks >= passing
  marks; percentage/grade and pass/fail use exact decimal arithmetic/integers, not
  binary floating point.
- Certificate issuance requires completed enrollment, required published result(s),
  and approved administrator action. Attendance policy is optional and only applies
  when explicitly configured. Fee clearance is excluded by default, as requested.
- Certificate numbering format and whether number allocation occurs at draft or
  issuance are configurable. Allocate atomically at issuance and retain numbers for
  revoked credentials; never recycle.
- SQLite is single-admin/local; no public registration or roles. `admin_id=1` FK
  references existing `administrator_accounts`.

## 3. Logical/physical relation catalogue (proposed)

Conventions: SQLite `INTEGER PRIMARY KEY` for surrogate keys; dates `YYYY-MM-DD`;
UTC timestamps ISO-8601 text; monetary values (if any) integer minor units only.
Foreign keys use `ON UPDATE RESTRICT`; historical rows use `ON DELETE RESTRICT`;
ordinary hard deletion is not offered for published records. Status values are CHECK
constrained. Add indexes for FKs, search filters, and event timelines. Foreign-key
checks must be enabled on every connection and verified in migration/tests.

### Examination and results

`examination_types`:
- `examination_type_id` PK; `type_name` TEXT NOT NULL; `description` TEXT NULL;
  `is_active` INTEGER NOT NULL DEFAULT 1 CHECK in (0,1).
- Candidate/alternate key: `type_name` UNIQUE (case/whitespace normalization enforced
  in service or normalized unique index). FD: type_id -> all attributes; type_name ->
  type_id, description, is_active.

`grade_scales`:
- `grade_scale_id` PK; `scale_name` TEXT NOT NULL UNIQUE; `description` NULL;
  `is_active` bool; `created_at` UTC text. FD: scale_id -> remaining fields;
  scale_name -> scale_id.

`grade_bands`:
- `grade_band_id` PK; `grade_scale_id` FK NOT NULL -> grade_scales RESTRICT;
  `grade_code` TEXT NOT NULL; `display_name` TEXT NOT NULL; `min_percent_bp` INTEGER
  NOT NULL; `max_percent_bp` INTEGER NOT NULL; `description` NULL; `sort_order` INTEGER
  NOT NULL; UNIQUE(grade_scale_id, grade_code), UNIQUE(grade_scale_id, sort_order);
  CHECK 0 <= min < max <= 10000 (basis points). Cross-row overlap/coverage validated
  transactionally by service. FD: grade_band_id -> attributes; (scale_id, grade_code)
  and (scale_id, sort_order) are alternate candidate keys.

`examinations`:
- `examination_id` PK; `examination_type_id` FK NOT NULL; `class_id` FK NOT NULL ->
  class_offerings RESTRICT; `examination_name` TEXT NOT NULL; `examination_date` TEXT
  NOT NULL; `start_time`, `end_time` TEXT NULL; `total_marks_minor` INTEGER NOT NULL
  CHECK >0; `passing_marks_minor` INTEGER NOT NULL CHECK >=0 and <=total; `grade_scale_id`
  FK NOT NULL -> grade_scales RESTRICT; `description` NULL; `status` CHECK in
  DRAFT/MARKS_ENTERED/REVIEWED/APPROVED/PUBLISHED/ARCHIVED; `created_at`,`updated_at`
  UTC text; `created_by_admin_id` FK NOT NULL -> administrator_accounts.
- Candidate key proposal: (class_id, examination_name, examination_date, start_time)
  is not guaranteed unique by business semantics; do NOT make it UNIQUE by assumption.
  PK is the sole guaranteed candidate key unless an approved exam-code policy is added.
- Do not persist academic_year/course/program: offering points to term and course; year
  can be resolved via the agreed academic calendar. The repository has AcademicTerm
  but no confirmed year/term equivalence suitable for implicit duplication.

`examination_participants`:
- `participant_id` PK; `examination_id` FK NOT NULL; `enrollment_id` FK NOT NULL;
  `participation_status` CHECK EXPECTED/ATTENDED/ABSENT/EXCUSED/WITHDRAWN; `created_at`.
- UNIQUE(examination_id,enrollment_id) alternate candidate key. Enrollment determines
  student; no student_id. Enrollment must be Active/Completed as policy allows and
  its `class_id` must equal examination's `class_id`; validate in service and add DB
  trigger if possible to prevent cross-offering references. Snapshot at assignment;
  later enrollment status changes do not erase participant history.

`examination_results`:
- `result_id` PK; `participant_id` FK NOT NULL UNIQUE; `obtained_marks_minor` INTEGER
  NOT NULL CHECK >=0; `percentage_bp` INTEGER NOT NULL CHECK 0..10000; `grade_band_id`
  FK NULL only if no band covers (recommended reject gaps instead); `result_status` CHECK
  PASS/FAIL/INCOMPLETE; `remarks` NULL; `entered_by_admin_id` FK NOT NULL; `entered_at`
  UTC; `approved_at` NULL; `result_version` INTEGER NOT NULL DEFAULT 1 CHECK >0.
- Candidate alternate key participant_id. Database cannot straightforwardly CHECK marks
  against parent examination total; enforce within transaction and guard with trigger.
  Compute percentage as round(obtained * 10000 / total) using integer arithmetic and a
  documented rounding rule. Store only to preserve the exact result-time snapshot.

`result_revisions`:
- `revision_id` PK; `result_id` FK NOT NULL RESTRICT; `version_no` INTEGER NOT NULL;
  `old_obtained_marks_minor`, `new_obtained_marks_minor` INTEGER NOT NULL; `reason`
  TEXT NOT NULL; `changed_by_admin_id` FK NOT NULL; `changed_at` UTC; `old_grade_band_id`,
  `new_grade_band_id` nullable FKs; `old_status`, `new_status`; UNIQUE(result_id,version_no).
  No updates/deletes; append-only trigger. Old/new percentages can be obtained from
  revision snapshots if required; if kept for reproducibility, record them explicitly.

`examination_workflow_events`:
- `event_id` PK; `examination_id` FK NOT NULL; `action_type` TEXT CHECK from enumerated
  workflow actions; `previous_status` NULL; `new_status` NOT NULL; `admin_id` FK NOT NULL;
  `reason` NULL/required for return/correction; `occurred_at` UTC; index(examination_id,
  occurred_at). Immutable.

### Certificates

`certificate_types`:
- `certificate_type_id` PK; `type_name` TEXT NOT NULL UNIQUE; `description` NULL;
  `template_id` FK NULL; `is_active` bool; `requires_passing_result` bool;
  `min_attendance_bp` INTEGER NULL CHECK 0..10000; `eligibility_policy_version` INTEGER
  NOT NULL DEFAULT 1. Type ID/name are candidate keys. Do not store a fee requirement by
  default.

`certificate_templates`:
- `template_id` PK; `template_name` TEXT NOT NULL; `revision_no` INTEGER NOT NULL;
  `relative_file_path` TEXT NOT NULL; `language_code` TEXT NOT NULL; `page_size` TEXT;
  `orientation` CHECK PORTRAIT/LANDSCAPE; `file_sha256` TEXT NOT NULL; `is_active` bool;
  `created_at` UTC; UNIQUE(template_name,revision_no), UNIQUE(relative_file_path).
  Keep historical revisions/files; template references use RESTRICT.

`certificates`:
- `certificate_id` PK; `certificate_number` TEXT NOT NULL UNIQUE; `enrollment_id` FK NOT
  NULL RESTRICT; `certificate_type_id` FK NOT NULL RESTRICT; `final_result_id` FK NULL
  RESTRICT; `template_id` FK NOT NULL RESTRICT; `issue_date` TEXT NOT NULL;
  `completion_date` TEXT NULL; `status` CHECK DRAFT/ISSUED/REVOKED; `generated_relative_path`
  TEXT NULL; `generated_sha256` TEXT NULL; `issued_at` UTC NULL; `created_at` UTC;
  `issued_by_admin_id` FK NULL; `revoked_at` UTC NULL; `revocation_reason` TEXT NULL.
- Student/program/course derived through enrollment and offering; no duplicated student_id,
  program_id or course_id. UNIQUE(enrollment_id,certificate_type_id) is recommended only
  if policy forbids reissue of same type; since replacements/second language copies may be
  valid, default to no such unique constraint until user approves. Certificate number is
  alternate candidate key and never reused.

`certificate_events`:
- `certificate_event_id` PK; `certificate_id` FK NOT NULL; `action_type` CHECK PREVIEWED/
  GENERATED/ISSUED/REPRINTED/VERIFIED/REVOKED; `reason` NULL; `admin_id` FK NOT NULL;
  `occurred_at` UTC; `file_sha256` NULL; immutable. Verification events may be sensitive;
  record minimum necessary data, never verifier personal data absent a policy.

### Backup, settings, audit

`backup_records`:
- `backup_id` PK; `backup_name` TEXT NOT NULL; `backup_type` CHECK MANUAL/AUTOMATIC/
  PRE_MIGRATION/PRE_RESTORE; `backup_path` TEXT NOT NULL; `file_size_bytes` INTEGER NULL
  CHECK >=0; `sha256` TEXT NULL; `schema_version` INTEGER NULL; `app_version` TEXT NULL;
  `status` CHECK RUNNING/VERIFIED/FAILED; `created_at` UTC; `completed_at` UTC NULL;
  `admin_id` FK NULL (automatic); `error_message` TEXT NULL; UNIQUE(backup_path).
  A row is VERIFIED only after archive, DB integrity, manifest and checksum checks.

`restore_events`:
- `restore_id` PK; `backup_id` FK NULL RESTRICT (retain event if catalog row unavailable);
  `restore_target` TEXT NOT NULL; `status` CHECK STARTED/SUCCEEDED/FAILED/ROLLED_BACK;
  `started_at`,`completed_at` UTC; `admin_id` FK NOT NULL; `reason` TEXT NOT NULL;
  `error_message` TEXT NULL; `pre_restore_backup_id` FK NULL; `backup_sha256` TEXT NOT NULL.
  Record restore journal outside the DB being replaced as well, so it survives restore.

`system_settings`:
- `setting_key` TEXT PK (natural candidate key); `category` TEXT NOT NULL; `value_text`
  TEXT NOT NULL; `value_type` CHECK TEXT/INTEGER/BOOLEAN/JSON/PATH; `updated_at` UTC;
  `updated_by_admin_id` FK NOT NULL; `revision` INTEGER NOT NULL DEFAULT 1.
  Validate keys, types, bounds and paths in centralized settings service. No password,
  password hash, API token or secret values. Keep edit history in audit log rather than
  duplicate generic history table. Use typed settings registry and migration-managed
  defaults; unknown keys rejected.

`audit_events` (new, leave `student_audit_logs` intact during compatibility period):
- `audit_id` PK; `admin_id` FK NOT NULL -> administrator_accounts; `module_name` TEXT NOT
  NULL; `entity_name` TEXT NOT NULL; `entity_id` TEXT NOT NULL (TEXT supports varied IDs);
  `action_type` TEXT NOT NULL; `old_values_json`, `new_values_json` TEXT NULL;
  `reason` TEXT NULL; `occurred_at` UTC NOT NULL; `result_status` CHECK SUCCEEDED/FAILED;
  `source_screen` TEXT NULL; `correlation_id` TEXT NULL.
- JSON fields are allowlisted and redacted (exclude password/hash, secret, unnecessary
  personal or audio content). Index(module_name,action_type,occurred_at),
  index(entity_name,entity_id,occurred_at). Append-only UPDATE/DELETE triggers. Successful
  audit insert shares mutation transaction. Failed attempts are logged only after DB
  rollback via a separate short transaction. Avoid duplicating full user records.

## 4. Key and functional dependency report

For each table, PK is the primary candidate key. Additional minimal unique constraints
listed above are alternate candidate keys; every superset of a candidate key is a superkey,
not itself a minimal candidate key. Nullable SQLite UNIQUE columns may allow multiple NULLs;
therefore nullable FKs are not candidate keys. Composite candidate keys are explicitly
listed where natural uniqueness is actually guaranteed (participant `(examination_id,
 enrollment_id)`, grade `(grade_scale_id,grade_code)`, etc.). Do not assert that a name/date
combination is unique without an approved policy.

Principal FDs:
- type_id -> type_name, description, active; type_name -> type_id, description, active.
- scale_id -> scale_name, description, active; scale_name -> scale_id, description, active.
- band_id -> scale_id, code, range, sort; (scale_id,code) -> band attributes.
- examination_id -> its schedule, type, offering, marks, scale and current status;
  offering_id -> course_id -> program_id. Storing course/program on examination would
  create derived/transitive dependencies and update anomalies.
- participant_id -> examination_id,enrollment_id,status; (examination_id,enrollment_id)
  -> participant attributes. enrollment_id -> student_id; do not duplicate student_id.
- result_id -> participant_id, marks/calculated snapshot; participant_id -> result_id,
  marks/calculation. Result revision key `(result_id,version_no)` -> immutable revision.
- certificate_id -> certificate_number, enrollment/type/template/result, issuance state;
  certificate_number -> certificate_id. enrollment_id -> student/class/course/program;
  do not duplicate these derived attributes in certificate row.
- template_id -> template revision/content metadata; `(template_name,revision_no)` -> template.
- setting_key -> category/type/value/revision; avoid category -> setting because a category
  contains many settings.
- backup_id -> path/checksum/status/timestamps; restore_id -> restore metadata.
- audit_id -> action snapshot; not module/entity -> audit because many events exist.

### Superkeys, candidate and alternate keys
Every candidate key K and any superset K ∪ X is a superkey. Minimal keys are those
listed as PK/UNIQUE. For example, `participant_id` is a candidate/primary key, and
`(participant_id, examination_id)` is a non-minimal superkey only if FK consistency is
maintained; it is not an alternate candidate key. No broad set of every theoretical
superkey is enumerated because those are combinatorially unbounded.

## 5. Normalization assessment

All proposed relations are in 1NF: scalar values, no comma-delimited IDs or repeated
columns. M:N assignment between examination and enrollment is resolved by
`examination_participants`; audit/workflow and certificate/revision histories are rows,
not JSON arrays. In 2NF, composite keys are either absent or all non-key attributes depend
on the complete key; grade band's composite alternate key determines its own range/name.
In 3NF, descriptors live on their owning type/scale/template/settings entity; course,
program, student and enrollment are not copied into exam/participant/certificate. In
BCNF, each stated determinant is a candidate key under approved constraints. Intentional
historical snapshots (calculated percentage, result revisions, generated certificate file
hash, backup checksum, and audit before/after allowlisted JSON) freeze past decisions and
are justified temporal snapshots, not updateable copies of live source data.

## 6. Conceptual ERD (Mermaid)

```mermaid
erDiagram
  ADMINISTRATOR_ACCOUNTS ||--o{ EXAMINATIONS : creates
  EXAMINATION_TYPES ||--o{ EXAMINATIONS : categorizes
  CLASS_OFFERINGS ||--o{ EXAMINATIONS : hosts
  COURSES ||--o{ CLASS_OFFERINGS : offered_as
  PROGRAMS ||--o{ COURSES : contains
  GRADE_SCALES ||--o{ GRADE_BANDS : defines
  GRADE_SCALES ||--o{ EXAMINATIONS : grades_with
  EXAMINATIONS ||--o{ EXAMINATION_PARTICIPANTS : includes
  STUDENT_ENROLLMENTS ||--o{ EXAMINATION_PARTICIPANTS : participates
  STUDENTS ||--o{ STUDENT_ENROLLMENTS : enrolls
  EXAMINATION_PARTICIPANTS ||--o| EXAMINATION_RESULTS : receives
  GRADE_BANDS ||--o{ EXAMINATION_RESULTS : assigns
  EXAMINATION_RESULTS ||--o{ RESULT_REVISIONS : corrected_by
  EXAMINATIONS ||--o{ EXAMINATION_WORKFLOW_EVENTS : transitions
  STUDENT_ENROLLMENTS ||--o{ CERTIFICATES : qualifies_for
  CERTIFICATE_TYPES ||--o{ CERTIFICATES : classifies
  CERTIFICATE_TEMPLATES ||--o{ CERTIFICATES : rendered_with
  EXAMINATION_RESULTS o|--o{ CERTIFICATES : supports
  CERTIFICATES ||--o{ CERTIFICATE_EVENTS : history
  ADMINISTRATOR_ACCOUNTS ||--o{ CERTIFICATES : issues
  ADMINISTRATOR_ACCOUNTS ||--o{ AUDIT_EVENTS : performs
  ADMINISTRATOR_ACCOUNTS ||--o{ SYSTEM_SETTINGS : updates
  BACKUP_RECORDS ||--o{ RESTORE_EVENTS : restored_from
```

## 7. Logical and physical ERD detail

Logical ERD is the conceptual diagram above with the full attributes and constraints in
Section 3. Physical SQLite implementation uses INTEGER PK, TEXT ISO dates/times, INTEGER
basis-points for percentages, and CHECK/UNIQUE/FK constraints. Add indexes:
- examinations(class_id, examination_date, status), examinations(examination_type_id),
  participants(examination_id, enrollment_id UNIQUE), participants(enrollment_id),
  results(participant_id UNIQUE), revisions(result_id,version_no), workflow(examination_id,
  occurred_at).
- certificates(certificate_number UNIQUE), certificates(enrollment_id),
  certificates(status,issue_date); events(certificate_id,occurred_at).
- backup_records(status,created_at), restore_events(backup_id,started_at),
  audit_events(module_name,action_type,occurred_at), audit_events(entity_name,entity_id,
  occurred_at), system_settings(category).

SQLite cross-table invariants (participant belongs to same offering as examination; marks
<= parent total; result percentage agrees with current input at write time) require a
transactional service plus defensive triggers where maintainable. Triggers must be tested
for INSERT and UPDATE. SQLite foreign keys are connection-level and must be checked with
`PRAGMA foreign_keys` on every pooled connection and `PRAGMA foreign_key_check` after
migration/restore.

## 8. Migration and recovery plan (proposal only)

1. Obtain the actual production DB file and attachment roots from the Administrator;
   current checkout DB is empty. Do not initialize or migrate it as evidence of production
   schema/data.
2. Close application writers; create a pre-migration full backup using SQLite online
   backup API and archive attachment/config manifest. Verify SHA-256, ZIP contents, SQLite
   `integrity_check`, schema version and attachment hashes. Keep original backup immutable.
3. On a copied DB only: inspect sqlite_master, PRAGMA table_info/index_list/foreign_key_list,
   row counts, duplicate candidates, orphan checks and current migration history. Compare
   physical schema against migration v6 actual result; do not rely solely on ORM metadata.
4. Migration v7 add only the proposed new tables, indexes, checks and triggers. No existing
   table rewrites or destructive rename. Legacy `student_audit_logs` remains and is not
   auto-mapped unless mapping provenance can be established. New features write to generic
   audit; optional read-time union/compatibility reporting can follow approval.
5. Seed a small, documented configurable examination-type set and default grade-scale only
   with explicit approved boundaries. Otherwise start with empty config and require admin
   setup; do not invent passing/attendance policy. Settings defaults are versioned by key.
6. `upgrade_database` records version 7 in same transaction. Backup must precede migration.
   If schema operation fails, rollback transaction; if application is interrupted after
   migration, restore the pre-migration backup through staged restore, verify integrity,
   foreign keys, checksum, attachment manifest and app launch before allowing use.
   No destructive downgrade. Recovery is restore-from-verified-backup, then reapply a
   corrected forward migration on a copy.
7. Test v6->v7 on empty DB and a sanitized copy of real DB. Assert all old IDs/counts and
   sampled values unchanged; schema version advances once; rerun is idempotent; FK checks
   clean; audit append-only rules hold; trigger rules enforce domain constraints.
8. Only after tests and explicit approval, schedule deployment with verified backup and
   administrator confirmation. Keep pre-migration backup separate from the live data path.

## 9. Open decisions required before implementation

Please approve or amend:
A. Examination is scoped to exactly one Course Offering (thus program/course derive).
   How should Placement Tests without a class offering be represented? Options: separate
   exam scope type with optional offering and explicit program/course FK, or disallow until
   an offering exists.
B. Permitted enrollment statuses at participant creation: Active only, or Active and
   Completed? Enrollment must belong to same offering in either case.
C. Grade-scale coverage/boundary convention and whether pass/fail depends solely on marks
   or grade threshold too. Configure default only after decision.
D. Whether a final examination is mandatory for certificate, which attendance threshold
   counts, and whether course completion is currently represented elsewhere. Fees remain
   excluded unless specifically configured.
E. Certificate reissue policy and whether a reissued credential gets a new number; number
   format/prefix and numbering sequence reset policy.
F. Result correction authority/workflow after approval and after publication; all published
   corrections retain old/new values and reason.
G. Backup scope roots beyond known `photos/` and `audio/`, configuration files to include,
   encryption/password policy (do not put secret in metadata), retention limit, schedule,
   and whether off-device copy is needed. Current system is offline/local.
H. Audit retention and redaction policy, including personal data and failed-operation
   details. Existing admin identity uses the single row administrator_accounts.admin_id=1.
I. Confirm the actual deployed SQLite DB copy and attachment paths before making claims
   about existing data and before migration execution.

No backend/UI/migration code has been started for these requested four modules pending the
approval explicitly required in the supplied prompt. Existing code reviewed as-is only.
'''
