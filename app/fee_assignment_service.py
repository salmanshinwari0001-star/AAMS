# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Explicitly reconcile legacy student-level fee assignments to enrollments."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.fee_models import StudentFeeAssignment
from app.models import AuditLog, Enrollment


class FeeAssignmentError(ValueError):
    pass

def link_assignment_to_enrollment(assignment_id: int, enrollment_id: int, actor: str | None = None) -> None:
    """Link only after explicit human choice; never infer from student/course labels."""
    with SessionLocal.begin() as db:
        assignment = db.get(StudentFeeAssignment, assignment_id)
        enrollment = db.get(Enrollment, enrollment_id)
        if not assignment or not enrollment:
            raise FeeAssignmentError("Fee assignment or enrollment was not found.")
        if assignment.student_id != enrollment.student_id:
            raise FeeAssignmentError("The enrollment belongs to a different student.")
        conflicts = db.scalars(select(StudentFeeAssignment).where(
            StudentFeeAssignment.enrollment_id == enrollment_id,
            StudentFeeAssignment.id != assignment_id,
            StudentFeeAssignment.is_active.is_(True),
        )).all()
        if conflicts:
            raise FeeAssignmentError("An active fee assignment is already linked to this enrollment.")
        if assignment.enrollment_id not in (None, enrollment_id):
            raise FeeAssignmentError("This fee assignment is already linked to another enrollment.")
        assignment.enrollment_id = enrollment_id
        db.add(AuditLog(student_id=assignment.student_id, action="LINK_FEE_ASSIGNMENT_ENROLLMENT",
            changed_fields=f"fee_assignment_id={assignment_id}; enrollment_id={enrollment_id}",
            action_date=datetime.now(timezone.utc).isoformat(timespec="seconds"), actor=actor))
