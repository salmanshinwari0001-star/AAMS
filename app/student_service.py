"""Transactional student operations."""
from datetime import date, datetime
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from app.database import SessionLocal
from app.models import Student, AuditLog
from app.validation.student_schema import StudentInput

class ValidationError(ValueError):
    pass

FIELDS = ("first_name", "last_name", "father_name", "grandfather_name", "date_of_birth", "gender", "phone", "email", "province", "district", "address", "admission_date", "notes")
def _now(): return datetime.now().astimezone().isoformat(timespec="seconds")
def next_code(on_date=None):
    year = (on_date or date.today()).year
    prefix = f"ADE-{year}-"
    with SessionLocal() as db:
        codes = db.scalars(select(Student.student_code).where(Student.student_code.like(prefix + "%"))).all()
    nums = [int(c[len(prefix):]) for c in codes if c[len(prefix):].isdigit()]
    return f"{prefix}{max(nums, default=0)+1:04d}"
def _clean(values):
    try:
        validated = StudentInput.model_validate(values)
        data = validated.model_dump(mode="json", exclude_unset=True)
        return {k: (v or None if isinstance(v, str) else v) for k, v in data.items() if k in FIELDS}
    except Exception as exc:
        errors = getattr(exc, "errors", lambda: [])()
        message = errors[0]["msg"] if errors else str(exc)
        raise ValidationError(message) from exc
def save_student(values, student_id=None):
    data = _clean(values); now = _now()
    try:
        with SessionLocal.begin() as db:
            if student_id:
                obj = db.get(Student, student_id)
                if obj is None: raise ValidationError("Student not found.")
                for k,v in data.items(): setattr(obj,k,v)
                obj.updated_at = now
                action = "UPDATE"
            else:
                obj = Student(student_code=next_code(), **data, status="Active", created_at=now, updated_at=now)
                db.add(obj); db.flush(); action = "CREATE"
            db.flush()
            db.add(AuditLog(student_id=obj.student_id, action=action, changed_fields=", ".join(data), action_date=now))
            db.flush(); return obj.student_id, obj.student_code
    except IntegrityError as exc: raise ValidationError("The record conflicts with a database constraint.") from exc
def deactivate_student(student_id):
    now = _now()
    with SessionLocal.begin() as db:
        obj=db.get(Student,student_id)
        if obj is None: raise ValidationError("Student not found.")
        obj.status="Inactive"; obj.updated_at=now
        db.add(AuditLog(student_id=student_id,action="DEACTIVATE",changed_fields="status",action_date=now))
def search_students(query="", include_inactive=True):
    with SessionLocal() as db:
        stmt=select(Student)
        if query:
            term=f"%{query.strip()}%"
            stmt=stmt.where(or_(Student.student_code.like(term),Student.first_name.like(term),Student.last_name.like(term),Student.father_name.like(term),Student.phone.like(term)))
        if not include_inactive: stmt=stmt.where(Student.status=="Active")
        return db.scalars(stmt.order_by(Student.student_id.desc())).all()
