# AAMS — واقعي Business Scenarios

## 1. نوی زده‌کوونکی له ثبت څخه تر ګډون

1. `students` کې student ثبتېږي (`student_code` unique؛ first/father names trim non-empty؛ status Active/Inactive).
2. `guardians` کې سرپرست ثبتېږي؛ د اړیکې ډول او `is_primary` د `student_guardians` junction کې ساتل کېږي. Junction composite PK `(student_id,guardian_id)` لري، او partial unique index هر student ته یو primary guardian محدودوي.
3. د عکس فایل `student_photos` کې path/type/current state سره ثبتېږي. یو وخت یوازې یو `is_current=1` عکس.
4. د کورس معماري: `program_categories → programs → courses → course_levels`; `shifts`, `academic_terms`, `classrooms` د `class_offerings` له لارې ټولګی ټاکي. د وخت/خونې تکراري مهالویش په `offering_schedules` کې دی.
5. `student_enrollments` د student، لازمي `program_id` او اختیاري `class_id` سره جوړیږي. **اوسنی سرویس لا program-based enrollment کاروي**؛ `class_id` په ټولو مسیرونو کې ډک نه دی. status `Active/Completed/Withdrawn`.

## 2. د میاشتني فیس جوړول او راټولول

1. `academic_years` کې کال تعریفېږي. `fee_plan_families` د version family ده؛ `fee_plans` د کال، version/effective dates او `fee_components` (MONTHLY/ONE_TIME) نرخونه ساتي.
2. `student_fee_assignments` فیس پالیسي student/enrollment ته ټاکي (active unique partial index په academic year کې). `offering_fee_plans` optional versioned link دی.
3. د هر billing month/component لپاره `monthly_fee_charges` جوړېږي. `UNIQUE(student_fee_assignment_id,fee_component_id,billing_year,billing_month)` د duplicate charge مخه نیسي. `fee_adjustments` تخفیف/معافیت/اصلاح په دلیل سره ساتي.
4. Payment `payments` کې ثبتېږي (`receipt_no` unique، مثبت `amount_received`, method enum، `is_void` lifecycle). تادیه invoice ته نه، بلکې `monthly_fee_charges` ته د `payment_allocations` له لارې تخصیصېږي؛ یوه تادیه څو charge، او charge څو payment ترلاسه کولای شي.
5. Allocation amount > 0 او pair unique؛ د تخصیص مجموعه د payment یا charge له موجوده بیلانس نه لوړه نه شي — service/DB triggers یې ساتي. Allocation immutable دی؛ غلط ثبت د void/refund/adjustment له لارې اصلاح کېږي، delete نه.

## 3. استاد، حاضري او د معاش attribution

1. `teachers` پروفایل، status، employment او legacy default commission ساتي. Temporal نرخونه `teacher_commission_rates` لري.
2. Offering تدریس د `offering_teacher_assignments` له لارې کېږي (valid dates، optional override basis-points، confirmation actor). زوړ `teacher_assignments` د enrollment-level assignment لپاره لا پاتې دی.
3. `offering_schedules` recurring weekday/time/room schedule دی، **نه attendance session**.
4. `student_attendance` په `(enrollment_id,attendance_date)` یو ریکارډ لري؛ `teacher_attendance` په `(teacher_id,attendance_date)` یو ریکارډ لري. Status enum: `PRESENT`, `ABSENT`, `LATE`, `APPROVED_LEAVE`, `UNAPPROVED_ABSENCE`. د زده‌کوونکي/استاد رخصتي جلا approval workflow لري.
5. د معاش یو record `teacher_salaries` کې د teacher/financial period لپاره جوړېږي (unique pair). `teacher_salary_lines` د هر paid fee allocation او refund allocation source snapshot کوي: payment, allocation, charge, enrollment/offering, assignment، `commission_base_minor`, `rate_bps`, `commission_minor`.
6. د محاسبې اصل: `commission_minor = round(base_minor × rate_bps / 10000)` (د implementation rounding دقیق چلند د `app/payroll_service.py` له مخې؛ integer/pul، نه float). د یوازې **واقعاً ترلاسه شوي** فیس lines کارول کېږي؛ refund د منفي/adjustment line له لارې د معاش کمښت جوړوي. Commission rates 0–10000 bps.
7. `teacher_salary_adjustments` bonus/deduction/correction/reversal (reason required, approval workflow); `salary_payments` bank/cash settlement. Locked salary line/payments triggers overwrite/delete منع کوي; VOID reason required.

## 4. Finance, cash & closing

1. `financial_accounts` CASH/BANK account-ууд opening balance pul-ээр. `cash_movements` source-linked IN/OUT signed direction، unique source leg؛ account balance ledger-derived.
2. `expenses` د `expense_categories` سره، positive amount، DRAFT→APPROVED/VOID؛ optional course attribution او admin approval. `other_income` مستقل category/amount/status. د fee refund `fee_refunds` + `refund_allocations` د payment allocation سرچینه ساتي.
3. عمومي `FINANCIAL_TRANSACTION` table نشته؛ report د دې operational ledgers له ترکیب څخه جوړېږي. Polymorphic cash source ID FK نه لري.
4. `financial_periods` د start/end unique (OPEN/REVIEW/CLOSED). تړل شوې موده کې حساس insert/update/delete د SQLite triggers له لارې منع دی.
5. `financial_closes` legacy 1:1 close snapshot؛ `financial_close_snapshots` د هر period/generation immutable close image، source hash او aggregate figures لري. `financial_period_reopens` append-only، generation + reason ثبتوي؛ `financial_corrections` په نوي posting period کې signed adjustment یا reversal ثبتوي، هدف/ledger/reason/approver لازمي.
6. قاعده: تړلې دورې اصلي مالي row مه overwrite/delete کوئ؛ د بیاکتنې لپاره authorized reopen وکاروئ، یا راتلونکې پرانیستې دورې کې correction/reversal poste کړئ. د `financial_closes` او snapshots triggers د پاکولو/بدلون مخه نیسي.

## 5. Exam, Certificate او Backup

- `EXAM`, `EXAM_RESULT`, د زده‌کوونکي `CERTIFICATE`, `BACKUP_RECORD` په موجود DB کې نشته. د دوی طرحه په `EXAM_CERTIFICATE_BACKUP_SETTINGS_DESIGN.py` کې design-only ده.
- AI tool `get_exams_and_certificates_status` څرګندوي چې modules enabled نه دي؛ UI/DB حقیقت باید همداسې راپور کړي، د fake records جوړولو پر ځای.
- Backup د `app/backup_service.py` له لارې ZIP جوړوي (`data/ams.db` + `photos/` + `audio/`) او restore integrity check لري؛ backup metadata یا checksum table نشته.

## 6. یو ورځنی audit/support flow

- حساس student بدلونونه `student_audit_logs` کې student-oriented append-only record دي؛ generic `AUDIT_LOG` په ټولو ماډولونو کې نه شته.
- administrator واحد account دی؛ password hash PBKDF2-HMAC-SHA256، lockout counters/locked-until fields لري.
- `app_settings` key/value ساده table دی، نه هغه design-only settings schema چې typed JSON او admin audit لري.

## 7. واقعي او وړاندیزي ترمنځ عملي توپیر

| وړاندیز شوی flow | واقعي flow | تطبیق اغېز |
|-----------------|------------|-----------|
| Enrollment → Fee Invoice → Invoice Lines | Assignment → Monthly Charge → Payment Allocation | Invoice number/header د DB entity نه دی؛ رسید `payments.receipt_no` دی |
| Attendance Session → Record | recurring `offering_schedules` + date-only `student_attendance` | per-session topic/start/end او session FK نشته |
| Exam → Result → Certificate | هېڅ student exam/certificate table نشته | UI/ERD باید feature د not implemented په توګه وښيي |
| generic Financial Transaction | fee/payment, refunds, expenses, other income, cash movements جدا | aggregation د reporting layer کار دی؛ source-specific lifecycle وساتئ |
| Salary Run + salary line | salary per teacher/period + detailed lines + adjustments + payments | د salary run aggregate table نشته |
| Backup record | file archive only | backup inventory/status/checksum DB کې نه ساتل کېږي |
