# AAMS — د اړیکو Matrix او Cardinality (Schema v10)

> **Interpretation:** هر قطار د واقعي Foreign Key پر بنسټ دی، نه د مفهومي اټکل پر بنسټ.
> Parent ته د Child FK `NOT NULL` وي → هر Child باید یو Parent ولري؛ FK nullable وي → صفر یا یو Parent.
> Parent له صفر تر ډېرو Childونو لرلای شي. د اړخیز child existence (۱..N) عموماً DB نه تضمینوي.

| Parent | Child | FK / PK | Child → Parent | Parent → Child | DB delete/update | یادښت |
|---|---|---|---|---|---|---|
| `students` | `student_guardians` | `student_id` composite PK/FK | 1 (mandatory) | 0..N | ORM-owned link | M:N junction |
| `guardians` | `student_guardians` | `guardian_id` composite PK/FK | 1 (mandatory) | 0..N | ORM-owned link | د student-guardian جوړه unique د composite PK له لارې |
| `students` | `student_photos` | `student_id` | 1 | 0..N | FK policy see model | partial unique: هر student تر ټولو ۱ `is_current=1` |
| `students` | `student_enrollments` | `student_id` | 1 | 0..N | RESTRICT | زده‌کوونکی Enrollment نه لرلی هم شي |
| `programs` | `student_enrollments` | `program_id` | 1 (legacy mandatory) | 0..N | RESTRICT | **مهم:** د `class_id` له لارې د offering رابطه اختیاري او جلا ده |
| `class_offerings` | `student_enrollments` | `class_id` (nullable) | 0..1 | 0..N | RESTRICT | موجود خدمتونه ډېری وخت `class_id=NULL` پرېږدي |
| `students` | `student_audit_logs` | `student_id` (nullable) | 0..1 | 0..N | ماډل policy | د `student_id=NULL` log کېدای شي |
| `students` | `voice_sessions` | `student_id` (nullable) | 0..1 | 0..N | model policy | |
| `voice_sessions` | `ai_extractions` | `session_id` | 1 | 0..N | model policy | extraction status CHECK |
| `students` | `student_guardians` | `student_id` | 1 | 0..N | — | په `student_guardians` کې پورته ثبت |
| `program_categories` | `programs` | `category_id` nullable | 0..1 | 0..N | RESTRICT | category ټاکل اختیاري |
| `programs` | `courses` | `program_id` | 1 | 0..N | RESTRICT | `(program_id,course_name)` unique |
| `courses` | `course_levels` | `course_id` | 1 | 0..N | RESTRICT | `(course_id,level_name/sequence_no)` unique |
| `courses` | `class_offerings` | `course_id` | 1 | 0..N | RESTRICT | Offering `(course,level,shift,term,class_code)` unique |
| `course_levels` | `class_offerings` | `level_id` | 1 | 0..N | RESTRICT | |
| `shifts` | `class_offerings` | `shift_id` | 1 | 0..N | RESTRICT | |
| `academic_terms` | `class_offerings` | `term_id` | 1 | 0..N | RESTRICT | term dates CHECK |
| `class_offerings` | `offering_schedules` | `offering_id` | 1 | 0..N | model policy | د offering څو weekly schedules ممکن دي |
| `classrooms` | `offering_schedules` | `room_id` nullable | 0..1 | 0..N | model policy | schedule د room پرته هم کېدای شي |
| `teachers` | `teacher_commission_rates` | `teacher_id` | 1 | 0..N | model policy | `(teacher_id,effective_from)` unique |
| `teachers` | `teacher_qualifications` | `teacher_id` | 1 | 0..N | model policy | |
| `teachers` | `teacher_documents` | `teacher_id` | 1 | 0..N | model policy | |
| `teachers` | `teacher_leaves` | `teacher_id` | 1 | 0..N | model policy | |
| `teachers` | `teacher_attendance` | `teacher_id` | 1 | 0..N | model policy | `(teacher_id,attendance_date)` unique |
| `teachers` | `offering_teacher_assignments` | `teacher_id` | 1 | 0..N | RESTRICT | offering-level; `(offering_id,teacher_id,valid_from)` unique |
| `class_offerings` | `offering_teacher_assignments` | `offering_id` | 1 | 0..N | RESTRICT | bps override optional |
| `teachers` | `teacher_assignments` | `teacher_id` | 1 | 0..N | model policy | legacy enrollment-level |
| `student_enrollments` | `teacher_assignments` | `enrollment_id` | 1 | 0..N | model policy | commission bps optional |
| `student_enrollments` | `student_attendance` | `enrollment_id` | 1 | 0..N | model policy | `(enrollment_id,attendance_date)` unique؛ **د session FK نشته** |
| `student_enrollments` | `student_leaves` | `enrollment_id` | 1 | 0..N | model policy | |
| `academic_years` | `fee_plans` | `academic_year_id` | 1 | 0..N | model policy | |
| `fee_plan_families` | `fee_plans` | `family_id` nullable | 0..1 | 0..N | model policy | family/version grouping |
| `fee_plans` | `fee_components` | `fee_plan_id` | 1 | 0..N | model policy | component amount >=0 |
| `fee_plans` | `student_fee_assignments` | `fee_plan_id` | 1 | 0..N | model policy | |
| `academic_years` | `student_fee_assignments` | `academic_year_id` | 1 | 0..N | model policy | partial unique active per enrollment/year or legacy student/year |
| `students` | `student_fee_assignments` | `student_id` | 1 | 0..N | model policy | |
| `student_enrollments` | `student_fee_assignments` | `enrollment_id` nullable | 0..1 | 0..N | model policy | `NULL` allowed for legacy student-only fee assignment |
| `student_fee_assignments` | `monthly_fee_charges` | `student_fee_assignment_id` | 1 | 0..N | trigger immutable | unique assignment/component/year/month |
| `fee_components` | `monthly_fee_charges` | `fee_component_id` | 1 | 0..N | trigger immutable | |
| `academic_years` | `monthly_fee_charges` | `academic_year_id` | 1 | 0..N | trigger immutable | |
| `student_fee_assignments` | `fee_adjustments` | `student_fee_assignment_id` | 1 | 0..N | append-only trigger | amount/type CHECK |
| `monthly_fee_charges` | `fee_adjustments` | `monthly_fee_charge_id` nullable | 0..1 | 0..N | append-only trigger | assignment-level adjustment که charge نه لري هم شته |
| `students` | `payments` | `student_id` | 1 | 0..N | immutable / no delete | `receipt_no` unique؛ void د delete پر ځای |
| `payments` | `payment_allocations` | `payment_id` | 1 | 0..N | no update/delete trigger | allocation amount >0؛ د جمع حد service/trigger guard |
| `monthly_fee_charges` | `payment_allocations` | `monthly_fee_charge_id` | 1 | 0..N | no update/delete trigger | د invoice پر ځای charge ته تخصیص |
| `class_offerings` | `offering_fee_plans` | `offering_id` composite PK/FK | 1 | 0..N | model policy | PK `(offering_id,valid_from)` |
| `fee_plans` | `offering_fee_plans` | `fee_plan_id` | 1 | 0..N | model policy | |
| `payments` | `fee_refunds` | `payment_id` | 1 | 0..N | trigger lifecycle | refund د payment د اصل مقدار سره محدود د service/trigger قاعده |
| `fee_refunds` | `refund_allocations` | `refund_id` | 1 | 0..N | model policy | `(refund_id,payment_allocation_id)` unique |
| `payment_allocations` | `refund_allocations` | `payment_allocation_id` | 1 | 0..N | model policy | refund attribution د اصلي charge allocation ته |
| `financial_periods` | `financial_closes` | `period_id` unique | 1 | 0..1 | no update/delete trigger | هر period ته تر ټولو یو legacy close |
| `financial_periods` | `financial_close_snapshots` | `period_id` | 1 | 0..N | no update/delete trigger | `(period_id,generation)` unique |
| `financial_periods` | `financial_period_reopens` | `period_id` | 1 | 0..N | append-only | generation unique؛ reason required |
| `financial_periods` | `financial_corrections` | `closed_period_id` | 1 | 0..N | append-only | correction د تړلې مودې هدف ساتي |
| `financial_periods` | `financial_corrections` | `posting_period_id` | 1 | 0..N | append-only | اصلاح په پرانیستې مودې کې ثبتېږي |
| `financial_corrections` | `financial_corrections` | `reversal_of_correction_id` nullable self-FK | 0..1 | 0..1 (partial unique) | append-only | د reversal یو correction یوازې یو ځل reverse کېدای شي |
| `administrator_accounts` | `financial_closes` | `admin_id` | 1 | 0..N | close immutable | singleton admin |
| `administrator_accounts` | `financial_close_snapshots` | `admin_id` | 1 | 0..N | snapshot immutable | |
| `administrator_accounts` | `financial_period_reopens` | `admin_id` | 1 | 0..N | append-only | |
| `administrator_accounts` | `financial_corrections` | `admin_id` nullable | 0..1 | 0..N | append-only | `approved_by` متن هم لازمي دی |
| `financial_accounts` | `cash_movements` | `account_id` | 1 | 0..N | RESTRICT | `(source_type,source_id,account_id)` unique |
| `expense_categories` | `expenses` | `category_id` | 1 | 0..N | RESTRICT | |
| `courses` | `expenses` | `course_id` nullable | 0..1 | 0..N | RESTRICT | course-attributed expense اختیاري |
| `administrator_accounts` | `expenses` | `approved_by_admin_id` nullable | 0..1 | 0..N | RESTRICT | DRAFT تر approval مخکې |
| `financial_accounts` | `other_income` | `account_id` nullable | 0..1 | 0..N | model policy | |
| `administrator_accounts` | `fee_refunds` | `approved_by_admin_id` nullable | 0..1 | 0..N | lifecycle trigger | |
| `financial_accounts` | `fee_refunds` | `account_id` nullable | 0..1 | 0..N | model policy | د تادیې account معلومول اختیاري |
| `financial_periods` | `teacher_salaries` | `period_id` | 1 | 0..N | salary lifecycle triggers | unique `(teacher_id,period_id)` |
| `teachers` | `teacher_salaries` | `teacher_id` | 1 | 0..N | salary lifecycle triggers | هر teacher/period یو salary |
| `teacher_salaries` | `teacher_salary_lines` | `salary_id` | 1 | 0..N | no insert/update/delete after lock | snapshot detail lines |
| `teachers` | `teacher_salary_lines` | `teacher_id` | 1 | 0..N | line immutable | |
| `payments` | `teacher_salary_lines` | `payment_id` | 1 | 0..N | line immutable | received payment attribution |
| `payment_allocations` | `teacher_salary_lines` | `payment_allocation_id` | 1 | 0..N | partial unique by salary | received-fee attribution |
| `monthly_fee_charges` | `teacher_salary_lines` | `monthly_fee_charge_id` | 1 | 0..N | line immutable | |
| `class_offerings` | `teacher_salary_lines` | `offering_id` nullable | 0..1 | 0..N | line immutable | derived offering at attribution |
| `student_enrollments` | `teacher_salary_lines` | `enrollment_id` nullable | 0..1 | 0..N | line immutable | |
| `offering_teacher_assignments` | `teacher_salary_lines` | `teacher_assignment_id` nullable | 0..1 | 0..N | line immutable | commission provenance |
| `fee_refunds` | `teacher_salary_lines` | `refund_id` nullable | 0..1 | 0..N | line immutable | refund adjustment line |
| `refund_allocations` | `teacher_salary_lines` | `refund_allocation_id` nullable | 0..1 | 0..N | unique salary/refund allocation | |
| `teacher_salaries` | `teacher_salary_adjustments` | `salary_id` | 1 | 0..N | locked/approval triggers | |
| `administrator_accounts` | `teacher_salary_adjustments` | `approved_by_admin_id` nullable | 0..1 | 0..N | model policy | |
| `teacher_salaries` | `salary_payments` | `salary_id` | 1 | 0..N | figures immutable; no delete | partial/complete settlement |
| `financial_accounts` | `salary_payments` | `account_id` | 1 | 0..N | RESTRICT | |
| `administrator_accounts` | `attendance_policies` | `approved_by_admin_id` nullable | 0..1 | 0..N | RESTRICT | |

---

## M:N او تعقیبي اړیکې

| مفهومي M:N | Junction / chain | Status |
|---|---|---|
| Student ↔ Guardian | `student_guardians` | ✅ حقیقي M:N؛ composite PK، `is_primary` partial unique (یو primary per student) |
| Student ↔ Program | `student_enrollments` (program_id) | ✅ legacy M:N |
| Student ↔ Offering | `student_enrollments` (nullable class_id) | ⚠️ ډیزاین شوی، خو class_id nullable او ځینې legacy flows یې نه کاروي |
| Teacher ↔ Offering | `offering_teacher_assignments` | ✅ M:N temporal assignment |
| Teacher ↔ Enrollment | `teacher_assignments` | ✅ legacy M:N temporal assignment |
| Payment ↔ Fee charge | `payment_allocations` | ✅ M:N allocation; invoice entity نشته |
| Offering ↔ Fee plan | `offering_fee_plans` | ✅ versioned temporal link (composite PK) |

## د optional / mandatory پاملرنې

- `FK nullable` د relationship optionality ښيي؛ د مرکب/څو FK جدولونو لپاره هر FK جلا وګورئ.
- SQLAlchemy model relationship (`relationship()`) د FK constraint بدیل نه دی؛ پورته matrix یوازې واقعي DB FKs ثبتوي.
- `payment_allocations`, `teacher_salary_lines`, `refund_allocations` د business attribution د ارزښت له مخې لازمي linkونه لري؛ Delete/Update triggers یې د history ساتنې لپاره منع کوي.
- `financial_corrections.target_id`, `cash_movements.source_id/source_type` polymorphic text/integer reference دي؛ **FK نه لري**، نو referential integrity د service/trigger په کچه ده.
- `administrator_accounts` singleton دی؛ د `created_by/approved_by` ځینې ستونزې لا متن دي، FK نه دي.
- جدولونه لکه `app_settings`, `schema_version` اړیکې نه لري.
