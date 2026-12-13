"""Guardian and course enrollment workflows for the Student module."""
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models import AuditLog, Enrollment, Guardian, Program, Student, StudentGuardian


class StudentRelationError(ValueError): pass

def _now(): return datetime.now().astimezone().isoformat(timespec="seconds")

def create_guardian(full_name,phone_primary,phone_secondary=None,email=None,occupation=None,address=None):
    full_name=(full_name or "").strip(); phone_primary=(phone_primary or "").strip()
    if not full_name or not phone_primary: raise StudentRelationError("Guardian name and primary phone are required.")
    with SessionLocal.begin() as db:
        g=Guardian(full_name=full_name,phone_primary=phone_primary,phone_secondary=phone_secondary,email=email,occupation=occupation,address=address,created_at=_now())
        db.add(g); db.flush(); return g.guardian_id

def link_guardian(student_id,guardian_id,relationship,is_primary=False):
    try:
        with SessionLocal.begin() as db:
            if not db.get(Student,student_id) or not db.get(Guardian,guardian_id): raise StudentRelationError("Student or guardian not found.")
            existing=db.get(StudentGuardian,(student_id,guardian_id))
            if existing: raise StudentRelationError("This guardian is already linked to this student.")
            if is_primary:
                db.query(StudentGuardian).filter_by(student_id=student_id,is_primary=1).update({StudentGuardian.is_primary:0})
            row=StudentGuardian(student_id=student_id,guardian_id=guardian_id,relationship=(relationship or "").strip() or None,is_primary=int(bool(is_primary)),created_at=_now())
            db.add(row); db.flush(); return row
    except IntegrityError as exc: raise StudentRelationError("Could not link guardian due to a database constraint.") from exc

def create_program(program_name,plan_name=None,description=None,duration_months=None):
    name=(program_name or "").strip()
    if not name: raise StudentRelationError("Program name is required.")
    if duration_months is not None and int(duration_months)<=0: raise StudentRelationError("Duration must be positive.")
    with SessionLocal.begin() as db:
        p=Program(program_name=name,plan_name=(plan_name or "").strip() or None,description=description,duration_months=duration_months,is_active=1)
        db.add(p); db.flush(); return p.program_id

def enroll_student(student_id,program_id,start_date,end_date=None):
    try:
        start=date.fromisoformat(start_date) if isinstance(start_date,str) else start_date
        end=date.fromisoformat(end_date) if isinstance(end_date,str) and end_date else end_date
    except ValueError as exc: raise StudentRelationError("Dates must use YYYY-MM-DD.") from exc
    if end and end<start: raise StudentRelationError("End date cannot precede start date.")
    with SessionLocal.begin() as db:
        student=db.get(Student,student_id); program=db.get(Program,program_id)
        if not student or student.status!="Active": raise StudentRelationError("Active student not found.")
        if not program or not program.is_active: raise StudentRelationError("Active program not found.")
        row=Enrollment(student_id=student_id,program_id=program_id,start_date=start.isoformat(),end_date=end.isoformat() if end else None,enrollment_status="Active",created_at=_now())
        db.add(row); db.add(AuditLog(student_id=student_id,action="ENROLL",changed_fields=f"program_id={program_id}",action_date=_now())); db.flush(); return row.enrollment_id

def list_student_relationships(student_id):
    with SessionLocal() as db:
        if not db.get(Student,student_id): raise StudentRelationError("Student not found.")
        guardians=db.execute(select(Guardian,StudentGuardian).join(StudentGuardian).where(StudentGuardian.student_id==student_id)).all()
        enrollments=db.execute(select(Enrollment,Program).join(Program).where(Enrollment.student_id==student_id).order_by(Enrollment.start_date.desc())).all()
        return {"guardians":guardians,"enrollments":enrollments}
