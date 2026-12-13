"""
AAMS — Program, Course, Offering/Section, Schedule او Fee Version معماري
======================================================================

حالت: د PDF پر بنسټ Requirements + Gap Analysis + د پلي کېدو د schema وړاندیز.
دا د migration approval مخکې د بیاکتنې سند دی، نه د migration او نه app code.
د سرچینې ضمیمه: AAMS_Program_Course_Management_Master_Prompt_Pashto (7 مخونه).
هدف: موجود Student/Teacher/Fees/Enrollment entities reuse؛ د تاریخي معلوماتو د mapping
په اړه هېڅ اټکل نه. د course offering پر جوړېدو Teacher Assignment نه جوړېږي.

۱. د PDF اړتیاوې (منل شوې)
---------------------------
* Program عمومي تعلیمي کتګوري ده؛ Course د محتوا/زده‌کړې مشخص کورس؛ Offering/Section د
  Course مشخص batch/تدریسي دوره ده (لکه Beginner English—Morning—Jan 2027).
* Programونه په DB lookup کې ساتل کېږي، نه hard-code؛ د پیل seed list د PDF ۸ نومونه دي.
  کارېدلی Program حذف نه، یوازې inactive/rename د audit له لارې.
* Course دقیق Program ته تړلی؛ Offering دقیق Course او Level ته تړلی؛ Enrollment د Student
  او مشخص Offering ترمنځ دی، نه Program ته.
* Teacher dropdown له موجود Teachers سرچینې؛ default فعالان، غیرفعال یوازې د تاریخي
  assignment په جزییاتو کې؛ assignment یوازې د Administrator څرګند انتخاب او تایید وروسته.
* یوه Offering ته څو استادان یوازې که تایید شوی policy اجازه ورکړي؛ تکراري teacher assignment
  او concurrent schedule conflict د service + database transaction کې چک شي.
* Schedule څو weekly rows-тай байж болно; weekday enum/table, start < end, date validity,
  room/teacher/offering overlap checks; Shift label нь цагийн хуваарийг орлохгүй.
* Fee нь Offering-д холбогдсон, version-тэй, effective-date-тэй; existing Enrollment-ийн
  fee snapshot/charges үл өөрчлөгдөнө. Payment allocation explicit Enrollment/FeeCharge-руу.
* Enrollment-ийн Fee plan нь Enrollment бүрийнх; Course эсвэл Program нэрээр fee тооцохгүй.
* Schedule/fее version өөрчлөлт нь version/history үүсгэнэ; өмнөх түүхийг overwrite хийхгүй.
* Migrations: backup, preflight, test-copy, row-count reconciliation, no ID regeneration,
  failed migration recovery; create_all зөвхөн шинэ test DB-д.
* UI: Program/Course list/form, Offering details/form, searchable active Teacher picker,
  Schedule editor, fee version editor, enrollment integration; capacity, overlap, date, status
  validations; attendance/fees модулиудад ижил Enrollment ID очно.

۲. Өнөөгийн codebase-ийн бодит байдал (аудит)
----------------------------------------------
* `app.models.Program`: program_name, plan_name, description, duration_months, is_active;
  plan_name/duration нь course болон program үүргийг давхцуулж болзошгүй.
* `app.models.Enrollment`: Student + Program гэсэн холбоостой; course_offering FK байхгүй.
* `app.academic_models.Course`, `Level`, `ClassOffering`, `Shift`, `AcademicTerm` нь өмнөх
  architecture-ийн нэмэлт хүснэгтүүд; ClassOffering дээр Course, Level, Shift, Term байгаа ч
  schedule rows/room/section date history UI алга.
* `TeacherAssignment` одоогоор Enrollment-д холбогддог, Offering-д биш; комиссын багана
  байгаа боловч цалин/assignment-ийн бодит урсгал бүрэн биш.
* `app.fee_models.FeePlan` нь academic_year-д холбогддог; effective-dated plan versions ба
  Offering link байхгүй. `FeeComponent` нь Decimal Numeric(12,2). `StudentFeeAssignment`
  одоо nullable `enrollment_id`-тэй; version-specific Offerings-ийн Fee plan сонголт UI алга.
* `MonthlyFeeCharge` нь student_fee_assignment + component + year/month composite uniqueness
  хамгаалалттай; жинхэнэ billing period entity байхгүй. `PaymentAllocation` charge бүрийг
  explicit нэрлэдэг.
* `app/ui/relations_window.py` нь Program сонголт болон Enrollment хуучин Program холбоосоор
  ажиллана; Program/Course/Offering editor болон teacher picker байхгүй.
* Шинэ migration runner v1–v4 additive; course_offering-р legacy Enrollment-ийг mapping хийхгүй.
  Одоогийн migration нь production-shaped бүрэн copy дээр хараахан баталгаажаагүй.
* Одоогийн DB-д `programs` болон `student_enrollments` мөрүүд байж болзошгүй; эх сурвалжийн
  датагаа орлуулж болохгүй. Legacy fee Numeric(12,2), шинэ finance amount integer pul.

٣. Gap analysis ба эрсдэл
---------------------------
| Зүйл | Одоо | Шаардлагатай | Хийхээс өмнөх эрсдэл/арга |
| Program/Course | Program нь plan_name-тэй; Course table нэмсэн | normalized parent-child, program code/category | хуучин plan_name-ийг шууд Course гэж тайлбарлаж болохгүй |
| Offering/Section | class_offerings суурьтай | batch, start/end, status, capacity, class/room location | Level/Course composite consistency батлах |
| Enrollment | Student->Program | Student->Offering; old rows хадгалах | FK-ийг rebuild хийнэ үү эсвэл additive nullable FK + legacy relation? |
| Teacher assignment | Enrollment link | Offering link, explicit confirm, date range, conflicts | нэг Offering-д team teaching зөвшөөрөгдөх эсэх шийдвэр |
| Schedule | байхгүй | weekday/time/date range/room/zone/history | overlap override policy, UI reason capture |
| Classroom | байхгүй | room/capacity/status | capacity >0 ба room overlap |
| Fee version | plan academic year | effective-dated plan version bound to Offering | mid-cycle apply/proration policy, no rewrite of old snapshot |
| Fees per Enrollment | student assignment; enrollment nullable | mandatory new assignment enrollment | legacy mapping ambiguity; manual reconciliation queue |
| Term/calendar | AcademicYear 10 months | exact dates + BillingPeriod | legacy 10-month calendar and Gregorian month inconsistency |
| UI/integration | legacy relation UI | PySide screens + services + Attendance/Fees use same Enrollment | UI database access must remain in service layer |
| Migration | additive v1–v4 | tested backup, upgrade, rollback/recovery, legacy report | no automated mapping to arbitrary offerings |

۴. Санал болгож буй relational logical model
---------------------------------------------
PROGRAM(program_id PK, program_code UK, name UK, description NULL, category_id FK NULL,
status, created_at, updated_at).
PROGRAM_CATEGORY(category_category_id PK, code UK, name UK, status) — зөвхөн category-үүдийг
Administrator өөрөө удирдах шаардлага батлагдвал. Otherwise Category field as controlled lookup.
COURSE(course_id PK, program_id FK NOT NULL, course_code UK, name, level scheme/description,
learning_objectives NULL, duration_value NULL, duration_unit NULL, status, created_at, updated_at).
COURSE_LEVEL(level_id PK, course_id FK NOT NULL, code/name, sequence_no, status,
UK(course_id,code), UK(course_id,sequence_no)).
CLASSROOM(room_id PK, room_code UK, name UK, capacity NULL or >0, location NULL, status).
SHIFT(shift_id PK, shift_code UK, name, status) — semantic label only, exact times in schedule.
ACADEMIC_TERM(term_id PK, name UK, start_date, end_date, status).
COURSE_OFFERING(offering_id PK, course_id FK, level_id FK, term_id FK NULL, shift_id FK NULL,
section_code, batch_name, start_date, end_date, capacity NULL, status, created_at, updated_at,
UK(course_id,level_id,term_id,section_code)). Cross-course Level consistency via composite FK
(UNIQUE course_levels(course_id,level_id), FK offering(course_id,level_id)).
OFFERING_SCHEDULE(schedule_id PK, offering_id FK, weekday 0..6, start_time, end_time,
valid_from, valid_to NULL, room_id FK NULL, timezone default 'Asia/Kabul', status, schedule_version,
CHECK(start_time < end_time), CHECK(valid_to IS NULL OR valid_to >= valid_from)).
TEACHER_ASSIGNMENT(assignment_id PK, offering_id FK, teacher_id FK, assignment_role, valid_from,
valid_to NULL, status, confirmed_at, confirmed_by_admin_id FK, override_reason NULL, created_at).
Enrollment(student_id FK, offering_id FK, dates/status/snapshot) — existing table refactor proposal:
`course_offering_id` nullable FK temporarily + legacy `program_id` retained and marked legacy; no
new enrollment without offering. Final NOT NULL only after unmapped legacy records are resolved.
FEE_PLAN existing table reused as plan/version row: add version_no, effective_from/to, status,
approved_by; UNIQUE(plan family/name or stable plan_code,version_no). `OFFERING_FEE_PLAN`(offering_id,
fee_plan_id/version_id,effective_from,effective_to, approved_at) explicitly binds rates to offering.
ENROLLMENT_FEE_AGREEMENT(enrollment_id, fee_plan_version_id, effective_from, effective_to,
created_at, PK(enrollment_id,effective_from)); frozen fee selection at enrollment. Existing
StudentFeeAssignment retained as legacy import compatibility until migration reconciled.
BILLING_PERIOD(period_id PK, period_code UK such as 2027-01, start/end/due date, status).
FEE_CHARGE existing table reused; add explicit enrollment_id or enforce it through the linked fee
assignment. New charges must hold the frozen amount, effective fee version/component, billing period,
due date and UNIQUE(enrollment_id,component_version_id,period_id). Do not modify old charge rows.

۵. ERD (Mermaid, proposed final core)
--------------------------------------
erDiagram
  PROGRAM ||--o{ COURSE : contains
  COURSE ||--|{ COURSE_LEVEL : offers
  COURSE ||--o{ COURSE_OFFERING : scheduled_as
  COURSE_LEVEL ||--o{ COURSE_OFFERING : level
  ACADEMIC_TERM o|--o{ COURSE_OFFERING : term
  SHIFT o|--o{ COURSE_OFFERING : shift_label
  COURSE_OFFERING ||--o{ OFFERING_SCHEDULE : has
  CLASSROOM o|--o{ OFFERING_SCHEDULE : hosts
  COURSE_OFFERING ||--o{ TEACHER_ASSIGNMENT : assigned
  TEACHER ||--o{ TEACHER_ASSIGNMENT : teaches
  STUDENT ||--o{ ENROLLMENT : registers
  COURSE_OFFERING ||--o{ ENROLLMENT : enrolls_into
  ENROLLMENT ||--o{ ENROLLMENT_FEE_AGREEMENT : price_history
  FEE_PLAN ||--o{ ENROLLMENT_FEE_AGREEMENT : selected_version
  ENROLLMENT ||--o{ FEE_CHARGE : billed
  FEE_CHARGE ||--o{ PAYMENT_ALLOCATION : receives
  PAYMENT ||--o{ PAYMENT_ALLOCATION : allocated

۶. Keys, dependencies, constraints, indexes
---------------------------------------------
Candidate/alternate keys: Program program_code and unique name (if rename policy permits name
uniqueness); Course course_code and (program_id,name); CourseLevel (course_id,code/name) and
(course_id,sequence); Offering ID and natural composite (course_id,level_id,term_id,section_code);
Classroom room_code; Shift shift_code; Schedule surrogate schedule_id plus versioned schedule
composite, not repeated same offering/weekday/time/effective range; Assignment surrogate ID and
(teacher_id,offering_id,valid_from); Enrollment existing surrogate ID, plus (student_id,offering_id,
start_date) if re-enrollment allowed only at distinct start; fee version (plan_family/version_no);
Fee agreement (enrollment_id,effective_from); charge (enrollment_id,component_version,period).
Every PK plus all unique keys and their supersets are superkeys. Natural keys are codes/period
codes; FKs are not candidate keys unless unique. Junction/association entity is required for
Teacher↔Offering and Payment↔FeeCharge M:N.

Functional dependencies: program_id -> program code/name/category/status; course_id -> program_id,
code/name/learning objectives; offering_id -> course_id,level,term,batch,status/capacity; schedule_id
-> offering/day/time/room/date range/version; assignment_id -> offering/teacher/date interval/role;
enrollment_id -> student/offering/registration dates/status; plan_version_id -> currency/effective
interval; charge_id -> enrollment/component/period/amount snapshot. Avoid copying student name,
teacher name, program name, course label, room name into child tables; only legally/financially
frozen fee amount/version and audit before/after are snapshots with documented history purpose.

Checks/unique rules: valid status CHECKs; positive durations/capacities; dates ISO via Pydantic/service
plus DB lexical checks; start<end; unique codes; no overlapping effective fee versions for same plan;
no duplicate active enrollment/teacher assignment under approved policy; one teacher cannot overlap
schedule at same instant; one room cannot host overlapping schedules; one offering's active enrolled
count <= capacity unless documented override with administrator/reason; selected teacher must exist
and be Active on assignment date. SQLite CHECK cannot compare arbitrary rows: transaction-safe
service validation and triggers needed, with indexed conflict predicates and integration tests.
Indexes: all FK; offering(status,course_id,term_id); schedule(offering_id,weekday,valid_from);
schedule(room_id,weekday,valid_from); assignment(teacher_id,valid_from,valid_to,status) and
(offering_id,status); enrollment(offering_id,status) and (student_id,status); fee version(offering,
effective dates), charge(enrollment,period); reuse unique indexes. Avoid redundant indexes.
Delete/update: RESTRICT for historical FK parents; soft deactivate Program/Course/Teacher/Room/Offering;
no hard-delete enrollments/schedules/assignments with linked history. Audit all changes.

Normalization: 1NF: each schedule, teacher assignment, fee component, enrollment is a row; no
comma-separated weekday/teacher/course. 2NF: bridge attributes depend on full composite key;
surrogate PKs or composite uniqueness avoid partial dependencies. 3NF/BCNF: course belongs to
program, offering references course+level/term, schedule references room, assignment references
teacher; labels and room details not transitive copies. Derived student count, free capacity,
active teachers, current fee, enrollment counts are queries/views. Freeze issued charge amount and
fee version; preserve effective-date history; no denormalization beyond documented snapshots.

۷. Migration and data preservation plan
----------------------------------------
1) Backup using current backup service; copy DB and attachments; SQLite `integrity_check` and
   `foreign_key_check`; preserve original copy read-only.
2) Inventory schema version, row counts, duplicate codes, Program/Enrollment/fee rows, FK failures,
   photo/audio paths; create a mapping report.
3) Add Course/Level/Room/Schedule/Offering schema first, plus nullable FK fields; keep all old IDs.
4) Seed initial program rows only if absent, matched by exact normalized names; never rename user data.
   Existing Programs remain same IDs. Do not auto-create fake courses/offerings from Program.plan_name.
5) Existing Enrollment rows stay intact with legacy program_id; map only if there is an unambiguous,
   administrator-approved CourseOffering mapping. Otherwise preserve as legacy-unmapped and report;
   do not block app opening or move IDs.
6) Fee plans: preserve existing Numeric(12,2) values and all charge/payment IDs. A new version is
   created for future changes; old charge amount snapshot untouched. Reconcile fee plan→offering and
   fee assignment→Enrollment explicitly; no guessed association when a student has multiple classes.
7) Version migration scripts; transaction-safe table rebuild only where SQLite requires it; use
   `PRAGMA foreign_keys=OFF` only for controlled rebuild, restore/check ON immediately; write temp
   table, copy columns/IDs, verify totals/counts, rename only after all checks; failure recovery is
   restore backup copy, not partial rollback assumption.
8) Test on empty DB and a masked copy of existing DB. Compare row counts, IDs, FK checks, fee totals,
   receipt allocations, audit and attachment references; test rollback and backup restore. Deploy only
   after manual reconciliation sign-off.

۸. د نامعلومو قواعدو لپاره موقتي او محافظه‌کارانه فرضیې
--------------------------------------------------------
کاروونکي «go ahead and chinge» وویل؛ نو لاندې خوندي defaultونه په کوډ کې وکارول شول. دا لا د ادارې
تایید شوې مالي/تعلیمي پالیسۍ نه دي:
* په یوه وخت کې د هر Offering لپاره یوازې یو فعال استاد؛ team teaching او د commission وېش نشته.
* د استاد او خونې د مهال‌ویش تداخل په بشپړ ډول بندېږي؛ د override تڼۍ یا د دلیل بهیر نشته.
* د Offering ظرفیت د ټاکل شوې خونې له ظرفیت څخه نه شي اوښتلای؛ د ظرفیت override نشته.
* د Course موده په DAY/WEEK/MONTH ټاکل کېدای شي؛ Category په ډیټابېس کې editable lookup دی.
* د فیس نسخه یوازې د میاشتې له لومړۍ نېټې نافذېږي؛ prorating نشته. پخواني FeePlan او Charge نه
  overwrite کېږي. د legacy لس‌میاشتنی AcademicYear معلومات ساتل کېږي؛ د BillingPeriod بشپړ انتقال
  لا نه دی شوی.
* نوی finance service د 1 AFN = 100 pul فرض کوي؛ د مالي مسؤل تایید ته اړتیا لري.
* Program code ځانګړی دی؛ د نوم بدلون د آډیټ log لري، خو د نوم پخوانۍ نسخې جلا نه ساتل کېږي.
* Shift یوازې نوم/label دی؛ دقیق وخت او weekday په OfferingSchedule کې ساتل کېږي. د timezone ټاکنه
  اوس Asia/Kabul ده.

۹. په دې پړاو کې د کوډ بدلونونه او پاتې کار
-------------------------------------------
Migration v5 د Program Category/Code، د Course د مودې فیلډونه، د Offering section/batch/date،
Enrollment.class_id، Classroom، OfferingSchedule، OfferingTeacherAssignment او OfferingFeePlan
زیاتوي. د PDF اته Programونه یوازې هغه وخت seed کېږي چې هماغه نوم مخکې موجود نه وي؛ د legacy IDs
بدلون نه کوي. د CRUD/service validation او PySide Programs/Courses/Offerings کړکۍ ورزیاته شوې؛ د
Enrollment UI له Offering څخه انتخابولای شي او په خپله استاد نه ټاکي. نوی Enrollment د Course له
parent Program څخه legacy program_id هم اخلي؛ دا یوازې د compatibility لپاره دی او راتلونکې
data-preserving table rebuild ته اړتیا لري.

لا بشپړ نه دي: د FeePlan/Component د نه‌بدلېدو قواعد، ښکاره version number او د Charge snapshot؛ د
BillingPeriod انتقال؛ د ټولو legacy سکرینونو له لارې Offering→Enrollment→Fee بشپړ بهیر؛ د edit/archive/
history screens؛ د schedule conflict database triggers او concurrency/race testing؛ category editor؛
د teacher جزئیاتي معلومات؛ او د salary commission د legacy fee assignment سره end-to-end ازموینه.
زاړه Enrollment rows په قصد class_id=NULL پاتې کېږي؛ د مبهمو rows mapping په خپله نه کېږي. د Linux
GUI smoke test د libGL.so.1 د نشتون له امله ونه شو؛ د Windows acceptance test لا اړین دی.

راتلونکی پړاو: د موجود production-shaped DB په خوندي کاپي Migration v5 ازمویل، د Enrollment/Fee
مبهمو mappings راپورول، د edit/history او fee-version approval سکرینونه، او backup/restore migration
workflow ازمویل. د downgrade پر ځای د تایید شوي backup restore طریقه کارول کېږي.
"""
