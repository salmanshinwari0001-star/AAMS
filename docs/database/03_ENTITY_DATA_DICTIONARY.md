# AAMS — د Entities بشپړ Data Dictionary (واقعي Schema v10)

> سرچینه: `app/models.py`, `app/academic_models.py`, `app/fee_models.py`, `app/finance_models.py`
> له `Base.metadata` څخه په خودکار ډول تولید شوی — د هر جدول ټول Attributes، PK/FK، NULL، Defaults، CHECK/UNIQUE/Indexes.
> **ډولونه:** `VARCHAR/TEXT` = متن، `INTEGER` = شمېره، `NUMERIC(12,2)` = legacy AFN Decimal، `*_minor` = pul INTEGER، `DATE/DATETIME` = native (یوازې fee ماډل)، `BOOLEAN` = 0/1.

---

## A. زده‌کوونکي، سرپرست او سیسټم (Students, Guardians, System)

### `students`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `student_id` | `INTEGER` | PK | NOT NULL | — |
| `student_code` | `VARCHAR` | UNIQUE | NOT NULL | — |
| `first_name` | `VARCHAR` | — | NOT NULL | — |
| `last_name` | `VARCHAR` | — | NULL | — |
| `father_name` | `VARCHAR` | — | NOT NULL | — |
| `grandfather_name` | `VARCHAR` | — | NULL | — |
| `date_of_birth` | `VARCHAR` | — | NULL | — |
| `gender` | `VARCHAR` | — | NULL | — |
| `phone` | `VARCHAR` | — | NULL | — |
| `email` | `VARCHAR` | — | NULL | — |
| `province` | `VARCHAR` | — | NULL | — |
| `district` | `VARCHAR` | — | NULL | — |
| `address` | `TEXT` | — | NULL | — |
| `admission_date` | `VARCHAR` | — | NOT NULL | — |
| `status` | `VARCHAR` | — | NOT NULL | Active |
| `notes` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `updated_at` | `VARCHAR` | — | NOT NULL | — |

**CHECK / UNIQUE:**

- `ck_student_status`: `status IN ('Active','Inactive')`
- UNIQUE `None`: (student_code)
- `ck_student_first_name`: `length(trim(first_name)) > 0`
- `ck_student_father_name`: `length(trim(father_name)) > 0`

**Indexes:**

- `ix_students_student_code`(student_code)

---

### `guardians`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `guardian_id` | `INTEGER` | PK | NOT NULL | — |
| `full_name` | `VARCHAR` | — | NOT NULL | — |
| `phone_primary` | `VARCHAR` | — | NOT NULL | — |
| `phone_secondary` | `VARCHAR` | — | NULL | — |
| `email` | `VARCHAR` | — | NULL | — |
| `occupation` | `VARCHAR` | — | NULL | — |
| `address` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

---

### `student_guardians`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `student_id` | `INTEGER` | PK FK | NOT NULL | — |
| `guardian_id` | `INTEGER` | PK FK | NOT NULL | — |
| `relationship` | `VARCHAR` | — | NULL | — |
| `is_primary` | `INTEGER` | — | NOT NULL | 0 |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `guardian_id → guardians.guardian_id (ON DELETE —, ON UPDATE —)`
- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_guardian_primary`: `is_primary IN (0,1)`

**Indexes:**

- `ix_guardian_links_guardian`(guardian_id)
- `uq_one_primary_guardian`(student_id) UNIQUE WHERE is_primary = 1

---

### `student_photos`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `photo_id` | `INTEGER` | PK | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NOT NULL | — |
| `photo_path` | `TEXT` | — | NOT NULL | — |
| `photo_type` | `VARCHAR` | — | NULL | — |
| `is_current` | `INTEGER` | — | NOT NULL | 0 |
| `uploaded_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_photo_current`: `is_current IN (0,1)`

**Indexes:**

- `uq_one_current_photo`(student_id) UNIQUE WHERE is_current = 1
- `ix_photos_student`(student_id)

---

### `student_audit_logs`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `log_id` | `INTEGER` | PK | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NULL | — |
| `action` | `VARCHAR` | — | NOT NULL | — |
| `changed_fields` | `TEXT` | — | NULL | — |
| `action_date` | `VARCHAR` | — | NOT NULL | — |
| `actor` | `VARCHAR` | — | NULL | — |

**Foreign Keys:**

- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`

**Indexes:**

- `ix_audit_student_date`(student_id,action_date)

---

### `voice_sessions`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `session_id` | `INTEGER` | PK | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NULL | — |
| `audio_path` | `TEXT` | — | NULL | — |
| `language` | `VARCHAR` | — | NULL | — |
| `transcript` | `TEXT` | — | NULL | — |
| `session_status` | `VARCHAR` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`

---

### `ai_extractions`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `extraction_id` | `INTEGER` | PK | NOT NULL | — |
| `session_id` | `INTEGER` | FK | NOT NULL | — |
| `extracted_data` | `TEXT` | — | NOT NULL | — |
| `confidence_score` | `FLOAT` | — | NULL | — |
| `review_status` | `VARCHAR` | — | NOT NULL | Pending |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `session_id → voice_sessions.session_id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_extraction_confidence`: `confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)`
- `ck_extraction_review`: `review_status IN ('Pending','Approved','Rejected')`

---

### `app_settings`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `key` | `VARCHAR` | PK | NOT NULL | — |
| `value` | `TEXT` | — | NOT NULL | — |

---

### `administrator_accounts`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `admin_id` | `INTEGER` | PK | NOT NULL | — |
| `username` | `VARCHAR(80)` | UNIQUE | NOT NULL | — |
| `password_hash` | `TEXT` | — | NOT NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `password_changed_at` | `VARCHAR` | — | NOT NULL | — |
| `failed_attempts` | `INTEGER` | — | NOT NULL | 0 |
| `locked_until` | `VARCHAR` | — | NULL | — |

**CHECK / UNIQUE:**

- `ck_single_administrator_id`: `admin_id = 1`
- `ck_admin_password_hash`: `length(password_hash) >= 20`
- `ck_admin_username`: `length(trim(username)) > 0`
- `ck_admin_failed_attempts`: `failed_attempts >= 0`
- UNIQUE `None`: (username)

---

### `schema_version`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `version` | `INTEGER` | PK | NOT NULL | — |
| `applied_at` | `VARCHAR` | — | NOT NULL | — |

---

## B. پروګرام، کورس او ټولګی (Programs, Courses, Offerings)

### `program_categories`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `category_id` | `INTEGER` | PK | NOT NULL | — |
| `code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `name` | `VARCHAR(100)` | UNIQUE | NOT NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- UNIQUE `None`: (code)
- `ck_program_category_active`: `is_active IN (0,1)`
- UNIQUE `None`: (name)

---

### `programs`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `program_id` | `INTEGER` | PK | NOT NULL | — |
| `program_code` | `VARCHAR(40)` | UNIQUE | NULL | — |
| `category_id` | `INTEGER` | FK | NULL | — |
| `program_name` | `VARCHAR` | — | NOT NULL | — |
| `plan_name` | `VARCHAR` | — | NULL | — |
| `description` | `TEXT` | — | NULL | — |
| `duration_months` | `INTEGER` | — | NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**Foreign Keys:**

- `category_id → program_categories.category_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_program_duration`: `duration_months IS NULL OR duration_months > 0`
- `ck_program_active`: `is_active IN (0,1)`
- UNIQUE `None`: (program_code)

---

### `courses`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `course_id` | `INTEGER` | PK | NOT NULL | — |
| `program_id` | `INTEGER` | FK | NOT NULL | — |
| `course_code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `course_name` | `VARCHAR(120)` | — | NOT NULL | — |
| `description` | `TEXT` | — | NULL | — |
| `duration_months` | `INTEGER` | — | NULL | — |
| `duration_value` | `INTEGER` | — | NULL | — |
| `duration_unit` | `VARCHAR(8)` | — | NULL | — |
| `learning_objectives` | `TEXT` | — | NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**Foreign Keys:**

- `program_id → programs.program_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_course_duration`: `duration_months IS NULL OR duration_months > 0`
- `ck_course_active`: `is_active IN (0,1)`
- `ck_course_duration_value`: `duration_value IS NULL OR duration_value > 0`
- `ck_course_duration_unit`: `duration_unit IS NULL OR duration_unit IN ('DAY','WEEK','MONTH')`
- UNIQUE `uq_course_program_name`: (program_id,course_name)
- UNIQUE `None`: (course_code)

**Indexes:**

- `ix_courses_program`(program_id)

---

### `course_levels`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `level_id` | `INTEGER` | PK | NOT NULL | — |
| `course_id` | `INTEGER` | FK | NOT NULL | — |
| `level_name` | `VARCHAR(80)` | — | NOT NULL | — |
| `sequence_no` | `INTEGER` | — | NOT NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**Foreign Keys:**

- `course_id → courses.course_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- UNIQUE `uq_level_course_sequence`: (course_id,sequence_no)
- UNIQUE `uq_level_course_name`: (course_id,level_name)
- `ck_level_sequence`: `sequence_no > 0`
- `ck_level_active`: `is_active IN (0,1)`

---

### `shifts`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `shift_id` | `INTEGER` | PK | NOT NULL | — |
| `shift_name` | `VARCHAR(80)` | UNIQUE | NOT NULL | — |
| `start_time` | `VARCHAR(5)` | — | NULL | — |
| `end_time` | `VARCHAR(5)` | — | NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- UNIQUE `None`: (shift_name)
- `ck_shift_active`: `is_active IN (0,1)`

---

### `academic_terms`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `term_id` | `INTEGER` | PK | NOT NULL | — |
| `term_name` | `VARCHAR(80)` | UNIQUE | NOT NULL | — |
| `start_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `end_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- UNIQUE `None`: (term_name)
- `ck_term_dates`: `end_date >= start_date`

---

### `classrooms`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `room_id` | `INTEGER` | PK | NOT NULL | — |
| `room_code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `room_name` | `VARCHAR(100)` | UNIQUE | NOT NULL | — |
| `location` | `VARCHAR(200)` | — | NULL | — |
| `capacity` | `INTEGER` | — | NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- `ck_room_active`: `is_active IN (0,1)`
- UNIQUE `None`: (room_code)
- `ck_room_capacity`: `capacity IS NULL OR capacity > 0`
- UNIQUE `None`: (room_name)

---

### `class_offerings`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `class_id` | `INTEGER` | PK | NOT NULL | — |
| `course_id` | `INTEGER` | FK | NOT NULL | — |
| `level_id` | `INTEGER` | FK | NOT NULL | — |
| `shift_id` | `INTEGER` | FK | NOT NULL | — |
| `term_id` | `INTEGER` | FK | NOT NULL | — |
| `class_code` | `VARCHAR(40)` | — | NOT NULL | — |
| `section_name` | `VARCHAR(100)` | — | NULL | — |
| `batch_name` | `VARCHAR(100)` | — | NULL | — |
| `start_date` | `VARCHAR(10)` | — | NULL | — |
| `end_date` | `VARCHAR(10)` | — | NULL | — |
| `capacity` | `INTEGER` | — | NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**Foreign Keys:**

- `level_id → course_levels.level_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`
- `shift_id → shifts.shift_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`
- `course_id → courses.course_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`
- `term_id → academic_terms.term_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_offering_section_name`: `section_name IS NULL OR length(trim(section_name)) > 0`
- `ck_class_capacity`: `capacity IS NULL OR capacity > 0`
- `ck_class_active`: `is_active IN (0,1)`
- `ck_offering_dates`: `end_date IS NULL OR start_date IS NULL OR end_date >= start_date`
- UNIQUE `uq_class_offering`: (course_id,level_id,shift_id,term_id,class_code)

**Indexes:**

- `ix_class_course_term`(course_id,term_id)

---

### `offering_schedules`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `schedule_id` | `INTEGER` | PK | NOT NULL | — |
| `offering_id` | `INTEGER` | FK | NOT NULL | — |
| `weekday` | `INTEGER` | — | NOT NULL | — |
| `start_time` | `VARCHAR(5)` | — | NOT NULL | — |
| `end_time` | `VARCHAR(5)` | — | NOT NULL | — |
| `valid_from` | `VARCHAR(10)` | — | NOT NULL | — |
| `valid_to` | `VARCHAR(10)` | — | NULL | — |
| `room_id` | `INTEGER` | FK | NULL | — |
| `timezone` | `VARCHAR(64)` | — | NOT NULL | Asia/Kabul |
| `status` | `VARCHAR(10)` | — | NOT NULL | Active |
| `version_no` | `INTEGER` | — | NOT NULL | 1 |

**Foreign Keys:**

- `room_id → classrooms.room_id (ON DELETE RESTRICT, ON UPDATE —)`
- `offering_id → class_offerings.class_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_schedule_weekday`: `weekday BETWEEN 0 AND 6`
- `ck_schedule_status`: `status IN ('Active','Inactive')`
- `ck_schedule_dates`: `valid_to IS NULL OR valid_to >= valid_from`
- `ck_schedule_times`: `start_time < end_time`

**Indexes:**

- `ix_schedule_room_day`(room_id,weekday,valid_from,valid_to)
- `ix_schedule_offering_day`(offering_id,weekday,valid_from,valid_to)

---

### `student_enrollments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `enrollment_id` | `INTEGER` | PK | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NOT NULL | — |
| `program_id` | `INTEGER` | FK | NOT NULL | — |
| `class_id` | `INTEGER` | FK | NULL | — |
| `start_date` | `VARCHAR` | — | NOT NULL | — |
| `end_date` | `VARCHAR` | — | NULL | — |
| `enrollment_status` | `VARCHAR` | — | NOT NULL | Active |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `class_id → class_offerings.class_id (ON DELETE RESTRICT, ON UPDATE —)`
- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`
- `program_id → programs.program_id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_enrollment_status`: `enrollment_status IN ('Active','Completed','Withdrawn')`
- `ck_enrollment_dates`: `end_date IS NULL OR end_date >= start_date`

**Indexes:**

- `ix_enrollments_student`(student_id)
- `ix_enrollments_class`(class_id)
- `ix_enrollments_program`(program_id)

---

## C. ښوونکي او دندې (Teachers & Assignments)

### `teachers`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `teacher_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `first_name` | `VARCHAR(100)` | — | NOT NULL | — |
| `last_name` | `VARCHAR(100)` | — | NULL | — |
| `father_name` | `VARCHAR(100)` | — | NULL | — |
| `specialty` | `VARCHAR(200)` | — | NULL | — |
| `phone` | `VARCHAR(40)` | — | NULL | — |
| `address` | `TEXT` | — | NULL | — |
| `joining_date` | `VARCHAR` | — | NOT NULL | — |
| `status` | `VARCHAR(20)` | — | NOT NULL | Active |
| `commission_basis_points` | `INTEGER` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `updated_at` | `VARCHAR` | — | NOT NULL | — |
| `gender` | `VARCHAR(20)` | — | NULL | — |
| `date_of_birth` | `VARCHAR(10)` | — | NULL | — |
| `email` | `VARCHAR(254)` | — | NULL | — |
| `national_id` | `VARCHAR(40)` | — | NULL | — |
| `province` | `VARCHAR(100)` | — | NULL | — |
| `district` | `VARCHAR(100)` | — | NULL | — |
| `education_level` | `VARCHAR(100)` | — | NULL | — |
| `employment_type` | `VARCHAR(20)` | — | NULL | — |
| `emergency_contact_name` | `VARCHAR(120)` | — | NULL | — |
| `emergency_contact_phone` | `VARCHAR(40)` | — | NULL | — |
| `notes` | `TEXT` | — | NULL | — |

**CHECK / UNIQUE:**

- `ck_teacher_commission_rate`: `commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000`
- UNIQUE `None`: (teacher_code)
- `ck_teacher_employment_type`: `employment_type IS NULL OR employment_type IN ('FULL_TIME','PART_TIME','CONTRACT','VOLUNTEER')`
- `ck_teacher_status`: `status IN ('Active','Inactive')`
- `ck_teacher_gender`: `gender IS NULL OR gender IN ('Male','Female','Other')`

**Indexes:**

- `ix_teachers_name`(first_name,father_name)
- `ix_teachers_phone`(phone)

---

### `teacher_commission_rates`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `rate_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `commission_basis_points` | `INTEGER` | — | NOT NULL | — |
| `effective_from` | `VARCHAR(10)` | — | NOT NULL | — |
| `effective_to` | `VARCHAR(10)` | — | NULL | — |
| `reason` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `created_by` | `VARCHAR(120)` | — | NOT NULL | — |

**Foreign Keys:**

- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_commission_rate_bps`: `commission_basis_points BETWEEN 0 AND 10000`
- UNIQUE `uq_teacher_commission_rate_start`: (teacher_id,effective_from)
- `ck_commission_rate_dates`: `effective_to IS NULL OR effective_to >= effective_from`
- `ck_commission_rate_created_by`: `length(trim(created_by)) > 0`

**Indexes:**

- `ix_teacher_commission_rate_teacher`(teacher_id,effective_from)

---

### `teacher_qualifications`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `qualification_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `title` | `VARCHAR(200)` | — | NOT NULL | — |
| `institution` | `VARCHAR(200)` | — | NULL | — |
| `field_of_study` | `VARCHAR(200)` | — | NULL | — |
| `level` | `VARCHAR(80)` | — | NULL | — |
| `start_year` | `INTEGER` | — | NULL | — |
| `end_year` | `INTEGER` | — | NULL | — |
| `grade` | `VARCHAR(40)` | — | NULL | — |
| `certificate_no` | `VARCHAR(80)` | — | NULL | — |
| `notes` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `updated_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_teacher_qualification_years`: `start_year IS NULL OR end_year IS NULL OR end_year >= start_year`
- `ck_teacher_qualification_start_year`: `start_year IS NULL OR start_year BETWEEN 1900 AND 2100`
- `ck_teacher_qualification_end_year`: `end_year IS NULL OR end_year BETWEEN 1900 AND 2100`
- `ck_teacher_qualification_title`: `length(trim(title)) > 0`

**Indexes:**

- `ix_teacher_qualifications_teacher`(teacher_id)

---

### `teacher_documents`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `document_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `document_type` | `VARCHAR(30)` | — | NOT NULL | — |
| `title` | `VARCHAR(200)` | — | NOT NULL | — |
| `file_path` | `TEXT` | — | NOT NULL | — |
| `original_name` | `VARCHAR(255)` | — | NULL | — |
| `mime_type` | `VARCHAR(100)` | — | NULL | — |
| `size_bytes` | `INTEGER` | — | NULL | — |
| `file_hash` | `VARCHAR(64)` | — | NULL | — |
| `uploaded_at` | `VARCHAR` | — | NOT NULL | — |
| `uploaded_by` | `VARCHAR(120)` | — | NULL | — |
| `notes` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_teacher_document_title`: `length(trim(title)) > 0`
- `ck_teacher_document_type`: `document_type IN ('NATIONAL_ID','EDUCATION','CONTRACT','CERTIFICATE','RESUME','OTHER')`
- `ck_teacher_document_size`: `size_bytes IS NULL OR size_bytes >= 0`

**Indexes:**

- `ix_teacher_documents_teacher`(teacher_id)

---

### `teacher_leaves`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `leave_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `leave_type` | `VARCHAR(20)` | — | NOT NULL | — |
| `start_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `end_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | PENDING |
| `requested_at` | `VARCHAR` | — | NOT NULL | — |
| `requested_by` | `VARCHAR(120)` | — | NULL | — |
| `decided_at` | `VARCHAR` | — | NULL | — |
| `decided_by` | `VARCHAR(120)` | — | NULL | — |
| `decision_note` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_teacher_leave_type`: `leave_type IN ('ANNUAL','SICK','EMERGENCY','UNPAID','OTHER')`
- `ck_teacher_leave_reason`: `length(trim(reason)) > 0`
- `ck_teacher_leave_dates`: `end_date >= start_date`
- `ck_teacher_leave_status`: `status IN ('PENDING','APPROVED','REJECTED','CANCELLED')`

**Indexes:**

- `ix_teacher_leaves_teacher`(teacher_id,start_date)
- `ix_teacher_leaves_status`(status)

---

### `offering_teacher_assignments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `assignment_id` | `INTEGER` | PK | NOT NULL | — |
| `offering_id` | `INTEGER` | FK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `valid_from` | `VARCHAR(10)` | — | NOT NULL | — |
| `valid_to` | `VARCHAR(10)` | — | NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | Active |
| `confirmed_at` | `VARCHAR` | — | NOT NULL | — |
| `confirmed_by` | `VARCHAR(100)` | — | NOT NULL | — |
| `override_reason` | `TEXT` | — | NULL | — |
| `commission_basis_points` | `INTEGER` | — | NULL | — |

**Foreign Keys:**

- `offering_id → class_offerings.class_id (ON DELETE RESTRICT, ON UPDATE —)`
- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_offering_teacher_dates`: `valid_to IS NULL OR valid_to >= valid_from`
- `ck_offering_teacher_commission_override`: `commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000`
- `ck_offering_teacher_status`: `status IN ('Active','Inactive')`
- `ck_offering_teacher_confirmed_by`: `length(trim(confirmed_by)) > 0`
- UNIQUE `uq_offering_teacher_assignment_start`: (offering_id,teacher_id,valid_from)

**Indexes:**

- `ix_offering_teacher_teacher_dates`(teacher_id,valid_from,valid_to)
- `ix_offering_teacher_offering`(offering_id,status)

---

### `teacher_assignments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `assignment_id` | `INTEGER` | PK | NOT NULL | — |
| `enrollment_id` | `INTEGER` | FK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `assigned_from` | `VARCHAR(10)` | — | NOT NULL | — |
| `assigned_to` | `VARCHAR(10)` | — | NULL | — |
| `commission_basis_points` | `INTEGER` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `ended_reason` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `enrollment_id → student_enrollments.enrollment_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`
- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_teacher_assignment_dates`: `assigned_to IS NULL OR assigned_to >= assigned_from`
- `ck_teacher_commission_rate`: `commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000`
- UNIQUE `uq_teacher_assignment_start`: (enrollment_id,teacher_id,assigned_from)

**Indexes:**

- `ix_teacher_assignments_enrollment`(enrollment_id)
- `ix_teacher_assignments_teacher_dates`(teacher_id,assigned_from,assigned_to)

---

## D. حاضري او رخصتۍ (Attendance & Leaves)

### `student_attendance`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `attendance_id` | `INTEGER` | PK | NOT NULL | — |
| `enrollment_id` | `INTEGER` | FK | NOT NULL | — |
| `attendance_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `status` | `VARCHAR(24)` | — | NOT NULL | — |
| `remarks` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `enrollment_id → student_enrollments.enrollment_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_student_attendance_status`: `status IN ('PRESENT','ABSENT','LATE','APPROVED_LEAVE','UNAPPROVED_ABSENCE')`
- UNIQUE `uq_student_attendance_day`: (enrollment_id,attendance_date)

**Indexes:**

- `ix_student_attendance_date`(attendance_date)

---

### `teacher_attendance`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `attendance_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `attendance_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `status` | `VARCHAR(24)` | — | NOT NULL | — |
| `remarks` | `TEXT` | — | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_teacher_attendance_status`: `status IN ('PRESENT','ABSENT','LATE','APPROVED_LEAVE','UNAPPROVED_ABSENCE')`
- UNIQUE `uq_teacher_attendance_day`: (teacher_id,attendance_date)

**Indexes:**

- `ix_teacher_attendance_date`(attendance_date)

---

### `student_leaves`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `leave_id` | `INTEGER` | PK | NOT NULL | — |
| `enrollment_id` | `INTEGER` | FK | NOT NULL | — |
| `leave_type` | `VARCHAR(20)` | — | NOT NULL | — |
| `start_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `end_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | PENDING |
| `requested_at` | `VARCHAR` | — | NOT NULL | — |
| `requested_by` | `VARCHAR(120)` | — | NULL | — |
| `decided_at` | `VARCHAR` | — | NULL | — |
| `decided_by` | `VARCHAR(120)` | — | NULL | — |
| `decision_note` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `enrollment_id → student_enrollments.enrollment_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_student_leave_reason`: `length(trim(reason)) > 0`
- `ck_student_leave_dates`: `end_date >= start_date`
- `ck_student_leave_status`: `status IN ('PENDING','APPROVED','REJECTED','CANCELLED')`
- `ck_student_leave_type`: `leave_type IN ('ANNUAL','SICK','EMERGENCY','UNPAID','OTHER')`

**Indexes:**

- `ix_student_leaves_enrollment`(enrollment_id,start_date)
- `ix_student_leaves_status`(status)

---

### `attendance_policies`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `policy_id` | `INTEGER` | PK | NOT NULL | — |
| `effective_from` | `VARCHAR(10)` | — | NOT NULL | — |
| `effective_to` | `VARCHAR(10)` | — | NULL | — |
| `unapproved_absence_fine_minor` | `INTEGER` | — | NOT NULL | 5000 |
| `late_fine_minor` | `INTEGER` | — | NOT NULL | 0 |
| `currency_code` | `VARCHAR(3)` | — | NOT NULL | AFN |
| `approved_by_admin_id` | `INTEGER` | FK | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `approved_by_admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE RESTRICT)`

**CHECK / UNIQUE:**

- `ck_policy_absence_fine`: `unapproved_absence_fine_minor >= 0`
- `ck_policy_late_fine`: `late_fine_minor >= 0`
- `ck_policy_dates`: `effective_to IS NULL OR effective_to >= effective_from`

**Indexes:**

- `uq_attendance_policy_start`(effective_from) UNIQUE

---

## E. فیس (Fees — legacy Decimal AFN)

### `academic_years`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `name` | `VARCHAR(30)` | UNIQUE | NOT NULL | — |
| `start_date` | `DATE` | — | NOT NULL | — |
| `end_date` | `DATE` | — | NOT NULL | — |
| `months_count` | `INTEGER` | — | NOT NULL | 10 |
| `is_active` | `BOOLEAN` | — | NOT NULL | False |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**CHECK / UNIQUE:**

- UNIQUE `None`: (name)
- `ck_academic_year_dates`: `end_date > start_date`
- `ck_academic_year_months`: `months_count = 10`

**Indexes:**

- `uq_one_active_academic_year`(is_active) UNIQUE WHERE is_active = 1

---

### `fee_plan_families`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `family_id` | `INTEGER` | PK | NOT NULL | — |
| `family_code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `family_name` | `VARCHAR(100)` | — | NOT NULL | — |
| `is_active` | `BOOLEAN` | — | NOT NULL | True |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**CHECK / UNIQUE:**

- UNIQUE `None`: (family_code)

---

### `fee_plans`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `family_id` | `INTEGER` | FK | NULL | — |
| `version_no` | `INTEGER` | — | NOT NULL | 1 |
| `effective_from` | `DATE` | — | NULL | — |
| `effective_to` | `DATE` | — | NULL | — |
| `approved_by` | `VARCHAR(100)` | — | NULL | — |
| `academic_year_id` | `INTEGER` | FK | NOT NULL | — |
| `name` | `VARCHAR(100)` | — | NOT NULL | — |
| `grade_or_program` | `VARCHAR(80)` | — | NULL | — |
| `currency_code` | `VARCHAR(3)` | — | NOT NULL | AFN |
| `is_active` | `BOOLEAN` | — | NOT NULL | True |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**Foreign Keys:**

- `family_id → fee_plan_families.family_id (ON DELETE RESTRICT, ON UPDATE —)`
- `academic_year_id → academic_years.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_fee_plan_effective_dates`: `effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from`
- `ck_fee_plan_version_no`: `version_no >= 1`
- UNIQUE `uq_fee_plan_family_version`: (family_id,version_no)

---

### `fee_components`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `fee_plan_id` | `INTEGER` | FK | NOT NULL | — |
| `name` | `VARCHAR(80)` | — | NOT NULL | — |
| `amount` | `NUMERIC(12, 2)` | — | NOT NULL | — |
| `billing_frequency` | `VARCHAR(20)` | — | NOT NULL | MONTHLY |
| `is_required` | `BOOLEAN` | — | NOT NULL | True |
| `is_active` | `BOOLEAN` | — | NOT NULL | True |

**Foreign Keys:**

- `fee_plan_id → fee_plans.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_fee_component_amount`: `amount >= 0 AND amount <= 9999999999.99`
- `ck_fee_component_frequency`: `billing_frequency IN ('MONTHLY','ONE_TIME')`

**Indexes:**

- `ix_fee_components_plan`(fee_plan_id)

---

### `student_fee_assignments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NOT NULL | — |
| `enrollment_id` | `INTEGER` | FK | NULL | — |
| `fee_plan_id` | `INTEGER` | FK | NOT NULL | — |
| `academic_year_id` | `INTEGER` | FK | NOT NULL | — |
| `monthly_amount_override` | `NUMERIC(12, 2)` | — | NULL | — |
| `start_month` | `INTEGER` | — | NOT NULL | — |
| `end_month` | `INTEGER` | — | NOT NULL | 10 |
| `assigned_at` | `DATETIME` | — | NOT NULL | — |
| `billing_start_date` | `DATE` | — | NULL | — |
| `billing_end_date` | `DATE` | — | NULL | — |
| `is_active` | `BOOLEAN` | — | NOT NULL | True |

**Foreign Keys:**

- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`
- `academic_year_id → academic_years.id (ON DELETE —, ON UPDATE —)`
- `enrollment_id → student_enrollments.enrollment_id (ON DELETE RESTRICT, ON UPDATE —)`
- `fee_plan_id → fee_plans.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_assignment_end_month`: `end_month BETWEEN 1 AND 12`
- `ck_assignment_month_range`: `end_month >= start_month`
- `ck_assignment_override`: `monthly_amount_override IS NULL OR (monthly_amount_override >= 0 AND monthly_amount_override <= 9999999999.99)`
- `ck_assignment_start_month`: `start_month BETWEEN 1 AND 12`

**Indexes:**

- `uq_active_enrollment_fee_assignment`(enrollment_id,academic_year_id) UNIQUE WHERE is_active = 1 AND enrollment_id IS NOT NULL
- `ix_fee_assignment_enrollment`(enrollment_id)
- `uq_active_legacy_fee_assignment`(student_id,academic_year_id) UNIQUE WHERE is_active = 1 AND enrollment_id IS NULL

---

### `monthly_fee_charges`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `student_fee_assignment_id` | `INTEGER` | FK | NOT NULL | — |
| `fee_component_id` | `INTEGER` | FK | NOT NULL | — |
| `academic_year_id` | `INTEGER` | FK | NOT NULL | — |
| `billing_year` | `INTEGER` | — | NOT NULL | — |
| `billing_month` | `INTEGER` | — | NOT NULL | — |
| `due_date` | `DATE` | — | NOT NULL | — |
| `amount_due` | `NUMERIC(12, 2)` | — | NOT NULL | — |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**Foreign Keys:**

- `academic_year_id → academic_years.id (ON DELETE —, ON UPDATE —)`
- `student_fee_assignment_id → student_fee_assignments.id (ON DELETE —, ON UPDATE —)`
- `fee_component_id → fee_components.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_charge_month`: `billing_month BETWEEN 1 AND 12`
- UNIQUE `uq_fee_charge_month`: (student_fee_assignment_id,fee_component_id,billing_year,billing_month)
- `ck_charge_amount`: `amount_due >= 0 AND amount_due <= 9999999999.99`

**Indexes:**

- `ix_charges_assignment`(student_fee_assignment_id)
- `ix_charges_year_month`(academic_year_id,billing_year,billing_month)

---

### `payments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `receipt_no` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `student_id` | `INTEGER` | FK | NOT NULL | — |
| `paid_at` | `DATETIME` | — | NOT NULL | — |
| `amount_received` | `NUMERIC(12, 2)` | — | NOT NULL | — |
| `payment_method` | `VARCHAR(20)` | — | NOT NULL | — |
| `reference_no` | `VARCHAR(80)` | — | NULL | — |
| `received_by` | `VARCHAR(80)` | — | NULL | — |
| `notes` | `TEXT` | — | NULL | — |
| `is_void` | `BOOLEAN` | — | NOT NULL | False |

**Foreign Keys:**

- `student_id → students.student_id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- UNIQUE `None`: (receipt_no)
- `ck_payment_amount`: `amount_received > 0 AND amount_received <= 9999999999.99`
- `ck_payment_method`: `payment_method IN ('CASH','BANK','MOBILE','OTHER')`

**Indexes:**

- `ix_payments_student_paid_at`(student_id,paid_at)

---

### `payment_allocations`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `payment_id` | `INTEGER` | FK | NOT NULL | — |
| `monthly_fee_charge_id` | `INTEGER` | FK | NOT NULL | — |
| `allocated_amount` | `NUMERIC(12, 2)` | — | NOT NULL | — |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**Foreign Keys:**

- `monthly_fee_charge_id → monthly_fee_charges.id (ON DELETE —, ON UPDATE —)`
- `payment_id → payments.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- UNIQUE `uq_payment_charge_allocation`: (payment_id,monthly_fee_charge_id)
- `ck_allocation_amount`: `allocated_amount > 0 AND allocated_amount <= 9999999999.99`

**Indexes:**

- `ix_allocations_charge`(monthly_fee_charge_id)

---

### `fee_adjustments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `id` | `INTEGER` | PK | NOT NULL | — |
| `student_fee_assignment_id` | `INTEGER` | FK | NOT NULL | — |
| `monthly_fee_charge_id` | `INTEGER` | FK | NULL | — |
| `adjustment_type` | `VARCHAR(20)` | — | NOT NULL | — |
| `amount` | `NUMERIC(12, 2)` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `approved_by` | `VARCHAR(80)` | — | NULL | — |
| `created_at` | `DATETIME` | — | NOT NULL | — |

**Foreign Keys:**

- `student_fee_assignment_id → student_fee_assignments.id (ON DELETE —, ON UPDATE —)`
- `monthly_fee_charge_id → monthly_fee_charges.id (ON DELETE —, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_adjustment_amount`: `amount >= 0 AND amount <= 9999999999.99`
- `ck_adjustment_type`: `adjustment_type IN ('DISCOUNT','WAIVER','CORRECTION')`

**Indexes:**

- `ix_adjustments_assignment`(student_fee_assignment_id)

---

### `offering_fee_plans`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `offering_id` | `INTEGER` | PK FK | NOT NULL | — |
| `valid_from` | `VARCHAR(10)` | PK | NOT NULL | — |
| `valid_to` | `VARCHAR(10)` | — | NULL | — |
| `fee_plan_id` | `INTEGER` | FK | NOT NULL | — |
| `approved_by` | `VARCHAR(100)` | — | NOT NULL | — |
| `approved_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `fee_plan_id → fee_plans.id (ON DELETE RESTRICT, ON UPDATE —)`
- `offering_id → class_offerings.class_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- UNIQUE `uq_offering_fee_version_start`: (offering_id,valid_from)
- `ck_offering_fee_dates`: `valid_to IS NULL OR valid_to >= valid_from`

**Indexes:**

- `ix_offering_fee_plan`(fee_plan_id)

---

## F. مالي (Finance — pul INTEGER)

### `financial_periods`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `period_id` | `INTEGER` | PK | NOT NULL | — |
| `period_start` | `VARCHAR(10)` | — | NOT NULL | — |
| `period_end` | `VARCHAR(10)` | — | NOT NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | OPEN |
| `reopen_count` | `INTEGER` | — | NOT NULL | 0 |
| `closed_at` | `VARCHAR` | — | NULL | — |
| `reopened_at` | `VARCHAR` | — | NULL | — |

**CHECK / UNIQUE:**

- `ck_financial_period_status`: `status IN ('OPEN','REVIEW','CLOSED')`
- UNIQUE `uq_financial_period_dates`: (period_start,period_end)
- `ck_financial_period_reopen_count`: `reopen_count >= 0`
- `ck_financial_period_dates`: `period_end >= period_start`

---

### `financial_closes`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `close_id` | `INTEGER` | PK | NOT NULL | — |
| `period_id` | `INTEGER` | FK | NOT NULL | — |
| `admin_id` | `INTEGER` | FK | NOT NULL | — |
| `closed_at` | `VARCHAR` | — | NOT NULL | — |
| `fee_income_minor` | `INTEGER` | — | NOT NULL | — |
| `refunds_minor` | `INTEGER` | — | NOT NULL | — |
| `other_income_minor` | `INTEGER` | — | NOT NULL | — |
| `expenses_minor` | `INTEGER` | — | NOT NULL | — |
| `salary_minor` | `INTEGER` | — | NOT NULL | — |
| `receivable_minor` | `INTEGER` | — | NOT NULL | — |
| `payable_minor` | `INTEGER` | — | NOT NULL | — |
| `cash_minor` | `INTEGER` | — | NOT NULL | — |
| `bank_minor` | `INTEGER` | — | NOT NULL | — |
| `profit_loss_minor` | `INTEGER` | — | NOT NULL | — |
| `source_hash` | `VARCHAR(64)` | — | NOT NULL | — |
| `notes` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`
- `period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- UNIQUE `uq_financial_close_period`: (period_id)

---

### `financial_close_snapshots`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `snapshot_id` | `INTEGER` | PK | NOT NULL | — |
| `period_id` | `INTEGER` | FK | NOT NULL | — |
| `generation` | `INTEGER` | — | NOT NULL | 1 |
| `admin_id` | `INTEGER` | FK | NOT NULL | — |
| `closed_at` | `VARCHAR` | — | NOT NULL | — |
| `fee_income_minor` | `INTEGER` | — | NOT NULL | — |
| `refunds_minor` | `INTEGER` | — | NOT NULL | — |
| `other_income_minor` | `INTEGER` | — | NOT NULL | — |
| `expenses_minor` | `INTEGER` | — | NOT NULL | — |
| `salary_minor` | `INTEGER` | — | NOT NULL | — |
| `receivable_minor` | `INTEGER` | — | NOT NULL | — |
| `payable_minor` | `INTEGER` | — | NOT NULL | — |
| `cash_minor` | `INTEGER` | — | NOT NULL | — |
| `bank_minor` | `INTEGER` | — | NOT NULL | — |
| `profit_loss_minor` | `INTEGER` | — | NOT NULL | — |
| `source_hash` | `VARCHAR(64)` | — | NOT NULL | — |
| `notes` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`
- `admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_close_snapshot_generation`: `generation >= 1`
- UNIQUE `uq_close_snapshot_period_generation`: (period_id,generation)

**Indexes:**

- `ix_close_snapshots_period`(period_id,closed_at)

---

### `financial_period_reopens`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `reopen_id` | `INTEGER` | PK | NOT NULL | — |
| `period_id` | `INTEGER` | FK | NOT NULL | — |
| `admin_id` | `INTEGER` | FK | NOT NULL | — |
| `generation` | `INTEGER` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `reopened_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`
- `admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_period_reopen_reason`: `length(trim(reason)) > 0`
- UNIQUE `uq_period_reopen_generation`: (period_id,generation)
- `ck_period_reopen_generation`: `generation >= 1`

**Indexes:**

- `ix_period_reopens_period`(period_id,reopened_at)

---

### `financial_corrections`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `correction_id` | `INTEGER` | PK | NOT NULL | — |
| `correction_type` | `VARCHAR(12)` | — | NOT NULL | — |
| `target_type` | `VARCHAR(30)` | — | NOT NULL | — |
| `target_id` | `INTEGER` | — | NOT NULL | — |
| `ledger` | `VARCHAR(20)` | — | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `closed_period_id` | `INTEGER` | FK | NOT NULL | — |
| `posting_period_id` | `INTEGER` | FK | NOT NULL | — |
| `posted_on` | `VARCHAR(10)` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `approved_by` | `VARCHAR(120)` | — | NOT NULL | — |
| `admin_id` | `INTEGER` | FK | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `reversal_of_correction_id` | `INTEGER` | FK | NULL | — |
| `notes` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `closed_period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`
- `posting_period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`
- `admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`
- `reversal_of_correction_id → financial_corrections.correction_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_correction_adjustment_shape`: `(correction_type='ADJUSTMENT' AND reversal_of_correction_id IS NULL) OR (correction_type='REVERSAL')`
- `ck_correction_approved_by`: `length(trim(approved_by)) > 0`
- `ck_correction_ledger`: `ledger IN ('FEE_INCOME','REFUNDS','OTHER_INCOME','EXPENSES','SALARY','RECEIVABLE')`
- `ck_correction_amount_nonzero`: `amount_minor <> 0`
- `ck_correction_target_type`: `target_type IN ('PAYMENT','MONTHLY_FEE_CHARGE','FEE_ADJUSTMENT','REFUND','EXPENSE','OTHER_INCOME','TEACHER_SALARY')`
- `ck_correction_type`: `correction_type IN ('ADJUSTMENT','REVERSAL')`
- `ck_correction_reason`: `length(trim(reason)) > 0`

**Indexes:**

- `uq_financial_reversal_correction`(reversal_of_correction_id) UNIQUE WHERE reversal_of_correction_id IS NOT NULL
- `ix_corrections_target`(target_type,target_id)
- `ix_corrections_period`(posting_period_id,posted_on)
- `uq_financial_reversal_target`(target_type,target_id) UNIQUE WHERE correction_type='REVERSAL' AND reversal_of_correction_id IS NULL

---

### `financial_accounts`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `account_id` | `INTEGER` | PK | NOT NULL | — |
| `account_name` | `VARCHAR(100)` | UNIQUE | NOT NULL | — |
| `account_type` | `VARCHAR(10)` | — | NOT NULL | — |
| `currency_code` | `VARCHAR(3)` | — | NOT NULL | AFN |
| `opening_balance_minor` | `INTEGER` | — | NOT NULL | 0 |
| `opening_date` | `VARCHAR(10)` | — | NOT NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- `ck_financial_account_type`: `account_type IN ('CASH','BANK')`
- `ck_account_opening_balance`: `opening_balance_minor >= 0`
- `ck_financial_account_active`: `is_active IN (0,1)`
- UNIQUE `None`: (account_name)

---

### `cash_movements`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `movement_id` | `INTEGER` | PK | NOT NULL | — |
| `account_id` | `INTEGER` | FK | NOT NULL | — |
| `occurred_at` | `VARCHAR` | — | NOT NULL | — |
| `direction` | `VARCHAR(3)` | — | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `source_type` | `VARCHAR(40)` | — | NOT NULL | — |
| `source_id` | `VARCHAR(60)` | — | NOT NULL | — |
| `transfer_group_id` | `VARCHAR(40)` | — | NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | CONFIRMED |
| `reason` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `account_id → financial_accounts.account_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- UNIQUE `uq_cash_movement_source_leg`: (source_type,source_id,account_id)
- `ck_cash_movement_amount`: `amount_minor > 0`
- `ck_cash_movement_direction`: `direction IN ('IN','OUT')`
- `ck_cash_movement_status`: `status IN ('CONFIRMED','VOID')`

**Indexes:**

- `ix_cash_movement_account_date`(account_id,occurred_at)

---

### `expense_categories`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `category_id` | `INTEGER` | PK | NOT NULL | — |
| `code` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `name` | `VARCHAR(100)` | UNIQUE | NOT NULL | — |
| `is_active` | `INTEGER` | — | NOT NULL | 1 |

**CHECK / UNIQUE:**

- UNIQUE `None`: (code)
- `ck_expense_category_active`: `is_active IN (0,1)`
- UNIQUE `None`: (name)

---

### `expenses`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `expense_id` | `INTEGER` | PK | NOT NULL | — |
| `category_id` | `INTEGER` | FK | NOT NULL | — |
| `incurred_on` | `VARCHAR(10)` | — | NOT NULL | — |
| `description` | `TEXT` | — | NOT NULL | — |
| `recipient_name` | `VARCHAR(160)` | — | NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `course_id` | `INTEGER` | FK | NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | DRAFT |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `approved_by_admin_id` | `INTEGER` | FK | NULL | — |
| `reason` | `TEXT` | — | NULL | — |

**Foreign Keys:**

- `course_id → courses.course_id (ON DELETE RESTRICT, ON UPDATE —)`
- `category_id → expense_categories.category_id (ON DELETE RESTRICT, ON UPDATE —)`
- `approved_by_admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_expense_status`: `status IN ('DRAFT','APPROVED','VOID')`
- `ck_expense_amount`: `amount_minor > 0`

**Indexes:**

- `ix_expenses_date_status`(incurred_on,status)

---

### `other_income`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `income_id` | `INTEGER` | PK | NOT NULL | — |
| `category` | `VARCHAR(100)` | — | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `received_at` | `VARCHAR` | — | NOT NULL | — |
| `account_id` | `INTEGER` | FK | NULL | — |
| `description` | `TEXT` | — | NULL | — |
| `status` | `VARCHAR(12)` | — | NOT NULL | PENDING |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `account_id → financial_accounts.account_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_other_income_amount`: `amount_minor > 0`
- `ck_other_income_status`: `status IN ('PENDING','CONFIRMED','VOID')`

**Indexes:**

- `ix_other_income_date_status`(received_at,status)

---

### `fee_refunds`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `refund_id` | `INTEGER` | PK | NOT NULL | — |
| `payment_id` | `INTEGER` | FK | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `status` | `VARCHAR(12)` | — | NOT NULL | PENDING |
| `approved_by_admin_id` | `INTEGER` | FK | NULL | — |
| `approved_at` | `VARCHAR` | — | NULL | — |
| `paid_at` | `VARCHAR` | — | NULL | — |
| `account_id` | `INTEGER` | FK | NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `account_id → financial_accounts.account_id (ON DELETE RESTRICT, ON UPDATE —)`
- `payment_id → payments.id (ON DELETE RESTRICT, ON UPDATE —)`
- `approved_by_admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_refund_amount`: `amount_minor > 0`
- `ck_refund_status`: `status IN ('PENDING','APPROVED','REJECTED','PAID','VOID')`

**Indexes:**

- `ix_refunds_payment_status`(payment_id,status)

---

### `refund_allocations`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `refund_allocation_id` | `INTEGER` | PK | NOT NULL | — |
| `refund_id` | `INTEGER` | FK | NOT NULL | — |
| `payment_allocation_id` | `INTEGER` | FK | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |

**Foreign Keys:**

- `refund_id → fee_refunds.refund_id (ON DELETE RESTRICT, ON UPDATE —)`
- `payment_allocation_id → payment_allocations.id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_refund_allocation_amount`: `amount_minor > 0`
- UNIQUE `uq_refund_allocation_pair`: (refund_id,payment_allocation_id)

---

## G. معاش (Payroll — pul + bps)

### `teacher_salaries`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `salary_id` | `INTEGER` | PK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `period_id` | `INTEGER` | FK | NOT NULL | — |
| `commission_basis_points` | `INTEGER` | — | NOT NULL | — |
| `gross_commission_minor` | `INTEGER` | — | NOT NULL | — |
| `fine_minor` | `INTEGER` | — | NOT NULL | 0 |
| `adjustment_minor` | `INTEGER` | — | NOT NULL | 0 |
| `net_salary_minor` | `INTEGER` | — | NOT NULL | — |
| `status` | `VARCHAR(16)` | — | NOT NULL | DRAFT |
| `calculated_at` | `VARCHAR` | — | NOT NULL | — |
| `approved_by_admin_id` | `INTEGER` | FK | NULL | — |
| `approved_at` | `VARCHAR` | — | NULL | — |
| `void_reason` | `TEXT` | — | NULL | — |
| `voided_at` | `VARCHAR` | — | NULL | — |
| `voided_by` | `VARCHAR(120)` | — | NULL | — |

**Foreign Keys:**

- `approved_by_admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`
- `period_id → financial_periods.period_id (ON DELETE RESTRICT, ON UPDATE —)`
- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_salary_rate`: `commission_basis_points BETWEEN 0 AND 10000`
- `ck_salary_amounts`: `gross_commission_minor >= 0 AND fine_minor >= 0 AND net_salary_minor >= 0`
- UNIQUE `uq_salary_teacher_period`: (teacher_id,period_id)
- `ck_salary_status`: `status IN ('DRAFT','APPROVED','PARTIALLY_PAID','PAID','VOID')`

**Indexes:**

- `ix_salary_period_status`(period_id,status)

---

### `teacher_salary_lines`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `line_id` | `INTEGER` | PK | NOT NULL | — |
| `salary_id` | `INTEGER` | FK | NOT NULL | — |
| `teacher_id` | `INTEGER` | FK | NOT NULL | — |
| `line_type` | `VARCHAR(20)` | — | NOT NULL | — |
| `offering_id` | `INTEGER` | FK | NULL | — |
| `enrollment_id` | `INTEGER` | FK | NULL | — |
| `payment_id` | `INTEGER` | FK | NOT NULL | — |
| `payment_receipt_no` | `VARCHAR(40)` | — | NOT NULL | — |
| `payment_allocation_id` | `INTEGER` | FK | NOT NULL | — |
| `refund_id` | `INTEGER` | FK | NULL | — |
| `refund_allocation_id` | `INTEGER` | FK | NULL | — |
| `monthly_fee_charge_id` | `INTEGER` | FK | NOT NULL | — |
| `teacher_assignment_id` | `INTEGER` | FK | NULL | — |
| `transaction_at` | `VARCHAR` | — | NOT NULL | — |
| `commission_base_minor` | `INTEGER` | — | NOT NULL | — |
| `rate_bps` | `INTEGER` | — | NOT NULL | — |
| `commission_minor` | `INTEGER` | — | NOT NULL | — |
| `created_at` | `VARCHAR` | — | NOT NULL | — |

**Foreign Keys:**

- `payment_allocation_id → payment_allocations.id (ON DELETE RESTRICT, ON UPDATE —)`
- `offering_id → class_offerings.class_id (ON DELETE RESTRICT, ON UPDATE —)`
- `refund_allocation_id → refund_allocations.refund_allocation_id (ON DELETE RESTRICT, ON UPDATE —)`
- `refund_id → fee_refunds.refund_id (ON DELETE RESTRICT, ON UPDATE —)`
- `monthly_fee_charge_id → monthly_fee_charges.id (ON DELETE RESTRICT, ON UPDATE —)`
- `enrollment_id → student_enrollments.enrollment_id (ON DELETE RESTRICT, ON UPDATE —)`
- `teacher_id → teachers.teacher_id (ON DELETE RESTRICT, ON UPDATE —)`
- `teacher_assignment_id → offering_teacher_assignments.assignment_id (ON DELETE RESTRICT, ON UPDATE —)`
- `payment_id → payments.id (ON DELETE RESTRICT, ON UPDATE —)`
- `salary_id → teacher_salaries.salary_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_salary_line_refund_shape`: `(line_type='FEE_RECEIVED' AND refund_allocation_id IS NULL) OR (line_type='REFUND_ADJUSTMENT' AND refund_allocation_id IS NOT NULL)`
- `ck_salary_line_type`: `line_type IN ('FEE_RECEIVED','REFUND_ADJUSTMENT')`
- `ck_salary_line_rate`: `rate_bps BETWEEN 0 AND 10000`
- `ck_salary_line_base`: `commission_base_minor >= 0`

**Indexes:**

- `ix_salary_lines_salary`(salary_id)
- `uq_salary_line_refund_allocation`(salary_id,refund_allocation_id) UNIQUE WHERE refund_allocation_id IS NOT NULL
- `ix_salary_lines_teacher`(teacher_id)
- `uq_salary_line_payment_allocation`(salary_id,payment_id,payment_allocation_id) UNIQUE WHERE refund_allocation_id IS NULL

---

### `teacher_salary_adjustments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `adjustment_id` | `INTEGER` | PK | NOT NULL | — |
| `salary_id` | `INTEGER` | FK | NOT NULL | — |
| `adjustment_type` | `VARCHAR(20)` | — | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `reason` | `TEXT` | — | NOT NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | PENDING |
| `requested_at` | `VARCHAR` | — | NOT NULL | — |
| `requested_by` | `VARCHAR(120)` | — | NULL | — |
| `approved_by_admin_id` | `INTEGER` | FK | NULL | — |
| `approved_at` | `VARCHAR` | — | NULL | — |

**Foreign Keys:**

- `salary_id → teacher_salaries.salary_id (ON DELETE RESTRICT, ON UPDATE —)`
- `approved_by_admin_id → administrator_accounts.admin_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_salary_adjustment_amount`: `amount_minor <> 0`
- `ck_salary_adjustment_type`: `adjustment_type IN ('BONUS','DEDUCTION','CORRECTION','REVERSAL')`
- `ck_salary_adjustment_reason`: `length(trim(reason)) > 0`
- `ck_salary_adjustment_status`: `status IN ('PENDING','APPROVED','REJECTED')`

**Indexes:**

- `ix_salary_adjustments_salary`(salary_id)

---

### `salary_payments`

| Attribute | Type | Key | NULL | Default |
|-----------|------|-----|------|---------|
| `salary_payment_id` | `INTEGER` | PK | NOT NULL | — |
| `salary_id` | `INTEGER` | FK | NOT NULL | — |
| `account_id` | `INTEGER` | FK | NOT NULL | — |
| `receipt_no` | `VARCHAR(40)` | UNIQUE | NOT NULL | — |
| `amount_minor` | `INTEGER` | — | NOT NULL | — |
| `paid_at` | `VARCHAR` | — | NOT NULL | — |
| `payment_method` | `VARCHAR(20)` | — | NOT NULL | — |
| `status` | `VARCHAR(10)` | — | NOT NULL | CONFIRMED |
| `created_at` | `VARCHAR` | — | NOT NULL | — |
| `void_reason` | `TEXT` | — | NULL | — |
| `voided_at` | `VARCHAR` | — | NULL | — |
| `voided_by` | `VARCHAR(120)` | — | NULL | — |

**Foreign Keys:**

- `salary_id → teacher_salaries.salary_id (ON DELETE RESTRICT, ON UPDATE —)`
- `account_id → financial_accounts.account_id (ON DELETE RESTRICT, ON UPDATE —)`

**CHECK / UNIQUE:**

- `ck_salary_payment_status`: `status IN ('CONFIRMED','VOID')`
- `ck_salary_payment_amount`: `amount_minor > 0`
- UNIQUE `None`: (receipt_no)

**Indexes:**

- `ix_salary_payment_salary`(salary_id)

---

## ضمیمه: د وړاندیز شوي ۲۶ Entities له واقعي جدولونو سره پرتله

| وړاندیز شوی | واقعي جدول | حالت |
|--------------|-------------|------|
| STUDENT | `students` | ✅ شته — `last_name/email/province/district/notes` اضافه؛ `date_of_birth/admission_date` TEXT |
| GUARDIAN | `guardians` | ✅ شته — `phone_primary NOT NULL`، `occupation`؛ `father_name/relationship_type` نشته (relationship په junction کې) |
| STUDENT_GUARDIAN | `student_guardians` | ✅ شته — composite PK، نه surrogate؛ `receives_notifications` نشته |
| STUDENT_PHOTO | `student_photos` | ✅ شته — `photo_path TEXT`، نه `file_path` |
| TEACHER | `teachers` | ✅ شته — ډېر پراخ (migration 9: 11 اضافه فیلډونه)؛ `photo_path` نشته |
| TEACHING_ASSIGNMENT | `offering_teacher_assignments` + `teacher_assignments` | ⚠️ دوه جدولونه — offering-level + enrollment-level legacy |
| COURSE | `courses` | ✅ شته — `program_id NOT NULL`، `course_code UNIQUE`، `duration_value/unit` |
| COURSE_OFFERING | `class_offerings` | ✅ شته — `course+level+shift+term` ټول NOT NULL؛ `fee_amount` نشته (د `offering_fee_plans` له لارې) |
| ENROLLMENT | `student_enrollments` | ✅ شته — `program_id NOT NULL` + `class_id NULL`؛ `agreed_fee/discount` نشته |
| FEE_INVOICE | — | ❌ نشته — پر ځای `student_fee_assignments` + `monthly_fee_charges` |
| INVOICE_LINE | — | ❌ نشته — پر ځای `fee_components` + `monthly_fee_charges` |
| PAYMENT | `payments` | ✅ شته — `receipt_no UNIQUE`، `amount_received Numeric`، `is_void` (نه status) |
| PAYMENT_ALLOCATION | `payment_allocations` | ✅ شته — `monthly_fee_charge_id`، نه `invoice_id` |
| ATTENDANCE_SESSION | `offering_schedules` | ❌ نشته — weekly recurring schedule، نه per-date session |
| ATTENDANCE_RECORD | `student_attendance` | ✅ شته — `enrollment_id+attendance_date UNIQUE`، نه `session_id` |
| EXAM / EXAM_RESULT | — | ❌ design-only |
| CERTIFICATE | — | ❌ design-only |
| TEACHER_SALARY_LINE | `teacher_salary_lines` | ✅ شته — ډېر پراخ (pul + bps + ټول trace FKs) |
| SALARY_RUN | `teacher_salaries` | ✅ شته — per-teacher-per-period + `salary_payments` + `teacher_salary_adjustments` |
| FINANCIAL_PERIOD | `financial_periods` | ✅ شته — `period_start/end`، نه `period_name` |
| FINANCIAL_TRANSACTION | — | ❌ نشته — وېشلی: `expenses/other_income/cash_movements/fee_refunds` |
| PERIOD_CLOSING | `financial_closes` + `financial_close_snapshots` + `financial_period_reopens` + `financial_corrections` | ✅ شته — څلور جدولونه، نه یو |
| ADMIN_USER | `administrator_accounts` | ✅ شته — singleton `admin_id=1`، PBKDF2 |
| AUDIT_LOG | `student_audit_logs` | ⚠️ شته خو student-only؛ generic audit design-only |
| BACKUP_RECORD | — | ❌ نشته — ZIP فایل، بې‌جدوله |
