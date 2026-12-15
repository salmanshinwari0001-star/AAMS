# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Transactional Program, Course, Offering, Schedule and Enrollment services."""
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import (
    AcademicTerm,
    ClassOffering,
    Classroom,
    Course,
    Level,
    OfferingFeePlan,
    OfferingSchedule,
    OfferingTeacherAssignment,
    ProgramCategory,
    Shift,
    Teacher,
)
from app.database import SessionLocal
from app.fee_models import AcademicYear, FeePlan, StudentFeeAssignment
from app.models import AuditLog, Enrollment, Program, Student


class CourseManagementError(ValueError): pass

def _now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def _date(value,label):
    try:return date.fromisoformat(value)
    except (TypeError,ValueError) as exc:raise CourseManagementError(f"{label} must use YYYY-MM-DD.") from exc
def _dates_overlap(a,b,c,d):return (b is None or c<=b) and (d is None or a<=d)
def _times_overlap(a,b,c,d):return a<d and c<b
def _audit(db,action,entity,record_id,actor=None,detail=None):
    db.add(AuditLog(student_id=None,action=action,changed_fields=detail or entity,action_date=_now(),actor=actor or "Administrator"))
def _save(db,row,message):
    db.add(row)
    try:db.flush()
    except IntegrityError as exc:raise CourseManagementError(message) from exc
    return row

def create_program_category(code,name):
    code,name=(code or "").strip().upper(),(name or "").strip()
    if not code or not name:raise CourseManagementError("Category code and name are required.")
    with SessionLocal.begin() as db:return _save(db,ProgramCategory(code=code,name=name,is_active=1),"Category already exists.").category_id

def create_program(code,name,category_id=None,description=None):
    code,name=(code or "").strip().upper(),(name or "").strip()
    if not code or not name:raise CourseManagementError("Program code and name are required.")
    with SessionLocal.begin() as db:
        row=_save(db,Program(program_code=code,program_name=name,category_id=category_id,description=(description or "").strip() or None,is_active=1),"Program code already exists.")
        _audit(db,"CREATE_PROGRAM","programs",row.program_id,detail=f"{code}:{name}");return row.program_id

def deactivate_program(program_id,actor=None):
    with SessionLocal.begin() as db:
        row=db.get(Program,program_id)
        if not row:raise CourseManagementError("Program not found.")
        row.is_active=0;_audit(db,"DEACTIVATE_PROGRAM","programs",program_id,actor)

def create_course(program_id,code,name,duration_value=None,duration_unit=None,description=None,learning_objectives=None):
    code,name=(code or "").strip().upper(),(name or "").strip();unit=(duration_unit or "").strip().upper() or None
    if not code or not name:raise CourseManagementError("Course code and name are required.")
    if (duration_value is None)!=(unit is None) or (duration_value is not None and (int(duration_value)<=0 or unit not in {"DAY","WEEK","MONTH"})):raise CourseManagementError("Provide a positive duration in DAY, WEEK or MONTH, or leave it blank.")
    with SessionLocal.begin() as db:
        parent=db.get(Program,program_id)
        if not parent or not parent.is_active:raise CourseManagementError("Choose an active Program.")
        row=_save(db,Course(program_id=program_id,course_code=code,course_name=name,duration_months=int(duration_value) if unit=="MONTH" else None,duration_value=duration_value,duration_unit=unit,description=(description or "").strip() or None,learning_objectives=(learning_objectives or "").strip() or None,is_active=1),"Course code or Program/name is already used.")
        _audit(db,"CREATE_COURSE","courses",row.course_id);return row.course_id

def create_level(course_id,name,sequence_no):
    name=(name or "").strip()
    if not name or int(sequence_no)<1:raise CourseManagementError("Level name and positive order are required.")
    with SessionLocal.begin() as db:
        parent=db.get(Course,course_id)
        if not parent or not parent.is_active:raise CourseManagementError("Active Course not found.")
        return _save(db,Level(course_id=course_id,level_name=name,sequence_no=int(sequence_no),is_active=1),"Level name/order already exists.").level_id

def create_shift(name):
    name=(name or "").strip()
    if not name:raise CourseManagementError("Shift name is required.")
    with SessionLocal.begin() as db:return _save(db,Shift(shift_name=name,is_active=1),"Shift already exists.").shift_id

def create_term(name,start_date,end_date):
    start,end=_date(start_date,"Term start"),_date(end_date,"Term end");name=(name or "").strip()
    if not name or end<start:raise CourseManagementError("Term name and valid date range are required.")
    with SessionLocal.begin() as db:return _save(db,AcademicTerm(term_name=name,start_date=start.isoformat(),end_date=end.isoformat(),is_active=1),"Term name already exists.").term_id

def create_classroom(code,name,capacity=None,location=None):
    code,name=(code or "").strip().upper(),(name or "").strip()
    if not code or not name or (capacity is not None and int(capacity)<=0):raise CourseManagementError("Room code/name and positive optional capacity are required.")
    with SessionLocal.begin() as db:return _save(db,Classroom(room_code=code,room_name=name,capacity=capacity,location=(location or "").strip() or None,is_active=1),"Room code/name already exists.").room_id

def create_offering(course_id,level_id,shift_id,term_id,class_code,section_name,batch_name,start_date,end_date,capacity=None):
    start,end=_date(start_date,"Offering start"),_date(end_date,"Offering end");code,section=(class_code or "").strip().upper(),(section_name or "").strip()
    if end<start or not code or not section or (capacity is not None and int(capacity)<=0):raise CourseManagementError("Valid date range, code, section and positive optional capacity are required.")
    with SessionLocal.begin() as db:
        course,level=db.get(Course,course_id),db.get(Level,level_id)
        if not course or not course.is_active or not level or level.course_id!=course_id or not level.is_active:raise CourseManagementError("Choose an active Level belonging to this Course.")
        if not db.get(Shift,shift_id) or not db.get(AcademicTerm,term_id):raise CourseManagementError("Valid Shift and Academic Term are required.")
        row=_save(db,ClassOffering(course_id=course_id,level_id=level_id,shift_id=shift_id,term_id=term_id,class_code=code,section_name=section,batch_name=(batch_name or "").strip() or None,start_date=start.isoformat(),end_date=end.isoformat(),capacity=capacity,is_active=1),"Offering code already exists.")
        _audit(db,"CREATE_OFFERING","class_offerings",row.class_id);return row.class_id

def add_schedule(offering_id,weekday,start_time,end_time,valid_from,valid_to=None,room_id=None,timezone_name="Asia/Kabul"):
    try:start,end=time.fromisoformat(start_time),time.fromisoformat(end_time)
    except (TypeError,ValueError) as exc:raise CourseManagementError("Schedule times must use HH:MM.") from exc
    begin,finish=_date(valid_from,"Schedule start"),_date(valid_to,"Schedule end") if valid_to else None
    if start>=end or finish and finish<begin or int(weekday) not in range(7):raise CourseManagementError("Invalid weekday, time or validity range.")
    if timezone_name!="Asia/Kabul":raise CourseManagementError("Timezone is fixed to Asia/Kabul in this release.")
    with SessionLocal.begin() as db:
        offering=db.get(ClassOffering,offering_id);room=db.get(Classroom,room_id) if room_id else None
        if not offering or not offering.is_active or room_id and (not room or not room.is_active):raise CourseManagementError("Active Offering and optional active Room are required.")
        if room and offering.capacity and room.capacity and offering.capacity>room.capacity:raise CourseManagementError("Offering capacity cannot exceed Room capacity.")
        current=db.scalars(select(OfferingSchedule).where(OfferingSchedule.weekday==int(weekday),OfferingSchedule.status=="Active")).all()
        for old in current:
            dates=_dates_overlap(begin.isoformat(),finish.isoformat() if finish else None,old.valid_from,old.valid_to)
            times=_times_overlap(start.strftime("%H:%M"),end.strftime("%H:%M"),old.start_time,old.end_time)
            if dates and times and old.offering_id==offering_id:raise CourseManagementError("This Offering already has overlapping schedule rows.")
            if dates and times and room_id and old.room_id==room_id:raise CourseManagementError("Room schedule conflicts with another Offering.")
            if dates and times and old.offering_id!=offering_id:
                a=db.scalars(select(OfferingTeacherAssignment.teacher_id).where(OfferingTeacherAssignment.offering_id==offering_id,OfferingTeacherAssignment.status=="Active")).all()
                b=db.scalars(select(OfferingTeacherAssignment.teacher_id).where(OfferingTeacherAssignment.offering_id==old.offering_id,OfferingTeacherAssignment.status=="Active")).all()
                if set(a).intersection(b):raise CourseManagementError("An assigned Teacher has a conflicting schedule.")
        version=(db.scalar(select(func.max(OfferingSchedule.version_no)).where(OfferingSchedule.offering_id==offering_id)) or 0)+1
        row=OfferingSchedule(offering_id=offering_id,weekday=int(weekday),start_time=start.strftime("%H:%M"),end_time=end.strftime("%H:%M"),valid_from=begin.isoformat(),valid_to=finish.isoformat() if finish else None,room_id=room_id,timezone=timezone_name,status="Active",version_no=version)
        db.add(row);db.flush();_audit(db,"ADD_OFFERING_SCHEDULE","offering_schedules",row.schedule_id);return row.schedule_id

def assign_teacher(offering_id,teacher_id,valid_from,valid_to=None,confirmed_by="Administrator"):
    start,end=_date(valid_from,"Assignment start"),_date(valid_to,"Assignment end") if valid_to else None
    if end and end<start:raise CourseManagementError("Assignment end cannot precede start.")
    with SessionLocal.begin() as db:
        offering,teacher=db.get(ClassOffering,offering_id),db.get(Teacher,teacher_id)
        if not offering or not offering.is_active or not teacher or teacher.status!="Active":raise CourseManagementError("Active Offering and active Teacher are required.")
        rows=db.scalars(select(OfferingTeacherAssignment).where(OfferingTeacherAssignment.offering_id==offering_id,OfferingTeacherAssignment.status=="Active")).all()
        if any(_dates_overlap(start.isoformat(),end.isoformat() if end else None,x.valid_from,x.valid_to) for x in rows):raise CourseManagementError("An active Teacher is already assigned for overlapping dates.")
        ours=db.scalars(select(OfferingSchedule).where(OfferingSchedule.offering_id==offering_id,OfferingSchedule.status=="Active")).all()
        other_assignments=db.scalars(select(OfferingTeacherAssignment).where(OfferingTeacherAssignment.teacher_id==teacher_id,OfferingTeacherAssignment.status=="Active")).all()
        for assignment in other_assignments:
            if not _dates_overlap(start.isoformat(),end.isoformat() if end else None,assignment.valid_from,assignment.valid_to):continue
            theirs=db.scalars(select(OfferingSchedule).where(OfferingSchedule.offering_id==assignment.offering_id,OfferingSchedule.status=="Active")).all()
            if any(a.weekday==b.weekday and _dates_overlap(a.valid_from,a.valid_to,b.valid_from,b.valid_to) and _times_overlap(a.start_time,a.end_time,b.start_time,b.end_time) for a in ours for b in theirs):raise CourseManagementError("Teacher has a conflicting schedule in another Offering.")
        row=OfferingTeacherAssignment(offering_id=offering_id,teacher_id=teacher_id,valid_from=start.isoformat(),valid_to=end.isoformat() if end else None,status="Active",confirmed_at=_now(),confirmed_by=(confirmed_by or "").strip())
        db.add(row);db.flush();_audit(db,"CONFIRM_OFFERING_TEACHER","offering_teacher_assignments",row.assignment_id,confirmed_by);return row.assignment_id

def assign_offering_fee_plan(offering_id,fee_plan_id,valid_from,approved_by):
    start=_date(valid_from,"Fee effective date");approved_by=(approved_by or "").strip()
    if start.day!=1 or not approved_by:raise CourseManagementError("Fee version must start on a month boundary and include an approver.")
    with SessionLocal.begin() as db:
        offering,plan=db.get(ClassOffering,offering_id),db.get(FeePlan,fee_plan_id)
        if not offering or not offering.is_active or not plan or not plan.is_active:raise CourseManagementError("Choose an active Offering and fee version.")
        if (plan.effective_from and start<plan.effective_from) or (plan.effective_to and start>plan.effective_to):raise CourseManagementError("Fee version is not effective on this date.")
        versions=db.scalars(select(OfferingFeePlan).where(OfferingFeePlan.offering_id==offering_id).order_by(OfferingFeePlan.valid_from)).all()
        if versions and start.isoformat()<=versions[-1].valid_from:raise CourseManagementError("New fee version must follow the prior version.")
        if versions:versions[-1].valid_to=(start-timedelta(days=1)).isoformat()
        row=OfferingFeePlan(offering_id=offering_id,valid_from=start.isoformat(),valid_to=None,fee_plan_id=fee_plan_id,approved_by=approved_by,approved_at=_now())
        db.add(row);db.flush();_audit(db,"SET_OFFERING_FEE_VERSION","offering_fee_plans",offering_id,approved_by)

def enroll_student_in_offering(student_id,offering_id,start_date,actor=None):
    start=_date(start_date,"Enrollment date")
    with SessionLocal.begin() as db:
        student,offering=db.get(Student,student_id),db.get(ClassOffering,offering_id)
        if not student or student.status!="Active" or not offering or not offering.is_active:raise CourseManagementError("Active Student and Offering are required.")
        if offering.start_date and start.isoformat()<offering.start_date or offering.end_date and start.isoformat()>offering.end_date:raise CourseManagementError("Enrollment date falls outside Offering dates.")
        if db.scalar(select(Enrollment.enrollment_id).where(Enrollment.student_id==student_id,Enrollment.class_id==offering_id,Enrollment.enrollment_status=="Active")):raise CourseManagementError("Student already has an active Enrollment in this Offering.")
        limits=[offering.capacity] if offering.capacity is not None else []
        for schedule in db.scalars(select(OfferingSchedule).where(OfferingSchedule.offering_id==offering_id,OfferingSchedule.status=="Active")):
            room=db.get(Classroom,schedule.room_id) if schedule.room_id else None
            if room and room.capacity:limits.append(room.capacity)
        if limits and (db.scalar(select(func.count()).select_from(Enrollment).where(Enrollment.class_id==offering_id,Enrollment.enrollment_status=="Active")) or 0)>=min(limits):raise CourseManagementError("Offering/Room capacity is full.")
        fee_link=db.scalar(select(OfferingFeePlan).where(OfferingFeePlan.offering_id==offering_id,OfferingFeePlan.valid_from<=start.isoformat(),(OfferingFeePlan.valid_to.is_(None))|(OfferingFeePlan.valid_to>=start.isoformat())))
        if not fee_link:raise CourseManagementError("An effective Offering fee plan is required before enrollment.")
        plan=db.get(FeePlan,fee_link.fee_plan_id);year=db.get(AcademicYear,plan.academic_year_id) if plan else None
        finish=_date(offering.end_date,"Offering end") if offering.end_date else None
        if not plan or not year or start<year.start_date or (finish and finish>year.end_date):raise CourseManagementError("Fee plan Academic Year must cover this Offering.")
        course=db.get(Course,offering.course_id)
        row=Enrollment(student_id=student_id,program_id=course.program_id,class_id=offering_id,start_date=start.isoformat(),end_date=finish.isoformat() if finish else None,enrollment_status="Active",created_at=_now())
        db.add(row);db.flush()
        db.add(StudentFeeAssignment(student_id=student_id,enrollment_id=row.enrollment_id,fee_plan_id=plan.id,academic_year_id=plan.academic_year_id,monthly_amount_override=None,start_month=1,end_month=12,assigned_at=datetime.now().replace(microsecond=0),billing_start_date=start,billing_end_date=finish,is_active=True))
        db.flush();_audit(db,"ENROLL_IN_OFFERING","student_enrollments",row.enrollment_id,actor);return row.enrollment_id

def list_programs(include_inactive=False):
    with SessionLocal() as db:
        q=select(Program)
        if not include_inactive:q=q.where(Program.is_active==1)
        return db.scalars(q.order_by(Program.program_name)).all()
def list_courses(program_id=None,include_inactive=False):
    with SessionLocal() as db:
        q=select(Course)
        if program_id:q=q.where(Course.program_id==program_id)
        if not include_inactive:q=q.where(Course.is_active==1)
        return db.scalars(q.order_by(Course.course_name)).all()
def list_offerings(include_inactive=False):
    with SessionLocal() as db:
        q=select(ClassOffering)
        if not include_inactive:q=q.where(ClassOffering.is_active==1)
        return db.scalars(q.order_by(ClassOffering.start_date.desc())).all()
def list_levels(course_id):
    with SessionLocal() as db:return db.scalars(select(Level).where(Level.course_id==course_id,Level.is_active==1).order_by(Level.sequence_no)).all()
def list_shifts():
    with SessionLocal() as db:return db.scalars(select(Shift).where(Shift.is_active==1).order_by(Shift.shift_name)).all()
def list_terms():
    with SessionLocal() as db:return db.scalars(select(AcademicTerm).where(AcademicTerm.is_active==1).order_by(AcademicTerm.start_date.desc())).all()
def list_teachers():
    with SessionLocal() as db:return db.scalars(select(Teacher).where(Teacher.status=="Active").order_by(Teacher.first_name,Teacher.teacher_code)).all()
def list_categories():
    with SessionLocal() as db:return db.scalars(select(ProgramCategory).where(ProgramCategory.is_active==1).order_by(ProgramCategory.name)).all()
def list_classrooms():
    with SessionLocal() as db:return db.scalars(select(Classroom).where(Classroom.is_active==1).order_by(Classroom.room_name)).all()

def legacy_enrollment_mapping_report():
    with SessionLocal() as db:
        rows=db.execute(select(Enrollment,Student,Program).join(Student,Student.student_id==Enrollment.student_id).join(Program,Program.program_id==Enrollment.program_id).where(Enrollment.class_id.is_(None)).order_by(Enrollment.enrollment_id)).all()
        result=[]
        for enrollment,student,program in rows:
            candidates=db.execute(select(ClassOffering,Course).join(Course,Course.course_id==ClassOffering.course_id).where(Course.program_id==program.program_id)).all()
            possible=[{"offering_id":o.class_id,"course_name":c.course_name,"class_code":o.class_code,"active":bool(o.is_active)} for o,c in candidates if (not o.start_date or enrollment.start_date>=o.start_date) and (not o.end_date or enrollment.start_date<=o.end_date)]
            result.append({"enrollment_id":enrollment.enrollment_id,"student_id":student.student_id,"student_code":student.student_code,"program_id":program.program_id,"program_name":program.program_name,"start_date":enrollment.start_date,"status":enrollment.enrollment_status,"candidate_count":len(possible),"candidates":possible})
        return result

def map_legacy_enrollment(enrollment_id,offering_id,confirmed_by,explicit_confirmation=False):
    if not explicit_confirmation or not (confirmed_by or "").strip():raise CourseManagementError("Explicit administrator confirmation is required.")
    with SessionLocal.begin() as db:
        enrollment,offering=db.get(Enrollment,enrollment_id),db.get(ClassOffering,offering_id)
        if not enrollment or enrollment.class_id is not None or not offering:raise CourseManagementError("Unmapped legacy Enrollment and target Offering are required.")
        course=db.get(Course,offering.course_id)
        if not course or course.program_id!=enrollment.program_id:raise CourseManagementError("Offering belongs to a different Program.")
        if (offering.start_date and enrollment.start_date<offering.start_date) or (offering.end_date and enrollment.start_date>offering.end_date):raise CourseManagementError("Enrollment date is outside Offering dates.")
        enrollment.class_id=offering_id
        _audit(db,"MAP_LEGACY_ENROLLMENT","student_enrollments",enrollment_id,confirmed_by,f"offering={offering_id}; explicit confirmation")
