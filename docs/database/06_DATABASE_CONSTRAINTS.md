# AAMS — Database Integrity، Constraints او Triggers

> د CHECK/UNIQUE/partial index لست له SQLAlchemy metadata څخه استخراج شوی (Schema v10).
> د SQLite triggers د `app/database.py` له DDL څخه. DB-level constraint او service-level business guard جلا دي.

## 1. بنسټیز Referential Integrity

- `PRAGMA foreign_keys=ON` د هر connection لپاره فعاله ده.
- د موجود FKs تفصیلي نوم/target/nullable: `03_ENTITY_DATA_DICTIONARY.md`؛ cardinality او delete policy: `04_RELATIONSHIP_MATRIX.md`.
- `ON DELETE RESTRICT` د course/program/academic/account/entity histories ساتي؛ audit, fee, payroll او مالیه cascade نه حذفېږي.
- SQLite کې DB-level FK یوازې هغو ستنو ته شته چې په models کې تعریف شوي؛ polymorphic `(source_type,source_id)`, correction `target_id`, created/approved-by text refs د FK په توګه تضمین نه دي.

## 2. UNIQUE / Composite / Partial Unique

| Table | Constraint / Index | هدف |
|---|---|---|
| `students` | `student_code` UNIQUE | student code |
| `teachers` | `teacher_code` UNIQUE | teacher code |
| `guardians` | unique columns د metadata له مخې | د guardian پېژند |
| `student_guardians` | PK `(student_id,guardian_id)` | تکراري link منع |
| `student_guardians` | partial `uq_one_primary_guardian(student_id) WHERE is_primary=1` | یو primary guardian/student |
| `student_photos` | partial `uq_one_current_photo(student_id) WHERE is_current=1` | یو current photo/student |
| `academic_years` | `name` UNIQUE؛ partial یو فعال کال | د کال identity/فعال singleton |
| `academic_terms` | `term_name` UNIQUE | term identity |
| `class_offerings` | `uq_class_offering(course_id,level_id,shift_id,term_id,class_code)` | offering identity |
| `courses` | `course_code`; `(program_id,course_name)` | course identity |
| `course_levels` | `(course_id,level_name)` او `(course_id,sequence_no)` | level uniqueness |
| `offering_teacher_assignments` | `(offering_id,teacher_id,valid_from)` | temporal assignment starts |
| `teacher_assignments` | `(enrollment_id,teacher_id,assigned_from)` | legacy assignment starts |
| `teacher_commission_rates` | `(teacher_id,effective_from)` | effective commission version |
| `student_attendance` | `(enrollment_id,attendance_date)` | یو attendance/student enrollment/day |
| `teacher_attendance` | `(teacher_id,attendance_date)` | یو attendance/teacher/day |
| `student_fee_assignments` | partial `(enrollment_id,academic_year_id)` active & non-null enrollment; `(student_id,academic_year_id)` active legacy | یو active fee assignment/year |
| `monthly_fee_charges` | `(student_fee_assignment_id,fee_component_id,billing_year,billing_month)` | duplicate charge منع |
| `payments` | `receipt_no` UNIQUE | receipt identity |
| `payment_allocations` | `(payment_id,monthly_fee_charge_id)` | تکراري allocation pair منع |
| `financial_periods` | `(period_start,period_end)` | دوره identity |
| `financial_closes` | `period_id` UNIQUE | legacy close at most one/period |
| `financial_close_snapshots` | `(period_id,generation)` | immutable generation identity |
| `financial_period_reopens` | `(period_id,generation)` | reopen generation identity |
| `financial_corrections` | partial unique reversal by `reversal_of_correction_id`; partial unique one root reversal per target | duplicate reversal guard |
| `teacher_salaries` | `(teacher_id,period_id)` | یو salary/teacher/period |
| `teacher_salary_lines` | partial unique `(salary_id,payment_id,payment_allocation_id)` fee lines؛ `(salary_id,refund_allocation_id)` refund lines | double-count prevention |
| `salary_payments` | `receipt_no` UNIQUE | salary receipt |
| `refund_allocations` | `(refund_id,payment_allocation_id)` | duplicate refund attribution منع |
| `offering_fee_plans` | composite PK `(offering_id,valid_from)` | temporal plan version |
| `cash_movements` | `(source_type,source_id,account_id)` | source leg/account uniqueness |

> ټول constraints نه دي یو ځای تکرار شوي؛ د هر جدول دقیق نوم/SQL expression په `03_ENTITY_DATA_DICTIONARY.md` کې وګورئ.

## 3. CHECK Constraints (د جدول په کچه)

| حوزه | جدولونه او مهم قواعد |
|---|---|
| Identity | `administrator_accounts`: `admin_id=1`, trimmed username، hash length≥20، failed attempts≥0؛ `students`: trimmed first/father name، Active/Inactive؛ `teachers`: status/employment/gender enum |
| Program/course | `program_categories/programs` active 0/1؛ duration >0؛ `courses.duration_unit` DAY/WEEK/MONTH؛ level sequence >0؛ `class_offerings` capacity >0، dates non-reversed، active 0/1؛ rooms capacity/active |
| Schedule | `offering_schedules`: start<end، weekday 0..6، status Active/Inactive، valid dates non-reversed |
| Terms/year | `academic_terms.end_date>=start_date`; academic years end>start، months_count=10 |
| Teacher | commission rate/override 0..10000 bps؛ date intervals non-reversed؛ leave status/type/reason؛ document type/title/size؛ qualification title and valid years |
| Attendance | student/teacher status in PRESENT/ABSENT/LATE/APPROVED_LEAVE/UNAPPROVED_ABSENCE; leave type/status/reason/date; fine policy amount≥0/date |
| Fees | fee plans effective dates/version≥1; component/charge/adjustment amounts `0..9999999999.99`; frequency MONTHLY/ONE_TIME; charge month 1..12; assignment start/end month 1..12 and end≥start; adjustment type DISCOUNT/WAIVER/CORRECTION |
| Payment/refund | payment amount >0 and ≤9999999999.99; method CASH/BANK/MOBILE/OTHER; allocation >0 and ≤limit; refund >0/status enum; refund allocation >0 |
| Financial ledger | account CASH/BANK, opening≥0, active bool; movement amount>0, direction IN/OUT,status CONFIRMED/VOID; expenses/other income positive + status enums; close periods status OPEN/REVIEW/CLOSED; correction amount nonzero, ledger/target/correction enums, reason/approver non-empty |
| Payroll | salary commission bps 0..10000, gross/fine/net≥0, status enum; salary line commission base≥0, bps 0..10000, line type and refund-link shape; adjustment amount nonzero/type/status/reason; salary payment >0/status; |
| AI | `ai_extractions.confidence_score` NULL or 0..1; review status Pending/Approved/Rejected |

## 4. Trigger Guardrail inventory (51 names in `app/database.py`)

### 4.1 Append-only / immutable records

- `trg_audit_log_no_delete`, `trg_audit_log_no_update` — student audit history.
- `trg_payment_no_delete`, `trg_payment_immutable`, `trg_payment_no_unvoid` — payment history.
- `trg_allocation_no_delete`, `trg_allocation_no_update` — allocations.
- `trg_charge_no_delete`, `trg_charge_no_update` — monthly charges.
- `trg_commission_rate_no_delete`, `trg_commission_rate_no_rewrite` — historical rates.
- `trg_financial_close_no_delete`, `trg_financial_close_no_update`.
- `trg_financial_close_snapshot_no_delete`, `trg_financial_close_snapshot_no_update`.
- `trg_financial_correction_no_delete`, `trg_financial_correction_no_update`.
- `trg_financial_period_reopen_no_delete`, `trg_financial_period_reopen_no_update`.
- `trg_teacher_salary_no_delete`, `trg_teacher_salary_no_overwrite`.
- `trg_teacher_salary_line_no_delete`, `trg_teacher_salary_line_no_insert`, `trg_teacher_salary_line_no_update` (salary lifecycle lock).
- `trg_salary_adjustment_no_delete`, `trg_salary_adjustment_locked`.
- `trg_salary_payment_no_delete`, `trg_salary_payment_figures_immutable`, `trg_salary_payment_no_unvoid`.

### 4.2 Cross-row consistency / valid state transitions

- `trg_payment_allocation_insert` — allocation must fit payment/charge balances and related records.
- `trg_charge_consistency_insert`, `trg_charge_consistency_update` — charge year/assignment/component consistency.
- `trg_adjustment_balance_insert`, `trg_adjustment_charge_insert` — adjustment balance and charge ownership checks.
- `trg_assignment_year_insert`, `trg_assignment_year_update` — assignment academic-year consistency.
- `trg_teacher_salary_net_consistent`, `trg_teacher_salary_status_flow`, `trg_salary_payment_no_unvoid`, `trg_salary_payment_void_reason`, `trg_teacher_salary_void_reason` — net figures, transitions, and void reason.
- `trg_financial_period_reopen_count_guard`, `trg_financial_period_reopen_insert` — reopen generation/count enforcement.
- `trg_financial_correction_insert` — correction target/posting period/reversal validity.
- `trg_lock_*` — dynamically generated closed-period immutability guards (finance ledger inserts/updates/deletes).
- `trg_fee_adjustment_closed_period_insert`, `trg_payment_allocation_closed_period_insert` — closed-period posting denial.
- `trg_closed_account_opening_immutable` — opening balance/account immutability once used.
- `trg_financial_period_no_delete_closed`, `trg_financial_period_no_edit_closed` — closed period protected.
- `trg_teacher_salary_line_no_insert` — no new detail once salary locked.

## 5. وړاندیز شوي Integrity Rules — د موجود حقیقت سره پرتله

| وړاندیز | موجود DB حالت | حکم |
|---|---|---|
| unique student/teacher code | UNIQUE constraints | ✅ |
| unique receipt number | `payments.receipt_no`, `salary_payments.receipt_no` unique | ✅ |
| unique certificate number | Certificate table نشته | ❌ design-only |
| one current student photo | partial unique index | ✅ |
| one primary guardian/student | partial unique index | ✅ |
| one enrollment/student/offering | **دا ځانګړی composite UNIQUE نشته**؛ enrollment د program او nullable class له لارې | ⚠️ د duplicate enrollment مخنیوی service-level/د نوي migration اړتیا |
| one attendance/session/enrollment | session entity نشته؛ `(enrollment_id,attendance_date)` unique | ❌ session semantics نشته؛ day-level guard شته |
| one result/exam/student | exam/result entities نشته | ❌ design-only |
| nonnegative amounts | fee, payment, salary, finance CHECKs؛ correction signed nonzero | ✅ د ledger اړوند استثناوې د signed اصلاح لپاره |
| valid salary percentage 0–100 | bps CHECK 0..10000 | ✅ |
| allocation not exceed payment/charge balance | allocation insert trigger + service guard | ✅ |
| FK enforcement | pragma active; real FKs in metadata | ✅، خو polymorphic refs FK نه دي |
| closed period locked | status-aware SQL triggers + service guard | ✅ |
| sensitive changes audited | student only append-only; generic audit نه | ⚠️ جزوي |
| rollback/reversal instead of deleting | payment/refund/correction/payroll triggers | ✅ مالي برخو کې |

## 6. Migration / test gate

- نوي `CHECK`, FK, index یا trigger ته numbered forward-only migration ورزیاتول.
- fresh DB او existing DB دواړه test کول؛ SQLite FK pragma د connection-test له لارې تاییدول.
- د partial unique indexes، triggers، closed-period guard، stale/duplicate payment allocation، payroll line idempotency، reopen generation لپاره tests.
- د schema version truth د `app/migration_service.py` `CURRENT_SCHEMA_VERSION=10` دی؛ README کې د v9 یادونه زوړ/ناهمغږی documentation دی.
