"""
AAMS — د ډیټابېس معماري او د معلوماتو ماډل (د بیاکتنې مسوده)
============================================================

وضعیت: یوازې د معمارۍ سند؛ دا د schema migration یا application code نه دی.
د کاروونکي د شرط له مخې، تر کتنې/منظورۍ مخکې هېڅ نوې جدول یا ماډل مه پلي کوئ.
د اوسني branch په repository کې Student/Guardian/Program/Enrollment او محدود fee
ماډلونه شته؛ دا سند د اوسني حالت او غوښتل شوي وروستي ډیزاین ترمنځ واټن ثبتوي.

۱. د اړتیاوو تحلیل او د ساحې حدود
----------------------------------
سیسټم د Windows 10 لپاره offline desktop دی: Python 3.10.9, PySide6, SQLite,
SQLAlchemy 2.x, Pydantic 2.x, Pillow. یوازې یو Administrator؛ login او password
change شته، عامه ثبت او نور accountونه نشته. د password لپاره Argon2id (argon2-cffi)
یا scrypt کارول؛ plaintext او hardcoded/default password منع. د لومړي ځل جوړول باید
په محلي wizard کې له کاروونکي پټنوم واخلي. که DB یوازې په یو Windows حساب کارېږي،
یوازې یو admin row؛ DB credential encryption نه تضمینوي، نو Windows ACL/BitLocker
او خوندي backup اړین دي. آډیو/AI هم local-only optional feature ده.

مهم قواعد: د تطبیق شوې محاسبې له مخې 1 AFN = 100 pul؛ د نوي ledger مقدارونه په
INTEGER pul کې ساتل کېږي او د legacy Numeric(12,2) AFN مقدارونه په دقیق Decimal × 100
بدلېږي؛ هېڅ REAL/float نه. دا د repository د implementation فرض دی، د مالي مسؤل تایید
لا هم لازم دی. ټولې
تاریخي مالي/حاضري/معاش/آډیټ کرښې immutable دي؛ سمون reversal/adjustment دی. راپورونه
له transaction سرچینو محاسبه کېږي، په مرکزي overview کې د اصل نقل نه کېږي. Enrollment
له teacher پرته جوړېږي؛ teacher assignment جلا او اختیاري دی. د تکراري attendance
قاعده: د هر enrollment او نېټې لپاره یو ثبت؛ د ښوونکي لپاره د هر ښوونکي/نېټې یو ثبت.

د بیاکتنې لپاره لا پرانیستې پالیسۍ (پلي کېدل تر تایید ځنډول کېږي):
A. د course او class ترمنځ تعریف: دا طرحه Course catalog، Level، Class offering
   (course + level + shift + academic term) جلا ګڼي.
B. د تعلیمي کال میاشتې/تقویم: اوسنی fee code ۱۰ میاشتې او ۱–۱۲ billing_month ګډوي؛
   وروستی ډیزاین د term/billing period د start/end date پر بنسټ دی، نه د ۱۰/۱۲ سخت فرض.
C. Fee-plan version د enrollment له کومې نېټې اغېزمنېږي او د میاشتې په منځ کې prorate؟
D. د salary commission د refunds د میاشتې د attribution او salary correction policy.
E. د WhatsApp provider: status SENT нь provider acceptance; DELIVERED یوازې callback/receipt
   تایید شي. Provider او opt-in/consent retention policy тусдаа шийдвэрлэнэ.
F. Архив/хадгалалтын хугацаа: student, audio, document, audit retention хугацаа.

۲. Концептуаль модель ба ERD
-----------------------------
ERD (Crow's-foot хэлбэрийн текст):

ADMIN(1) ──< AUDIT_LOG; ADMIN(1) ──< FINANCIAL_CLOSE; ADMIN(1) ──< approvals
STUDENT(1) ──< STUDENT_GUARDIAN >──(1) GUARDIAN
STUDENT(1) ──< ENROLLMENT >──(1) CLASS_OFFERING >──(1) COURSE >──(1) PROGRAM
COURSE(1) ──< LEVEL; CLASS_OFFERING >── SHIFT, ACADEMIC_TERM
TEACHER(1) ──< TEACHER_ASSIGNMENT >──(1) ENROLLMENT; teacher may have history
STUDENT(1) ──< STUDENT_ATTENDANCE >──(1) ENROLLMENT
TEACHER(1) ──< TEACHER_ATTENDANCE
ENROLLMENT(1) ──< ENROLLMENT_FEE_PLAN >──(1) FEE_PLAN_VERSION
ENROLLMENT(1) ──< FEE_CHARGE >──(1) FEE_COMPONENT_VERSION
FEE_CHARGE(1) ──< FEE_ADJUSTMENT; PAYMENT(1) ──< PAYMENT_ALLOCATION >──(1) FEE_CHARGE
PAYMENT(1) ──< REFUND; salary period(1) ──< TEACHER_SALARY_LINE >── teacher
SALARY(1) ──< SALARY_PAYMENT; salary(1) ──< SALARY_ADJUSTMENT
ACCOUNT(1) ──< CASH_MOVEMENT; expense(0..1) ──< EXPENSE_PAYMENT; payment/refund/salary
payment/expense payment reference one cash movement per actual cash leg.
FINANCIAL_PERIOD(1) ──0..1 FINANCIAL_CLOSE_SNAPSHOT
STUDENT/TEACHER/GUARDIAN/EXPENSE/PAYMENT(1) ──< DOCUMENT; VOICE_SESSION(1) ──< AI_EXTRACTION
STUDENT(0..1) ──< WHATSAPP_MESSAGE; GUARDIAN(1) ──< WHATSAPP_MESSAGE

۳. منطقي او فزیکي ماډل (د جدولونو کتلاګ)
-----------------------------------------
عمومي conventions: INTEGER PK AUTOINCREMENT surrogate IDs؛ timestamps په UTC ISO-8601
متني TEXT، نېټې YYYY-MM-DD؛ foreign keys ON DELETE RESTRICT، ON UPDATE RESTRICT؛
د junction د dependent rows لپاره یوازې چې parent-owned وي، ON DELETE CASCADE (لکه
student_guardian) او parent hard delete په عادي عملیاتو کې منع. ټولې مهمې entity ګانې
active/inactive soft status لري. `created_at`, `updated_at` یوازې چې اړتیا وي.
هر id د خپل جدول superkey دی؛ candidate keyونه لاندې UNIQUE ټاکل شوي. id PK surrogate؛
code/number او ټاکل شوي composite UNIQUE alternate candidate key دي. هر UNIQUE key
او د هغه superset superkey ګڼل کېږي. Composite keys په bridge table کې اړین دي.

A. اداره، کتلاګ او زده‌کوونکي
1) administrator: admin_id INTEGER PK; username TEXT NOT NULL UNIQUE;
password_hash TEXT NOT NULL; password_algo TEXT NOT NULL; created_at TEXT NOT NULL;
password_changed_at TEXT NOT NULL; failed_attempts INTEGER NOT NULL DEFAULT 0;
locked_until TEXT NULL. یوازینی row (application/trigger invariant); هېڅ signup نشته.
2) audit_log: audit_id INTEGER PK; admin_id INTEGER NULL FK administrator;
action TEXT NOT NULL; entity_type TEXT NOT NULL; entity_id TEXT NOT NULL;
reason TEXT NULL; before_json TEXT NULL; after_json TEXT NULL; occurred_at TEXT NOT NULL;
request_id TEXT NULL. نه حذفېږي؛ append-only. index(entity_type,entity_id,occurred_at).
3) student: student_id PK; student_code TEXT UNIQUE NOT NULL; first_name TEXT NOT NULL;
last_name TEXT NULL; father_name TEXT NOT NULL; grandfather_name TEXT NULL;
gender TEXT NULL CHECK; birth_date TEXT NULL; phone TEXT NULL; email TEXT NULL;
province/district/address TEXT NULL; registration_date TEXT NOT NULL; status TEXT
CHECK ACTIVE/INACTIVE; notes TEXT NULL; created_at/updated_at TEXT NOT NULL.
Student name is composite concept split into atomic columns; all single-valued per person.
4) guardian: guardian_id PK; full_name TEXT NOT NULL; phone TEXT NULL; whatsapp_phone TEXT
NULL; email/address/notes TEXT NULL; created_at/updated_at TEXT NOT NULL; status.
5) student_guardian (junction): student_id FK, guardian_id FK, relationship TEXT NOT NULL,
is_primary INTEGER NOT NULL DEFAULT 0 CHECK 0/1, linked_at TEXT NOT NULL;
PK(student_id,guardian_id); partial unique one primary guardian per student.
6) student_photo / teacher_photo: photo_id PK; owner_id FK; relative_path TEXT UNIQUE NOT NULL;
file_hash TEXT NULL; mime_type TEXT NOT NULL; size_bytes INTEGER CHECK >0; captured_at TEXT NULL;
is_current INTEGER CHECK; added_at TEXT NOT NULL. Partial UNIQUE(owner_id) WHERE current=1.
7) program: program_id PK; name TEXT UNIQUE NOT NULL; description TEXT NULL; active INTEGER.
Seed the eight named programs; seed rows editable only with audit.
8) course: course_id PK; program_id FK NOT NULL; course_code TEXT UNIQUE NOT NULL;
name TEXT NOT NULL; description TEXT NULL; duration_months INTEGER NULL CHECK >0; active.
UNIQUE(program_id,name). Program and Course remain distinct.
9) level: level_id PK; course_id FK; name TEXT NOT NULL; sequence_no INTEGER NOT NULL;
active; UNIQUE(course_id,name), UNIQUE(course_id,sequence_no).
10) shift: shift_id PK; name TEXT UNIQUE NOT NULL; start_time/end_time TEXT NULL; active.
11) academic_term: term_id PK; name TEXT UNIQUE NOT NULL; start_date/end_date TEXT NOT NULL;
CHECK(end_date>=start_date); status; calendar dates, no assumed month count.
12) class_offering: class_id PK; course_id/level_id/shift_id/term_id FK NOT NULL;
class_code TEXT UNIQUE NOT NULL; capacity INTEGER NULL CHECK >0; active;
UNIQUE(course_id,level_id,shift_id,term_id,class_code).
13) enrollment: enrollment_id PK; student_id FK; class_id FK; start_date TEXT NOT NULL;
end_date TEXT NULL; status CHECK ACTIVE/COMPLETED/WITHDRAWN; created_at TEXT;
UNIQUE(student_id,class_id,start_date). A learner can re-enroll with a later start date.

B. ښوونکي، دنده او حاضري
14) teacher: teacher_id PK; teacher_code TEXT UNIQUE; first_name TEXT NOT NULL;
last_name/father_name/specialty/phone/address TEXT optional as policy permits;
joining_date TEXT NOT NULL; status; created_at/updated_at.
15) teacher_assignment: assignment_id PK; enrollment_id FK; teacher_id FK;
assigned_from TEXT NOT NULL; assigned_to TEXT NULL; commission_basis_points INTEGER NULL
CHECK 0..10000; created_at TEXT; ended_reason TEXT NULL. UNIQUE(enrollment_id,teacher_id,
assigned_from). Temporal overlap invariant disallowed per enrollment for active primary
teacher unless team teaching explicitly approved. Assignment time drives commission attribution.
16) student_attendance: attendance_id PK; enrollment_id FK; attendance_date TEXT;
status CHECK PRESENT/ABSENT/LATE/APPROVED_LEAVE/UNAPPROVED_ABSENCE;
remarks TEXT NULL; created_at TEXT; UNIQUE(enrollment_id,attendance_date).
17) teacher_attendance: attendance_id PK; teacher_id FK; attendance_date TEXT;
status same; remarks TEXT NULL; created_at TEXT; UNIQUE(teacher_id,attendance_date).
18) attendance_policy: policy_id PK; effective_from TEXT; effective_to TEXT NULL;
unapproved_absence_fine_minor INTEGER NOT NULL DEFAULT 5000 CHECK>=0;
currency_code TEXT DEFAULT 'AFN'; late_fine_minor INTEGER NOT NULL DEFAULT 0;
created_at TEXT; approved_by_admin_id FK; UNIQUE(effective_from). Snapshot policy in payroll.

C. نسخه‌بندي فیس او تراکنشونه
19) fee_plan: fee_plan_id PK; name TEXT; currency_code TEXT CHECK AFN; active.
20) fee_plan_version: version_id PK; fee_plan_id FK; version_no INTEGER;
effective_from TEXT; effective_to TEXT NULL; approved_by_admin_id FK; created_at TEXT;
UNIQUE(fee_plan_id,version_no), CHECK date range.
21) fee_component_version: component_version_id PK; version_id FK; component_code TEXT;
name TEXT; amount_minor INTEGER CHECK>=0; frequency CHECK MONTHLY/ONE_TIME;
required INTEGER CHECK 0/1; UNIQUE(version_id,component_code).
22) enrollment_fee_plan: enrollment_id FK; version_id FK; effective_from TEXT;
effective_to TEXT NULL; PK(enrollment_id,effective_from); explicit plan link and history.
23) fee_charge: charge_id PK; enrollment_id FK; component_version_id FK; billing_period_id FK;
amount_due_minor INTEGER CHECK>=0; due_date TEXT; created_at TEXT; status (OPEN/VOID only);
UNIQUE(enrollment_id,component_version_id,billing_period_id). Freeze amount at issuance.
24) billing_period: period_id PK; label TEXT UNIQUE; start_date/end_date TEXT; due_date TEXT;
UNIQUE(start_date,end_date); end>=start. Supports approved calendar.
25) fee_adjustment: adjustment_id PK; charge_id FK; kind CHECK DISCOUNT/WAIVER/DEBIT/CREDIT;
amount_minor INTEGER CHECK>0; reason TEXT NOT NULL; approval_status PENDING/APPROVED/REJECTED;
approved_by_admin_id FK NULL; approved_at TEXT NULL; created_at TEXT. Approved discount
reduces owed, never income. Immutable after approval; reversal is new row referencing original.
26) payment: payment_id PK; receipt_no TEXT UNIQUE; student_id FK; paid_at TEXT;
amount_minor INTEGER CHECK>0; method CASH/BANK/OTHER; account_id FK; status PENDING/CONFIRMED/VOID;
external_reference TEXT NULL; notes TEXT NULL; created_at TEXT; confirmed_at TEXT NULL.
Only CONFIRMED recognized; void via audited reversal, no deletion.
27) payment_allocation: allocation_id PK; payment_id FK; charge_id FK; amount_minor INTEGER
CHECK>0; created_at TEXT; UNIQUE(payment_id,charge_id). Trigger/service invariants: allocated
sum <= payment amount; allocations only among same student; total allocations <= outstanding
charge. No guessed auto-allocation. Refunds are separate rows.
28) refund: refund_id PK; payment_id FK; amount_minor INTEGER CHECK>0; reason TEXT;
status PENDING/APPROVED/REJECTED/PAID; approved_by_admin_id FK; approved_at TEXT;
paid_at TEXT NULL; account_id FK NULL. Only approved/paid recognized according to approved
accounting policy; cannot exceed refundable net allocations. Refund allocation bridge
(refund_allocation: refund_id, allocation_id, amount_minor; composite unique pair) supports
attribution to enrollment/charge; do not infer course.

D. معاش، لګښت، حسابونه، تړل
29) payroll_period: payroll_period_id PK; period_id FK UNIQUE; status OPEN/REVIEW/APPROVED/PAID;
created_at TEXT; approved_by_admin_id FK NULL; approved_at TEXT NULL.
30) teacher_salary: salary_id PK; teacher_id FK; payroll_period_id FK; commission_rate_bps
INTEGER NOT NULL CHECK 0..10000 (monthly immutable snapshot); gross_commission_minor INTEGER;
fine_minor INTEGER; adjustment_total_minor INTEGER; net_salary_minor INTEGER CHECK>=0;
status DRAFT/APPROVED; calculated_at TEXT; approved_by_admin_id FK NULL; UNIQUE(teacher_id,payroll_period_id).
31) salary_line: salary_line_id PK; salary_id FK; teacher_assignment_id FK;
allocation_id FK NULL (payment allocation source); refund_allocation_id FK NULL;
commission_base_minor INTEGER NOT NULL; rate_bps INTEGER; commission_minor INTEGER;
UNIQUE(salary_id,teacher_assignment_id,allocation_id,refund_allocation_id).
The line snapshots collected allocation net of refunds, assignment and rate; all rounding policy
must be documented (integer round half-up at line level).
32) salary_adjustment: adjustment_id PK; salary_id FK; amount_minor INTEGER NOT NULL (signed);
reason TEXT; approval_status; admin FK; approved_at TEXT; reversal_of FK NULL.
33) salary_payment: salary_payment_id PK; salary_id FK; amount_minor INTEGER CHECK>0;
paid_at TEXT; method; account_id FK; receipt_no TEXT UNIQUE; status CONFIRMED/VOID;
created_at TEXT. Paid total <= approved net salary + approved adjustments.
34) expense_category: category_id PK; code TEXT UNIQUE; name TEXT UNIQUE; active.
35) expense: expense_id PK; category_id FK; incurred_on TEXT; description TEXT;
recipient_name TEXT NULL; amount_minor INTEGER CHECK>0; currency_code TEXT AFN;
course_id FK NULL; status DRAFT/APPROVED/VOID; created_at TEXT; approved_by_admin_id FK;
receipt document via document table. Liability recognition independent of cash payment.
36) expense_payment: expense_payment_id PK; expense_id FK; account_id FK; amount_minor INTEGER
CHECK>0; paid_at TEXT; method; receipt_no TEXT NULL; status CONFIRMED/VOID. Partial settle.
37) financial_account: account_id PK; name TEXT UNIQUE; type CASH/BANK; currency_code AFN;
opening_balance_minor INTEGER NOT NULL; opening_date TEXT; active.
38) cash_movement: movement_id PK; account_id FK; occurred_at TEXT; direction IN/OUT;
amount_minor INTEGER CHECK>0; source_type/source_id TEXT; transfer_group_id TEXT NULL;
status CONFIRMED/VOID; reason TEXT NULL; UNIQUE(source_type,source_id,account_id).
Account transfers create exactly two linked legs under one transfer_group; not income/expense.
39) financial_period: period_id PK; period_start TEXT; period_end TEXT; status OPEN/REVIEW/CLOSED;
UNIQUE(period_start,period_end); end>=start.
40) financial_close_snapshot: close_id PK; period_id FK UNIQUE; admin_id FK; closed_at TEXT;
fee_income_minor/refunds_minor/other_income_minor/expense_minor/salary_recognized_minor/
receivable_minor/payable_minor/cash_minor/bank_minor/profit_loss_minor INTEGER NOT NULL;
source_hash TEXT NOT NULL; notes TEXT NULL. Snapshot totals are intentionally stored historical
approval evidence, not authoritative live ledger. Closed period blocks direct mutation; correction
posted as new adjustment/reversal in an open period and references original record.
41) other_income: income_id PK; category/name, date, amount_minor, status, account_id FK,
reason, created_at, approved_by FK; finance transaction source, no duplicate ledger entry.

E. پیام، فایل، غږ او استخراج
42) document: document_id PK; owner_type TEXT; owner_id INTEGER; relative_path TEXT UNIQUE;
sha256 TEXT; mime_type TEXT; size_bytes INTEGER CHECK>0; created_at TEXT; caption TEXT NULL.
Path is relative to managed app data root; owner reference validated in service (polymorphic FK
cannot be native; alternatively use typed nullable FKs with exactly-one CHECK; prefer typed FKs).
43) whatsapp_message: message_id PK; guardian_id FK; student_id FK; channel TEXT DEFAULT WHATSAPP;
template_kind; body TEXT; created_at TEXT; provider_message_id TEXT NULL UNIQUE;
status QUEUED/SUBMITTED/DELIVERED/FAILED; provider_status_at TEXT NULL; error TEXT NULL;
consent_snapshot INTEGER CHECK; no claim sent until provider acceptance/status.
44) voice_session: session_id PK; audio_document_id FK NULL; language TEXT NULL; transcript TEXT NULL;
status; created_at TEXT; student_id FK NULL set only after human-approved creation.
45) ai_extraction: extraction_id PK; session_id FK; extracted_json TEXT; confidence REAL CHECK 0..1;
review_status PENDING/APPROVED/REJECTED; created_at TEXT; reviewed_at TEXT NULL;
AI never writes Student. Approval requires editable field-by-field human review and transaction.
46) app_setting: key TEXT PK; value TEXT; updated_at TEXT; sensitive values excluded or OS-protected.

۴. اړیکې، optionality او delete قواعد
-------------------------------------
Student 1:N Enrollment, Attendance, Photos; Student M:N Guardian via StudentGuardian.
Course 1:N Level/Class; Program 1:N Course; enrollment belongs to exactly one class offering.
Enrollment 1:N dated fee plans/charges/attendance/teacher assignment history.
Teacher M:N Enrollment via dated TeacherAssignment. Payment M:N FeeCharge via PaymentAllocation.
Teacher 1:N attendance/salary. Financial source records are referenced, not copied into overview.
Hard delete restricted for all histories and financial entities; deactivate instead. Parent keys do not
change (ON UPDATE RESTRICT). Junction link delete may be allowed only before any dependent history;
otherwise unlink/deactivate with audit. Optional foreign keys: course on generic expense; student
photo and AI session student. Required foreign keys: enrollment->student/class, charges->enrollment,
allocations->payment/charge, salary->teacher/period.

۵. کلیدونه او Candidate/Super keys
-----------------------------------
Surrogate IDs are PK and minimal candidate keys on entity tables. Codes/receipt number,
username, program/course/shift names and version numbers are alternate candidate keys only where
UNIQUE above. Composite candidate keys: StudentGuardian(student_id,guardian_id);
attendance enrollment/date and teacher/date; version(plan_id,version_no); charge
(enrollment_id,component_version_id,billing_period_id); allocation(payment_id,charge_id);
salary(teacher_id,payroll_period_id); financial period(start,end). Each candidate key and every
superset is a superkey. FK keys are not necessarily unique unless constraint says so. Names,
phones, dates and combinations not explicitly UNIQUE are not identity keys. Natural keys are
business identifiers (codes); surrogate keys keep references stable if labels change.

۶. 1NF / 2NF / 3NF / BCNF
--------------------------
1NF: no comma-separated guardians, courses, fee allocations, photos or phone lists; atomic fields;
repeatable values become Guardian/bridge, PaymentAllocation, Document rows. Name as composite
concept is represented by atomic name parts. Multi-valued phones, if needed, require ContactPoint
(child owner, kind, value, is_primary), not extra phone2/phone3 fields (defer until required).
2NF: bridge tables with composite PK have attributes depending on the entire pair (relationship,
allocation amount); other tables use single-column PK, so no partial dependency. Fee component data
lives in version table, not duplicated per charge except immutable amount snapshot required for
historical issued obligation.
3NF: course name not repeated in enrollment; teacher details not repeated in assignment; category
labels not copied in expense; guardian details stored once; account balance is derived from opening
balance plus cash_movement, not stored mutable. Payment is independent of charge; allocations map it.
Transitive dependencies removed to referenced entities (Program->Course, category->Expense).
BCNF: entity relations have determinants as candidate keys; no non-key determinant retained in
same relation. Temporal overlap and cross-row totals are not expressible as ordinary CHECK; enforce
with transaction service and SQLite triggers, backed by tests. Deliberate snapshots only: issued
charge amount, salary commission rate/lines, financial close approved totals, audit before/after.
These are immutable historical evidence, not editable duplicated facts.

۷. Constraints, indexes, ACID, accounts
---------------------------------------
Set PRAGMA foreign_keys=ON per connection, journal_mode=WAL where safe, busy_timeout. Amount
CHECK >=0, rates in basis points 0..10000, dates valid ISO with service validation, statuses CHECK,
unique receipt/code and composite business keys. Use BEGIN IMMEDIATE for receipt allocation,
payment allocation, salary calculation, month close; one transaction for source row + cash movement
+ audit. On exception rollback all. No cascade from finance, salary, attendance or audit records.
Indexes: every FK; student code/name/father/phone; guardian phone; enrollment student/class/status;
attendance date/entity; assignment enrollment/teacher/effective dates; charges period/enrollment;
payments date/student/status; allocations charge/payment; refunds payment/status;
salary teacher/period; expenses date/category; movements account/date; audit entity/time;
messages guardian/date/status. Partial unique active/current indexes as stated. Verify with EXPLAIN
QUERY PLAN and realistic data; avoid redundant indexes duplicating UNIQUE indexes.

۸. Derived reports (not stored mutable aggregates)
--------------------------------------------------
Fee outstanding = charge amount + approved debit − approved discount/waiver − confirmed allocations
+ eligible refund reversals according to explicit allocation policy. Collected fees = confirmed
payments minus approved refunds, grouped by allocation/enrollment for course/commission reports.
Salary payable = approved net salary minus confirmed salary payments. Expense liability = approved
expense minus confirmed expense payments. Cash/bank = opening balance + confirmed movement legs.
Profit/loss = recognized income − refunds − recognized salary expense − other recognized expenses;
cash flow is separate. Dashboard metrics are SELECT/views; period close stores immutable snapshot.

۹. Data classification of attributes
--------------------------------------
Identifiers: *_id, *_code, receipt_no (key attributes). Composite concepts: personal/student name,
address, academic period (stored as components, not a single opaque blob). Single-valued fields:
status/date/amount per row. Multi-valued: guardian links, attendance, assignments, payments,
documents, allocations (separate rows). Stored: all source facts and immutable financial snapshots.
Derived, not stored live: balances, outstanding amounts, total attendance, net collection, salary
payable and dashboard totals. Mandatory: PK, business-required FK, names, dates, amount, status,
created timestamps. Optional: DOB, gender, secondary contact, address, photo, notes, class capacity,
related course on general expense, external provider reference. Optionality is preserved in schema
and UI; no fake placeholder values.

۱۰. Migration/versioning policy
-------------------------------
Current initialize_database uses metadata.create_all and is NOT a migration mechanism. The repository now has a small forward-only numbered migration runner in
`app/migration_service.py` using `schema_migration_versions` (currently versions 1–9).
It adds missing teacher commission and fee-assignment enrollment columns and replaces the
legacy active-fee uniqueness index. It is an initial in-house migration mechanism, not Alembic;
new migrations require tests against a copy of each supported legacy schema. Before production
migration: verify backup, integrity_check, foreign_key_check, copy/restore test;
never destructive auto-migration. Each migration includes upgrade/downgrade only where safe;
financial/audit destructive downgrade is prohibited, instead forward corrective migration. One
migration per reviewed release; transactional DDL where supported; backfill scripts idempotent;
record app/schema compatibility. Existing databases require a discovery migration: snapshot current
schema, map existing IDs and data, detect invalid constraints/duplicates, preserve legacy records,
produce reconciliation report, migrate on a copy first, compare row counts and financial totals,
then atomically replace after verified backup. Rollback is restore validated backup, not guessed
reverse transforms. Migration test fixtures include empty DB and current production-shaped DB.

۱۱. اوسنی schema gap analysis
------------------------------
Existing app/models.py has students, guardians, student_guardians, programs, enrollments,
voice_sessions, ai_extractions, photos, audit logs. Existing fee_models.py has academic_year,
fee_plans/components, student_fee_assignment (currently student rather than enrollment),
monthly_fee_charge, payment/allocation and fee_adjustment. Existing fee amounts use Decimal Numeric(12,2), while the new ledger uses integer pul (1 AFN = 100
pul); that conversion is implemented but requires institutional accounting approval. Additive tables
now exist for teacher/class/course separation, teacher assignment/attendance, payroll summaries,
refunds, account cash movements, expenses and monthly close snapshots. Finance service operations
and a read-only Center Financial Overview window have been added, but are not yet a complete
production ledger: legacy payment reconciliation to cash accounts is explicit/manual, teacher salary
calculation requires a fee-assignment enrollment link and errors on ambiguous legacy mappings,
refund salary attribution still needs end-to-end validation, and several approval/adjustment workflows
and edit screens remain absent. Date-based closed-period DB guards and append-only audit triggers
exist but do not cover every table/operation. Monthly closing control is now implemented:
`financial_close_snapshots` stores a hashed snapshot per close generation, `financial_period_reopens`
is append-only reopen history (authorized admin + documented reason), and `financial_corrections`
records signed ADJUSTMENT/REVERSAL entries posted in a later open period against closed-period
records; every close, reopen and correction writes an audit log row. Administrator authentication
uses the single `administrator_accounts` row with PBKDF2-HMAC-SHA256 password hashes.
Migration 8 adds the `app_settings(key, value)` table that stores the operator's chosen UI
language (Pashto/Dari/English) and theme (light/dark); these are presentation settings only
and never affect financial or audit data. Current Programs still include plan fields, so need a
carefully reviewed split, not blind rename. Administrator authentication/initialization, document
registry, WhatsApp, salary detail/adjustment management, and UI integration remain incomplete.
Existing voice extraction must stay draft-only; review its service before use.

د بیاکتنې غوښتنه
-----------------
مهرباني وکړئ په ځانګړي ډول A–F پرانیستې پرېکړې، د Course/Class تعریف، د ښوونکو د team-teaching
قاعده، د salary refund attribution، او د AFN اعشاري سیاست تایید/سم کړئ. تر دې بیاکتنې مخکې
هیڅ schema، migration، table/model یا module implementation نه پیلېږي.
"""
