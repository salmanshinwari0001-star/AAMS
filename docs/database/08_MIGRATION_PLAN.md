# AAMS — Migration History، پلان او د منلو معیارونه

## 1. د Schema موجود حالت

- `app/migration_service.py`: `CURRENT_SCHEMA_VERSION = 10`، migration forward-only.
- Migration runner خپل `schema_migration_versions` history table لري (د ORM د ۵۷ جدولونو له metadata جلا؛ د metadata په شمېر کې نه راځي).
- `schema_version` د application/schema information لپاره جلا ORM table دی.
- Fresh DB: models create + migrations/guards؛ existing DB: یوازې pending additive/forward migrations.
- د repository README په یوې برخې کې v9 یادونه شته؛ باید v10 ته تازه شي ترڅو د مستند حقیقت سره یو شان وي.

## 2. د migrations 1–10 دقیقې موخې

د هرې نسخې هدفونه د `app/migration_service.py` د named migration functions له مخې:

| Version | Function | دنده |
|---|---|---|
| 1 | `_migration_1_initial_metadata` | د migration history جدول جوړول او initial metadata ثبتول |
| 2 | `_migration_2_teacher_commission` | د teacher commission کالمونه/لومړني قواعد |
| 3 | `_migration_3_fee_assignment_enrollment` | fee assignment-ийг enrollment سره холбох nullable FK |
| 4 | `_migration_4_enrollment_fee_uniqueness` | د فعال student/enrollment fee assignment uniqueness indexes |
| 5 | `_migration_5_program_course_offering` | program/course/level/shift/term/offering/schedule معماري او legacy mapping |
| 6 | `_migration_6_fee_plan_versions` | fee-plan family/version/effective-date جوړښت |
| 7 | `_migration_7_period_closing_controls` | financial period closing controls او اړوند guardrails |
| 8 | `_migration_8_app_settings` | د app settings جدول/شکل |
| 9 | `_migration_9_teacher_management` | teacher profile fields، commission rates، qualifications، documents، leaves |
| 10 | `_migration_10_student_leaves` | د student leave جدول/management schema |

> د trigger ټولې runtime DDL په `app/database.py` کې دي او د migration function له نوم سره تل ۱:۱ نه وي؛ د current behavior لپاره دواړه source files ولولئ.

## 3. د راتلونکو schema کارونو لومړیتوب

### P0 — Documentation/schema consistency (د DB بدلون پرته)

1. README کې schema v9 ته v10 بدلول.
2. د `DATABASE_ARCHITECTURE.py` او design doc په سر کې status واضح کول: implemented vs proposed.
3. د migration 1–10 exact inventory او د v10 triggers integration tests ساتل.
4. د دې ERD table/column inventory د metadata پر بنسټ په CI کې validate کول.

### P1 — Data integrity او legacy enrollment (migration اړین کېدای شي)

1. د `student_enrollments` ټولو rows لپاره د `program_id` او nullable `class_id` mapping audit report جوړول.
2. که enrollment uniqueness د business policy برخه وي، دقیق تعریف (student/program? student/offering? تاریخي re-enrollment اجازه؟) تصویب او بیا partial/composite unique migration جوړول؛ بې‌تصویبه generic UNIQUE مه لګوئ.
3. Offerings پر بنسټ attendance ته د بدلون پرېکړه: که per-session attendance لازم وي، `attendance_sessions` + `attendance_records` اضافه کړئ؛ د زړو date-level attendance records mapping معلوم نه دی.
4. Fee currency convention یوه‌لاسي کول: د legacy Decimal AFN څخه pul ته migration یوازې reconciliation/backup/round-trip tests وروسته.

### P2 — Feature implementations (یوازې د محصول مالک د approval وروسته)

5. Exams/results: `exams`, `exam_results` (unique exam+enrollment یا student؟ enrollment د offering source ګڼل کېږي)، marks CHECK، grading policy/version، result audit/approval، migration + tests.
6. Student certificates: `certificates` (student/enrollment/offering FK، unique certificate no، issue/revoke lifecycle، file metadata/hash، eligibility basis)؛ teacher qualification certificates سره مه ګډوئ.
7. Generic audit events: `audit_events` (admin actor FK، entity/action/reference، old/new JSON، reason، timestamp، append-only triggers)؛ `student_audit_logs` له پامه مه غورځوئ/بې‌اجازې مه rename کوئ.
8. Backup catalog: `backup_records` + `restore_events` (type, path/URI, checksum, byte size, status, started/completed, actor)؛ DB backups کې همدا records د restore consistency لپاره بهر/sidecar location کې وساتئ.
9. typed settings که اړتیا وي: `system_settings` د current `app_settings` سره compatibility plan؛ secret values د DB plain text ته مه لیکئ.

### P3 — مالي lifecycle hardening

10. یو currency convention تعریف او schema docs/columns کې currency code مشخص.
11. Check reconciliation endpoint/job: allocation sums, refunds, salary payable, account movement balances, close snapshots.
12. Manual close approval actor اوس د singleton administrator له لارې؛ business غواړي دوه‌व्यक्ति approval бол? separate `approvals` workflow design.

## 4. Exam/Certificate table design — **proposal only, not implemented**

| Proposed entity | Draft key fields (discussion basis only) | Constraints to decide |
|---|---|---|
| `exams` | exam_id PK, offering_id FK, exam_name, scheduled_at/date, total_marks, passing_marks, status, created_by/admin FK | total>0, 0≤passing≤total, offering/date; edit/approval lifecycle |
| `exam_results` | result_id PK, exam_id FK, enrollment_id FK, obtained_marks, grade, remarks, entered_by, entered_at, approved_by/status | unique exam+enrollment; 0≤obtained≤total; enrollment belongs to exam offering |
| `certificates` | certificate_id PK, enrollment_id FK, certificate_no UNIQUE, issued_at, status, file path/hash, eligibility snapshot | one active cert per enrollment? reissue/revoke policy; result/completion checks |

دا schema د کارونکي ۲۶-entity ERD کې راغلی، خو repository یې design-only ګڼي؛ migration رامنځته کول د همدې مستند کولو د scope برخه نه ده.

## 5. د migration منلو gates

هر migration د merge/production مخکې:

- [ ] یو نوی sequential version؛ migration repeat-safe/transactional د runner convention سره برابر.
- [ ] د زاړه DB backup او د schema/data precondition validation.
- [ ] د موجودو rows data migration او orphan detection؛ destructive rewrite نه.
- [ ] Fresh-install test او v9→v10/current→new upgrade test.
- [ ] SQLite FK pragma test، `PRAGMA foreign_key_check` صفر row.
- [ ] PK/FK/NOT NULL/UNIQUE/CHECK/partial-index test.
- [ ] trigger test: accepted path + denied invalid path، په service bypass سره هم.
- [ ] `tests/` کې domain tests (fee allocation/refund/payroll/close/audit) تازه.
- [ ] `CURRENT_SCHEMA_VERSION`, README, architecture docs او ERD هممهاله تازه.
- [ ] د migration وروسته row count، amount reconciliation او rollback/restore procedure مستند.

## 6. د ERD د منلو معیارونه — د اوسني scope نتیجه

| معیار | اوسنی سند |
|---|---|
| ټول entities | ✅ ۵۷ ORM table declarations په `02_COMPLETE_ERD.mmd` کې |
| ټول attributes | ✅ د metadata-generated `03_ENTITY_DATA_DICTIONARY.md` |
| PK/FK/nullable/default/types | ✅ Data dictionary + relationship matrix |
| constraints/indexes | ✅ Data dictionary + `06_DATABASE_CONSTRAINTS.md` |
| relationship cardinality/optional | ✅ `04_RELATIONSHIP_MATRIX.md`، د FK-nullability پر بنسټ |
| fee/payment model درست انعکاس | ✅ Assignment → Charge → Allocation، invoice entities نه شته |
| payroll traceability | ✅ salary lines, refund lines, assignment/source links |
| close/reopen/correction | ✅ period + close/snapshot/reopen/correction |
| exam/certificate/backup | ⚠️ د schema برخه نه ده؛ design-only/ZIP-only په ښکاره label شوي |
| existing schema/migrations validation | ✅ source files/metadata وکتل شول، schema v10/trigger guards پرتله شول |
| database migrations/integrity tests اضافه کول | ❌ دا turn مستندات دي؛ DB code/migrations/tests بدلون نه دی شوی |

---

## ضمیمه A — تخنیکي تولید او اعتبار

- `03_ENTITY_DATA_DICTIONARY.md` د SQLAlchemy `Base.metadata` له tables/columns/constraints/indexes څخه generated دی.
- `02_COMPLETE_ERD.mmd` د ۵۷ ORM tables هر یو لري؛ `schema_migration_versions` runtime migration metadata ده، نه declarative Base table.
- د ERD او موجود source پرتله د docs د جوړېدو په ورځ ترسره شوې؛ schema بدلونونه باید docs regeneration/update ته اړتیا ولري.
