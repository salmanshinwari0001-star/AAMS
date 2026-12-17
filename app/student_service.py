"""Transactional student operations."""
from datetime import date, datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models import AuditLog, Student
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
        errors = getattr(exc, "errors", list)()
        message = errors[0]["msg"] if errors else str(exc)
        raise ValidationError(message) from exc
def save_student(values, student_id=None):
    from app.administrator_service import current_session

    data = _clean(values); now = _now()
    session = current_session()
    actor = session.username if session else None
    admin_id = session.admin_id if session else None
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
            db.add(AuditLog(
                student_id=obj.student_id,
                administrator_id=admin_id,
                action=action,
                action_type=f"{action}_STUDENT",
                entity_type="students",
                entity_id=str(obj.student_id),
                changed_fields=", ".join(data),
                description=f"{action.title()} student {obj.student_code} ({len(data)} field(s))",
                result="SUCCESS",
                source_module="student_service",
                actor=actor,
                action_date=now,
            ))
            db.flush(); return obj.student_id, obj.student_code
    except IntegrityError as exc: raise ValidationError("The record conflicts with a database constraint.") from exc
def deactivate_student(student_id):
    from app.administrator_service import (
        current_session,
        is_session_enforcement_enabled,
        require_authenticated_session,
    )

    actor = None
    admin_id = None
    if is_session_enforcement_enabled():
        identity = require_authenticated_session(action="DEACTIVATE_STUDENT_DENIED")
        actor, admin_id = identity.username, identity.admin_id
    else:
        session = current_session()
        if session is not None:
            actor, admin_id = session.username, session.admin_id
    now = _now()
    with SessionLocal.begin() as db:
        obj=db.get(Student,student_id)
        if obj is None: raise ValidationError("Student not found.")
        obj.status="Inactive"; obj.updated_at=now
        db.add(AuditLog(
            student_id=student_id,
            administrator_id=admin_id,
            action="DEACTIVATE",
            action_type="DEACTIVATE_STUDENT",
            entity_type="students",
            entity_id=str(student_id),
            changed_fields="status",
            description=f"Deactivated student {obj.student_code}",
            result="SUCCESS",
            source_module="student_service",
            actor=actor,
            action_date=now,
        ))
def search_students(query="", include_inactive=True):
    with SessionLocal() as db:
        stmt=select(Student)
        if query:
            term=f"%{query.strip()}%"
            stmt=stmt.where(or_(Student.student_code.like(term),Student.first_name.like(term),Student.last_name.like(term),Student.father_name.like(term),Student.phone.like(term)))
        if not include_inactive: stmt=stmt.where(Student.status=="Active")
        return db.scalars(stmt.order_by(Student.student_id.desc())).all()
