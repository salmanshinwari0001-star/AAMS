# AAMS — د ډیټابېس معماري او ERD عمومي کتنه

> **حالت:** دا سند د موجوده کوډ (`app/models.py`, `app/academic_models.py`,
> `app/fee_models.py`, `app/finance_models.py`, `app/database.py`,
> `app/migration_service.py`) له واقعي Schema سره پرتله شوی وروستۍ ERD ده.
> دا د وړاندیز شوي ۲۶-جدول ډیزاین پر ځای **۵۷ واقعي جدولونه** ثبتوي.
> **Schema version:** 10 (forward-only migrations 1–10) · **نېټه:** 2026-12-19
> **DB:** SQLite + SQLAlchemy 2.x · **Money:** legacy fee = `Numeric(12,2)` AFN،
> finance/payroll = INTEGER pul (`1 AFN = 100 pul`) · **Commission:** basis points `0..10000`
> **Admin:** یوازې یو (`administrator_accounts.admin_id = 1`, PBKDF2-HMAC-SHA256)

---

## 1. د وړاندیز شوي ERD په اړه مهمه پایله

ستاسو وړاندیز شوی Logical ERD (۲۶ Entities) د اړتیاوو له نظره سم و، خو د
موجوده کوډ له Schema سره **مطابق نه دی**. لاندې لنډیز دی:

| حالت | شمېر | تفصیل |
|------|------|-------|
| وړاندیز شوي چې واقعاً شته (نوم/جوړښت بدلون سره) | 14 | `STUDENT, GUARDIAN, STUDENT_GUARDIAN, STUDENT_PHOTO, TEACHER, COURSE, COURSE_OFFERING, ENROLLMENT, PAYMENT, PAYMENT_ALLOCATION, TEACHER_SALARY_LINE, FINANCIAL_PERIOD, ADMIN_USER, AUDIT_LOG` — ټول د نوم/کالم بدلونونو سره |
| وړاندیز شوي چې **وجود نه لري** (design-only) | 7 | `FEE_INVOICE, INVOICE_LINE, ATTENDANCE_SESSION, ATTENDANCE_RECORD(session FK), EXAM, EXAM_RESULT, CERTIFICATE, FINANCIAL_TRANSACTION, BACKUP_RECORD` — په `EXAM_CERTIFICATE_BACKUP_SETTINGS_DESIGN.py` کې ډیزاین شوي، په DB کې نه دي پلي شوي |
| واقعي جدولونه چې په وړاندیز کې **نه وو** | 31+ | `programs, program_categories, course_levels, shifts, academic_terms, classrooms, offering_schedules, offering_fee_plans, academic_years, fee_plan_families, fee_plans, fee_components, student_fee_assignments, monthly_fee_charges, fee_adjustments, fee_refunds, refund_allocations, financial_accounts, cash_movements, expenses, expense_categories, other_income, financial_closes, financial_close_snapshots, financial_period_reopens, financial_corrections, teacher_salaries, teacher_salary_adjustments, salary_payments, teacher_commission_rates, teacher_qualifications, teacher_documents, teacher_leaves, teacher_assignments, teacher_attendance, student_attendance, student_leaves, attendance_policies, voice_sessions, ai_extractions, app_settings, schema_version` |
| **مجموع واقعي جدولونه** | **57** | د `Base.metadata.tables` څخه شمېرل شوي (migration runner هم `schema_migration_versions` جوړوي) |

> **نتیجه:** وړاندیز شوی ERD د Final ERD په توګه نه شي کارېدلی. دا پیکج
> (`docs/database/01..08`) د واقعي Architecture اساس دی.

---

## 2. د AAMS ۱۲ ماډولونه → واقعي جدولونه

| # | ماډول (وړاندیز) | واقعي جدولونه | حالت |
|---|----------------|---------------|------|
| 1 | Student Management | `students`, `student_photos` | ✅ پلي شوی |
| 2 | Parent / Guardian | `guardians`, `student_guardians` | ✅ پلي شوی (composite PK، نه surrogate) |
| 3 | Teacher Management | `teachers`, `teacher_commission_rates`, `teacher_qualifications`, `teacher_documents`, `teacher_leaves` | ✅ پلي شوی (migration 9) |
| 4 | Course Management | `programs`, `program_categories`, `courses`, `course_levels`, `shifts`, `academic_terms`, `class_offerings`, `classrooms`, `offering_schedules` | ✅ پلي شوی (migration 5) |
| 5 | Enrollment | `student_enrollments` (`program_id` NOT NULL legacy + `class_id` NULLABLE offering) | ✅ پلي شوی، legacy mapping لا پاتې دی |
| 6 | Fee Management | `academic_years`, `fee_plan_families`, `fee_plans`, `fee_components`, `student_fee_assignments`, `monthly_fee_charges`, `payments`, `payment_allocations`, `fee_adjustments`, `offering_fee_plans` | ✅ پلي شوی (Decimal AFN) |
| 7 | Teacher Salary | `teacher_salaries`, `teacher_salary_lines`, `teacher_salary_adjustments`, `salary_payments`, `offering_teacher_assignments`, `teacher_assignments` | ✅ پلي شوی (pul + bps) |
| 8 | Attendance | `student_attendance`, `teacher_attendance`, `student_leaves`, `teacher_leaves`, `attendance_policies` | ✅ پلي شوی (د `ATTENDANCE_SESSION` پر ځای `offering_schedules` + per-date records) |
| 9 | Exam & Results | — | ❌ **design-only** (`EXAM_CERTIFICATE_BACKUP_SETTINGS_DESIGN.py`)؛ AI tool هم `certificates_enabled=False` راپور ورکوي |
| 10 | Certificate | — (یوازې `teacher_qualifications.certificate_no` او `teacher_documents` ډول `CERTIFICATE` شته، چې د زده‌کوونکي تصدیق‌لیک نه دی) | ❌ **design-only** |
| 11 | Finance | `financial_periods`, `financial_closes`, `financial_close_snapshots`, `financial_period_reopens`, `financial_corrections`, `financial_accounts`, `cash_movements`, `expenses`, `expense_categories`, `other_income`, `fee_refunds`, `refund_allocations` | ✅ پلي شوی (pul) |
| 12 | System Management | `administrator_accounts`, `student_audit_logs`, `app_settings`, `schema_version`, `voice_sessions`, `ai_extractions` + `app/backup_service.py` (ZIP، بې‌جدوله) | ⚠️ جزوي — generic `audit_events` / `backup_records` / `system_settings` **نه دي پلي شوي** |

---

## 3. عمومي Conventions (واقعي کوډ)

- **PK:** ټول `INTEGER PRIMARY KEY` (SQLite rowid alias)؛ استثنا: `student_guardians`
  composite PK `(student_id, guardian_id)`، `offering_fee_plans` composite PK
  `(offering_id, valid_from)`، `app_settings.key` TEXT PK، `schema_version.version` PK.
- **FK:** `PRAGMA foreign_keys=ON` په هر connection کې (`app/database.py`)؛ ډیری FKs
  `ON DELETE RESTRICT, ON UPDATE RESTRICT`؛ د `students/guardians/photos/enrollments`
  ORM cascade یوازې د parent-owned junction لپاره دی، مالي/حاضري/آډیټ هېڅکله cascade نه.
- **نېټې/وخت:** ډیری کالمونه TEXT ISO (`YYYY-MM-DD` یا ISO-8601 UTC)؛ یوازې
  `fee_models` کې native `DATE/DATETIME` (`academic_years`, `fee_plans`, `payments`, …).
  هېڅ REAL/float پیسو لپاره نه کارېږي.
- **پیسې:** دوه سیسټمونه — legacy fee (`Numeric(12,2)`) او finance/payroll
  (`INTEGER *_minor` pul). بدلول `Decimal × 100` دی؛ د مالي مسؤل تایید لا لازم دی.
- **Commission:** `commission_basis_points` INTEGER `0..10000` (100% = 10000)؛
  `salary = base × bps / 10000` (integer arithmetic، نه float).
- **Status:** ټول CHECK-constrained؛ `is_active` ډیری ځای `INTEGER 0/1`، په fee کې `BOOLEAN`.
- **Immutability:** مالي/معاش/حاضري/آډیټ کرښې د SQLite triggers له لارې append-only؛
  سمون یوازې د Adjustment/Reversal/VOID له لارې.
- **Migration:** forward-only، `schema_migration_versions` جدول؛ `create_all` یوازې
  fresh DB لپاره؛ هر نوی بدلون = نوی numbered migration + test.

---

## 4. د دې پیکج فایلونه

| فایل | محتوا |
|------|-------|
| `01_ERD_OVERVIEW.md` (دا فایل) | عمومي کتنه، ماډول نقشه، conventions |
| `02_COMPLETE_ERD.mmd` | بشپړ Mermaid ERD — ټول ۵۷ جدولونه + اړیکې (renderable) |
| `03_ENTITY_DATA_DICTIONARY.md` | د هر جدول ټول Attributes، PK/FK، NULL، defaults، CHECK/UNIQUE/Indexes |
| `04_RELATIONSHIP_MATRIX.md` | د ټولو FK اړیکو cardinality/optionality/delete rules + M:N bridges |
| `05_BUSINESS_SCENARIOS.md` | عملي سناریو (ثبت → فیس → تادیه → معاش → حاضري → بندښت) له واقعي جدولونو سره |
| `06_DATABASE_CONSTRAINTS.md` | ټول CHECK/UNIQUE/partial indexes/triggers + د وړاندیز Integrity Rules پرتله |
| `07_FINANCIAL_RULES.md` | د پیسو، معاش، Refund، Correction، Closing/Reopen قواعد |
| `08_MIGRATION_PLAN.md` | Migrations 1–10 تاریخچه + راتلونکی Exam/Certificate/Backup پلان + د منلو معیارونه |

---

## 5. هغه ۵ تخنیکي اصلاحات چې تاسو وړاندیز کړي وو — واقعي حالت

1. **Teacher Salary Attribution:** ✅ پلي شوی — `teacher_salary_lines` هر allocation
   (او refund allocation) د `offering_id/enrollment_id/payment_id/payment_allocation_id/
   monthly_fee_charge_id/teacher_assignment_id` سره تړلي، `commission_base_minor/rate_bps/
   commission_minor` snapshot لري. وړاندیز شوی `SALARY_RUN` پر ځای `teacher_salaries`
   (per-teacher-per-period) + `salary_payments` + `teacher_salary_adjustments` دي.
2. **Payment Reversal:** ✅ پلي شوی — `payments.is_void` (نه حذف)؛ `fee_refunds` +
   `refund_allocations`؛ `salary_payments.status=VOID` د دلیل سره؛ `financial_corrections`
   د بندې مودې لپاره ADJUSTMENT/REVERSAL.
3. **Financial Closing:** ✅ پلي شوی — `financial_periods.status OPEN/REVIEW/CLOSED` +
   `financial_closes` (legacy) + `financial_close_snapshots` (generation-based، hashed) +
   `financial_period_reopens` (append-only) + closed-period triggers (۱۰ جدولونه × ۳ عملیات).
4. **Backup & Restore:** ✅ د `app/backup_service.py` ZIP v2 manifest، schema version، file size/SHA-256، SQLite online backup، DB/foreign-key integrity، path validation، database-referenced media detection، stage او د swap failure rollback لري. `photos/`, `audio/`, `teachers/` documents پکې شامل دي. Inventory جدول، app config secrets او credentials قصداً نه شاملېږي. Restore لا maintenance mode غواړي.
5. **Audit Trail:** ⚠️ جزوي — `student_audit_logs` append-only triggers لري، خو یوازې
   student-oriented دی (`student_id/action/changed_fields/action_date/actor`)؛ generic
   `audit_events` (admin FK + entity + old/new JSON + reason) **design-only** دی.

---

## 6. د پاتې کار (د Final ERD لپاره)

- [ ] د Exam/Results/Certificates جدولونه پلي کول (اوس design-only) — ګورئ `08_MIGRATION_PLAN.md`
- [ ] د `backup_records` / `restore_events` / `system_settings` / generic `audit_events` پلي کول. Backup ZIP اوس v2 manifest، SHA-256، staging، DB integrity، referenced-file checks او rollback swap لري، خو inventory tables لا نشته.
- [ ] د legacy `student_enrollments.program_id` → `class_id` mapping راپور او پاکول
- [ ] د legacy fee `Numeric(12,2)` → pul یوه‌لاسي کولو پالیسي تایید
- [ ] د `financial_transactions` عمومي جدول **نه** جوړول — اوسنی وېش (`expenses/other_income/
      cash_movements/refunds`) وساتل
- [ ] د `fee_invoices/invoice_lines` عمومي جدول **نه** جوړول — اوسنی `monthly_fee_charges`
      + `student_fee_assignments` وساتل (invoice header ته اړتیا یوازې که نوي اړتیا راشي)

