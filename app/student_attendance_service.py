# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Student attendance recording, roll call, summaries and CSV export.

Uses the existing `student_attendance` table (one record per enrollment and date)
linked to `student_enrollments`, `students`, `programs` and optional
`class_offerings`.
"""
from __future__ import annotations

import calendar
import csv
import html
import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import ClassOffering, StudentAttendance, StudentLeave
from app.database import SessionLocal
from app.models import AuditLog, Enrollment, Program, Student

ATTENDANCE_STATUSES = (
    "PRESENT",
    "ABSENT",
    "LATE",
    "EXCUSED",
    "APPROVED_LEAVE",
    "UNAPPROVED_ABSENCE",
)
LEAVE_TYPES = ("ANNUAL", "SICK", "EMERGENCY", "UNPAID", "OTHER")
LEAVE_STATUSES = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")
STATUS_SHORT_CODES = {
    "PRESENT": "P",
    "ABSENT": "A",
    "LATE": "L",
    "EXCUSED": "E",
    "APPROVED_LEAVE": "AL",
    "UNAPPROVED_ABSENCE": "UA",
}
MAX_LEAVE_DAYS = 366


class StudentAttendanceError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _parse_date(value: str, label: str = "Date") -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except (TypeError, ValueError) as exc:
        raise StudentAttendanceError(f"{label} must use YYYY-MM-DD.") from exc


def _audit(db, student_id: int, action: str, record_id: int, actor: str | None, detail: dict) -> None:
    db.add(AuditLog(
        student_id=student_id,
        action=action,
        changed_fields=json.dumps({"entity": "student_attendance", "id": record_id, **detail}, ensure_ascii=False),
        action_date=_now(),
        actor=(actor or "Administrator").strip() or "Administrator",
    ))


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + text
    if text.startswith("-") and not _looks_numeric(text):
        return "'" + text
    return text


def _looks_numeric(text: str) -> bool:
    try:
        float(text.replace(",", ""))
        return True
    except ValueError:
        return False


def _validate_enrollment_for_date(db, enrollment_id: int, day: str) -> Enrollment:
    enrollment = db.get(Enrollment, enrollment_id)
    if enrollment is None:
        raise StudentAttendanceError("Enrollment not found.")
    if day < enrollment.start_date:
        raise StudentAttendanceError("Attendance date cannot precede the enrollment start date.")
    if enrollment.end_date and day > enrollment.end_date:
        raise StudentAttendanceError("Attendance date cannot be after the enrollment end date.")
    return enrollment


def _upsert_in_session(db, enrollment_id: int, day: str, status: str,
                       remarks: str | None, actor: str | None, *, source: str = "MANUAL") -> tuple[int, bool]:
    from app.administrator_service import current_session

    sess = current_session()
    actor_name = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    admin_id = sess.admin_id if sess else None
    src = (source or "MANUAL").upper()
    if src not in ("MANUAL", "QR"):
        raise StudentAttendanceError("Attendance source must be MANUAL or QR.")

    enrollment = _validate_enrollment_for_date(db, enrollment_id, day)
    cleaned_remarks = (remarks or "").strip() or None
    row = db.scalar(select(StudentAttendance).where(
        StudentAttendance.enrollment_id == enrollment_id,
        StudentAttendance.attendance_date == day,
    ))
    created = row is None
    now = _now()
    if row is not None:
        previous = row.status
        row.status = status
        row.remarks = cleaned_remarks
        row.recorded_by = actor_name
        row.recorded_by_admin_id = admin_id
        row.updated_at = now
        action = "UPDATE_STUDENT_ATTENDANCE"
        detail = {"enrollment_id": enrollment_id, "date": day, "from": previous, "status": status, "source": src}
    else:
        row = StudentAttendance(
            enrollment_id=enrollment_id,
            attendance_date=day,
            status=status,
            remarks=cleaned_remarks,
            source=src,
            recorded_by=actor_name,
            recorded_by_admin_id=admin_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        action = "RECORD_STUDENT_ATTENDANCE"
        detail = {"enrollment_id": enrollment_id, "date": day, "status": status, "source": src}
    db.flush()
    _audit(db, enrollment.student_id, action, row.attendance_id, actor_name, detail)
    return row.attendance_id, created


def record_student_attendance(
    enrollment_id: int,
    attendance_date: str,
    status: str,
    remarks: str | None = None,
    actor: str | None = None,
    *,
    source: str = "MANUAL",
) -> int:
    """Create or update the single attendance record for an enrollment and date."""
    day = _parse_date(attendance_date, "Attendance date").isoformat()
    if day > _today():
        raise StudentAttendanceError("Attendance cannot be recorded for a future date.")
    code = (status or "").strip().upper()
    if code not in ATTENDANCE_STATUSES:
        raise StudentAttendanceError("Choose a valid attendance status.")
    try:
        with SessionLocal.begin() as db:
            attendance_id, _ = _upsert_in_session(db, enrollment_id, day, code, remarks, actor, source=source)
            return attendance_id
    except IntegrityError as exc:
        raise StudentAttendanceError("Could not save attendance due to a database constraint.") from exc


def correct_student_attendance(
    attendance_id: int,
    new_status: str,
    reason: str,
    remarks: str | None = None,
    actor: str | None = None,
) -> int:
    """Correct an existing attendance row with a mandatory reason and append-only history."""
    from app.administrator_service import current_session
    from app.exam_models import AttendanceCorrection

    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise StudentAttendanceError("A reason is required to correct attendance.")
    code = (new_status or "").strip().upper()
    if code not in ATTENDANCE_STATUSES:
        raise StudentAttendanceError("Choose a valid attendance status.")
    sess = current_session()
    actor_name = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    admin_id = sess.admin_id if sess else None
    with SessionLocal.begin() as db:
        row = db.get(StudentAttendance, attendance_id)
        if row is None:
            raise StudentAttendanceError("Attendance record not found.")
        enrollment = db.get(Enrollment, row.enrollment_id)
        old_status = row.status
        old_remarks = row.remarks
        new_remarks = old_remarks if remarks is None else ((remarks or "").strip() or None)
        now = _now()
        corr = AttendanceCorrection(
            attendance_kind="STUDENT",
            attendance_id=attendance_id,
            old_status=old_status,
            new_status=code,
            old_remarks=old_remarks,
            new_remarks=new_remarks,
            reason=cleaned_reason,
            corrected_by_admin_id=admin_id,
            corrected_by=actor_name,
            corrected_at=now,
        )
        db.add(corr)
        row.status = code
        row.remarks = new_remarks
        row.correction_reason = cleaned_reason
        row.recorded_by = actor_name
        row.recorded_by_admin_id = admin_id
        row.updated_at = now
        db.flush()
        _audit(db, enrollment.student_id, "CORRECT_STUDENT_ATTENDANCE", attendance_id, actor_name, {
            "from": old_status, "to": code, "reason": cleaned_reason,
        })
        return corr.correction_id


def list_attendance_corrections(attendance_kind: str = "STUDENT", attendance_id: int | None = None) -> list:
    from app.exam_models import AttendanceCorrection

    with SessionLocal() as db:
        stmt = select(AttendanceCorrection).where(AttendanceCorrection.attendance_kind == attendance_kind.upper())
        if attendance_id is not None:
            stmt = stmt.where(AttendanceCorrection.attendance_id == attendance_id)
        return list(db.scalars(stmt.order_by(AttendanceCorrection.correction_id.desc())).all())


def record_bulk_attendance(
    entries: list[dict],
    attendance_date: str,
    actor: str | None = None,
) -> int:
    """Atomically save attendance for multiple enrollments on a single date.

    Each entry dict must contain `enrollment_id` and `status`, plus optional `remarks`.
    """
    day = _parse_date(attendance_date, "Attendance date").isoformat()
    if day > _today():
        raise StudentAttendanceError("Attendance cannot be recorded for a future date.")
    if not entries:
        raise StudentAttendanceError("Add at least one student attendance entry.")
    seen: set[int] = set()
    validated: list[tuple[int, str, str | None]] = []
    for entry in entries:
        enrollment_id = int(entry["enrollment_id"])
        if enrollment_id in seen:
            raise StudentAttendanceError("Duplicate student enrollment in roll call batch.")
        seen.add(enrollment_id)
        code = (entry.get("status") or "").strip().upper()
        if code not in ATTENDANCE_STATUSES:
            raise StudentAttendanceError("Choose a valid attendance status.")
        validated.append((enrollment_id, code, entry.get("remarks")))
    try:
        with SessionLocal.begin() as db:
            for enrollment_id, code, remarks in validated:
                _upsert_in_session(db, enrollment_id, day, code, remarks, actor)
        return len(validated)
    except IntegrityError as exc:
        raise StudentAttendanceError("Could not save roll call due to a database constraint.") from exc


def delete_student_attendance(
    attendance_id: int,
    actor: str | None = None,
    reason: str | None = None,
) -> None:
    """Delete an attendance entry and record the deletion in the audit log."""
    with SessionLocal.begin() as db:
        row = db.get(StudentAttendance, attendance_id)
        if row is None:
            raise StudentAttendanceError("Attendance record not found.")
        enrollment = db.get(Enrollment, row.enrollment_id)
        student_id = enrollment.student_id if enrollment else None
        detail = {
            "enrollment_id": row.enrollment_id,
            "date": row.attendance_date,
            "status": row.status,
            "reason": (reason or "").strip() or None,
        }
        db.delete(row)
        db.flush()
        if student_id is not None:
            _audit(db, student_id, "DELETE_STUDENT_ATTENDANCE", attendance_id, actor, detail)


def list_programs_and_offerings() -> dict[str, list]:
    """Return active/all programs and class offerings for attendance filters."""
    with SessionLocal() as db:
        programs = list(db.scalars(select(Program).order_by(Program.program_name)).all())
        offerings = list(db.scalars(select(ClassOffering).order_by(ClassOffering.class_code)).all())
        return {"programs": programs, "offerings": offerings}


def list_enrollments(
    offering_id: int | None = None,
    program_id: int | None = None,
    student_id: int | None = None,
    include_inactive: bool = False,
) -> list[dict]:
    """Return enrollments joined with student, program and optional class offering."""
    with SessionLocal() as db:
        stmt = (
            select(Enrollment, Student, Program, ClassOffering)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
        )
        if not include_inactive:
            stmt = stmt.where(
                Enrollment.enrollment_status == "Active",
                Student.status == "Active",
            )
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        if student_id is not None:
            stmt = stmt.where(Enrollment.student_id == student_id)
        rows = db.execute(stmt.order_by(Student.student_code, Enrollment.enrollment_id)).all()
        return [
            {
                "enrollment": enrollment,
                "student": student,
                "program": program,
                "offering": offering,
            }
            for enrollment, student, program, offering in rows
        ]


def attendance_roster_for_date(
    attendance_date: str,
    offering_id: int | None = None,
    program_id: int | None = None,
) -> list[dict]:
    """Return active enrollments covering `attendance_date` paired with any saved row."""
    day = _parse_date(attendance_date, "Attendance date").isoformat()
    with SessionLocal() as db:
        stmt = (
            select(Enrollment, Student, Program, ClassOffering, StudentAttendance)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .outerjoin(
                StudentAttendance,
                (StudentAttendance.enrollment_id == Enrollment.enrollment_id)
                & (StudentAttendance.attendance_date == day),
            )
            .where(
                Enrollment.enrollment_status == "Active",
                Student.status == "Active",
                Enrollment.start_date <= day,
                (Enrollment.end_date.is_(None)) | (Enrollment.end_date >= day),
            )
        )
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        rows = db.execute(stmt.order_by(Student.student_code, Enrollment.enrollment_id)).all()
        return [
            {
                "enrollment": enrollment,
                "student": student,
                "program": program,
                "offering": offering,
                "attendance": attendance,
                "status": attendance.status if attendance else None,
                "remarks": attendance.remarks or "" if attendance else "",
            }
            for enrollment, student, program, offering, attendance in rows
        ]


def list_student_attendance(
    enrollment_id: int | None = None,
    student_id: int | None = None,
    offering_id: int | None = None,
    program_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    status: str | None = None,
    query: str | None = None,
    include_inactive: bool = True,
    limit: int | None = None,
) -> list[dict]:
    """List student attendance rows joined with student, enrollment, program and offering."""
    start = _parse_date(start_date, "Start date").isoformat() if start_date else None
    end = _parse_date(end_date, "End date").isoformat() if end_date else None
    if start and end and end < start:
        raise StudentAttendanceError("End date cannot precede start date.")
    code = (status or "").strip().upper() or None
    if code and code not in ATTENDANCE_STATUSES:
        raise StudentAttendanceError("Choose a valid attendance status.")
    needle = (query or "").strip()
    with SessionLocal() as db:
        stmt = (
            select(StudentAttendance, Enrollment, Student, Program, ClassOffering)
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
        )
        if not include_inactive:
            stmt = stmt.where(
                Enrollment.enrollment_status == "Active",
                Student.status == "Active",
            )
        if enrollment_id is not None:
            stmt = stmt.where(StudentAttendance.enrollment_id == enrollment_id)
        if student_id is not None:
            stmt = stmt.where(Enrollment.student_id == student_id)
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        if needle:
            pattern = f"%{needle}%"
            stmt = stmt.where(or_(
                Student.student_code.ilike(pattern),
                Student.first_name.ilike(pattern),
                Student.last_name.ilike(pattern),
                Student.father_name.ilike(pattern),
            ))
        if start:
            stmt = stmt.where(StudentAttendance.attendance_date >= start)
        if end:
            stmt = stmt.where(StudentAttendance.attendance_date <= end)
        if code:
            stmt = stmt.where(StudentAttendance.status == code)
        stmt = stmt.order_by(
            StudentAttendance.attendance_date.desc(),
            Student.student_code.asc(),
            StudentAttendance.attendance_id.desc(),
        )
        if limit:
            stmt = stmt.limit(int(limit))
        rows = db.execute(stmt).all()
        return [
            {
                "attendance": attendance,
                "enrollment": enrollment,
                "student": student,
                "program": program,
                "offering": offering,
            }
            for attendance, enrollment, student, program, offering in rows
        ]


def student_attendance_summary(
    enrollment_id: int | None = None,
    student_id: int | None = None,
    offering_id: int | None = None,
    program_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Return status counts and `(PRESENT + LATE) / TOTAL` attendance rate percent."""
    start = _parse_date(start_date, "Start date").isoformat() if start_date else None
    end = _parse_date(end_date, "End date").isoformat() if end_date else None
    if start and end and end < start:
        raise StudentAttendanceError("End date cannot precede start date.")
    with SessionLocal() as db:
        stmt = (
            select(StudentAttendance.status, func.count())
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .group_by(StudentAttendance.status)
        )
        if enrollment_id is not None:
            stmt = stmt.where(StudentAttendance.enrollment_id == enrollment_id)
        if student_id is not None:
            stmt = stmt.where(Enrollment.student_id == student_id)
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        if start:
            stmt = stmt.where(StudentAttendance.attendance_date >= start)
        if end:
            stmt = stmt.where(StudentAttendance.attendance_date <= end)
        counts = {status_name: int(count) for status_name, count in db.execute(stmt).all()}
        result: dict[str, int | float] = {name: counts.get(name, 0) for name in ATTENDANCE_STATUSES}
        total = sum(int(result[name]) for name in ATTENDANCE_STATUSES)
        result["TOTAL"] = total
        attended = int(result["PRESENT"]) + int(result["LATE"])
        result["RATE_PERCENT"] = round((attended * 100.0) / total, 1) if total > 0 else 0.0
        return result


def student_attendance_breakdown(
    offering_id: int | None = None,
    program_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    query: str | None = None,
    include_inactive: bool = False,
) -> list[dict]:
    """Per-enrollment attendance totals and rate percentage for the summary tab."""
    start = _parse_date(start_date, "Start date").isoformat() if start_date else None
    end = _parse_date(end_date, "End date").isoformat() if end_date else None
    if start and end and end < start:
        raise StudentAttendanceError("End date cannot precede start date.")
    needle = (query or "").strip()
    with SessionLocal() as db:
        enroll_stmt = (
            select(Enrollment, Student, Program, ClassOffering)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
        )
        if not include_inactive:
            enroll_stmt = enroll_stmt.where(
                Enrollment.enrollment_status == "Active",
                Student.status == "Active",
            )
        if offering_id is not None:
            enroll_stmt = enroll_stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            enroll_stmt = enroll_stmt.where(Enrollment.program_id == program_id)
        if needle:
            pattern = f"%{needle}%"
            enroll_stmt = enroll_stmt.where(or_(
                Student.student_code.ilike(pattern),
                Student.first_name.ilike(pattern),
                Student.last_name.ilike(pattern),
                Student.father_name.ilike(pattern),
            ))
        enrollments = db.execute(enroll_stmt.order_by(Student.student_code, Enrollment.enrollment_id)).all()

        count_stmt = (
            select(StudentAttendance.enrollment_id, StudentAttendance.status, func.count())
            .group_by(StudentAttendance.enrollment_id, StudentAttendance.status)
        )
        if start:
            count_stmt = count_stmt.where(StudentAttendance.attendance_date >= start)
        if end:
            count_stmt = count_stmt.where(StudentAttendance.attendance_date <= end)
        grouped: dict[int, dict[str, int]] = {}
        for enrollment_id, status_name, count in db.execute(count_stmt).all():
            bucket = grouped.setdefault(enrollment_id, {})
            bucket[status_name] = int(count)

        results = []
        for enrollment, student, program, offering in enrollments:
            counts = grouped.get(enrollment.enrollment_id, {})
            row = {name: counts.get(name, 0) for name in ATTENDANCE_STATUSES}
            total = sum(row.values())
            attended = row["PRESENT"] + row["LATE"]
            row["TOTAL"] = total
            row["RATE_PERCENT"] = round((attended * 100.0) / total, 1) if total > 0 else 0.0
            results.append({
                "enrollment": enrollment,
                "student": student,
                "program": program,
                "offering": offering,
                **row,
            })
        return results


def _leave_days(start: str, end: str) -> list[str]:
    begin, finish = date.fromisoformat(start), date.fromisoformat(end)
    count = (finish - begin).days + 1
    if count > MAX_LEAVE_DAYS:
        raise StudentAttendanceError("A leave request cannot exceed 366 days.")
    return [(begin + timedelta(days=offset)).isoformat() for offset in range(count)]


def _dates_overlap(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return not (a_end < b_start or b_end < a_start)


def request_student_leave(
    enrollment_id: int,
    leave_type: str,
    start_date: str,
    end_date: str,
    reason: str,
    actor: str | None = None,
) -> int:
    """Create a pending student leave request with date-range and overlap checks."""
    kind = (leave_type or "").strip().upper()
    if kind not in LEAVE_TYPES:
        raise StudentAttendanceError("Choose a valid leave type.")
    start = _parse_date(start_date, "Leave start").isoformat()
    end = _parse_date(end_date, "Leave end").isoformat()
    if end < start:
        raise StudentAttendanceError("Leave end cannot precede start.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise StudentAttendanceError("Leave reason is required.")
    _leave_days(start, end)
    with SessionLocal.begin() as db:
        enrollment = db.get(Enrollment, enrollment_id)
        if enrollment is None:
            raise StudentAttendanceError("Enrollment not found.")
        if start < enrollment.start_date:
            raise StudentAttendanceError("Leave start cannot precede the enrollment start date.")
        if enrollment.end_date and end > enrollment.end_date:
            raise StudentAttendanceError("Leave end cannot be after the enrollment end date.")
        active_leaves = list(db.scalars(select(StudentLeave).where(
            StudentLeave.enrollment_id == enrollment_id,
            StudentLeave.status.in_(("PENDING", "APPROVED")),
        )).all())
        for existing in active_leaves:
            if _dates_overlap(start, end, existing.start_date, existing.end_date):
                raise StudentAttendanceError(
                    f"Leave dates overlap an existing {existing.status.lower()} request "
                    f"({existing.start_date}..{existing.end_date})."
                )
        row = StudentLeave(
            enrollment_id=enrollment_id,
            leave_type=kind,
            start_date=start,
            end_date=end,
            reason=cleaned_reason,
            status="PENDING",
            requested_at=_now(),
            requested_by=(actor or "Administrator").strip() or "Administrator",
        )
        db.add(row)
        db.flush()
        _audit(db, enrollment.student_id, "REQUEST_STUDENT_LEAVE", row.leave_id, actor, {
            "entity": "student_leaves", "enrollment_id": enrollment_id,
            "leave_type": kind, "start_date": start, "end_date": end,
        })
        return row.leave_id


def decide_student_leave(
    leave_id: int,
    decision: str,
    decided_by: str,
    note: str | None = None,
) -> int:
    """Approve or reject a pending student leave; returns number of attendance rows auto-filled."""
    choice = (decision or "").strip().upper()
    if choice not in {"APPROVED", "REJECTED"}:
        raise StudentAttendanceError("Decision must be APPROVED or REJECTED.")
    decider = (decided_by or "").strip()
    if not decider:
        raise StudentAttendanceError("Decided by is required.")
    auto_filled = 0
    with SessionLocal.begin() as db:
        row = db.get(StudentLeave, leave_id)
        if row is None:
            raise StudentAttendanceError("Leave request not found.")
        if row.status != "PENDING":
            raise StudentAttendanceError("Only a pending leave request can be decided.")
        enrollment = db.get(Enrollment, row.enrollment_id)
        row.status = choice
        row.decided_at = _now()
        row.decided_by = decider
        row.decision_note = (note or "").strip() or None
        if choice == "APPROVED":
            for day in _leave_days(row.start_date, row.end_date):
                if enrollment is not None and (
                    day < enrollment.start_date or (enrollment.end_date and day > enrollment.end_date)
                ):
                    continue
                exists = db.scalar(select(StudentAttendance.attendance_id).where(
                    StudentAttendance.enrollment_id == row.enrollment_id,
                    StudentAttendance.attendance_date == day,
                ))
                if not exists:
                    db.add(StudentAttendance(
                        enrollment_id=row.enrollment_id,
                        attendance_date=day,
                        status="APPROVED_LEAVE",
                        remarks=f"Approved leave #{leave_id}",
                        created_at=_now(),
                    ))
                    auto_filled += 1
        db.flush()
        if enrollment is not None:
            _audit(db, enrollment.student_id, "DECIDE_STUDENT_LEAVE", leave_id, decider, {
                "entity": "student_leaves", "decision": choice,
                "auto_filled_days": auto_filled, "note": (note or "").strip() or None,
            })
    return auto_filled


def cancel_student_leave(leave_id: int, actor: str | None = None, note: str | None = None) -> None:
    """Cancel a pending student leave request."""
    with SessionLocal.begin() as db:
        row = db.get(StudentLeave, leave_id)
        if row is None:
            raise StudentAttendanceError("Leave request not found.")
        if row.status != "PENDING":
            raise StudentAttendanceError("Only a pending leave request can be cancelled.")
        enrollment = db.get(Enrollment, row.enrollment_id)
        row.status = "CANCELLED"
        row.decided_at = _now()
        row.decided_by = (actor or "Administrator").strip() or "Administrator"
        row.decision_note = (note or "").strip() or None
        if enrollment is not None:
            _audit(db, enrollment.student_id, "CANCEL_STUDENT_LEAVE", leave_id, actor, {
                "entity": "student_leaves", "note": (note or "").strip() or None,
            })


def list_student_leaves(
    enrollment_id: int | None = None,
    student_id: int | None = None,
    program_id: int | None = None,
    offering_id: int | None = None,
    status: str | None = None,
) -> list[dict]:
    """List student leave requests joined with enrollment, student, program and offering."""
    status_code = (status or "").strip().upper() or None
    if status_code and status_code not in LEAVE_STATUSES:
        raise StudentAttendanceError("Choose a valid leave status.")
    with SessionLocal() as db:
        stmt = (
            select(StudentLeave, Enrollment, Student, Program, ClassOffering)
            .join(Enrollment, Enrollment.enrollment_id == StudentLeave.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
        )
        if enrollment_id is not None:
            stmt = stmt.where(StudentLeave.enrollment_id == enrollment_id)
        if student_id is not None:
            stmt = stmt.where(Enrollment.student_id == student_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if status_code:
            stmt = stmt.where(StudentLeave.status == status_code)
        rows = db.execute(
            stmt.order_by(StudentLeave.start_date.desc(), StudentLeave.leave_id.desc())
        ).all()
        return [
            {
                "leave": leave,
                "enrollment": enrollment,
                "student": student,
                "program": program,
                "offering": offering,
            }
            for leave, enrollment, student, program, offering in rows
        ]


def student_monthly_matrix(
    year: int,
    month: int,
    *,
    offering_id: int | None = None,
    program_id: int | None = None,
    query: str | None = None,
    include_inactive: bool = False,
) -> dict:
    """Return a monthly calendar grid of student attendance codes (`P`/`A`/`L`/`AL`/`UA`)."""
    if not (1 <= int(month) <= 12) or not (1900 <= int(year) <= 2200):
        raise StudentAttendanceError("Choose a valid year and month.")
    yr, mo = int(year), int(month)
    last_day = calendar.monthrange(yr, mo)[1]
    start = f"{yr:04d}-{mo:02d}-01"
    end = f"{yr:04d}-{mo:02d}-{last_day:02d}"
    days = [f"{yr:04d}-{mo:02d}-{d:02d}" for d in range(1, last_day + 1)]
    needle = (query or "").strip()

    with SessionLocal() as db:
        enroll_stmt = (
            select(Enrollment, Student, Program, ClassOffering)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .where(
                Enrollment.start_date <= end,
                (Enrollment.end_date.is_(None)) | (Enrollment.end_date >= start),
            )
        )
        if not include_inactive:
            enroll_stmt = enroll_stmt.where(
                Enrollment.enrollment_status == "Active",
                Student.status == "Active",
            )
        if offering_id is not None:
            enroll_stmt = enroll_stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            enroll_stmt = enroll_stmt.where(Enrollment.program_id == program_id)
        if needle:
            pattern = f"%{needle}%"
            enroll_stmt = enroll_stmt.where(or_(
                Student.student_code.ilike(pattern),
                Student.first_name.ilike(pattern),
                Student.last_name.ilike(pattern),
                Student.father_name.ilike(pattern),
            ))
        enrollments = db.execute(enroll_stmt.order_by(Student.student_code, Enrollment.enrollment_id)).all()
        ids = [enr.enrollment_id for enr, _, _, _ in enrollments]
        cell_map: dict[int, dict[str, str]] = {}
        if ids:
            att_rows = db.scalars(select(StudentAttendance).where(
                StudentAttendance.enrollment_id.in_(ids),
                StudentAttendance.attendance_date >= start,
                StudentAttendance.attendance_date <= end,
            )).all()
            for row in att_rows:
                cell_map.setdefault(row.enrollment_id, {})[row.attendance_date] = row.status

    day_present_counts = {d: 0 for d in days}
    day_recorded_counts = {d: 0 for d in days}
    matrix_rows = []
    for enrollment, student, program, offering in enrollments:
        by_day = cell_map.get(enrollment.enrollment_id, {})
        codes = [STATUS_SHORT_CODES.get(by_day[d], "") if d in by_day else "" for d in days]
        counts = {status_name: 0 for status_name in ATTENDANCE_STATUSES}
        for d in days:
            st = by_day.get(d)
            if st:
                counts[st] = counts.get(st, 0) + 1
                day_recorded_counts[d] += 1
                if st in ("PRESENT", "LATE"):
                    day_present_counts[d] += 1
        total = sum(counts.values())
        attended = counts["PRESENT"] + counts["LATE"]
        matrix_rows.append({
            "enrollment": enrollment,
            "student": student,
            "program": program,
            "offering": offering,
            "codes": codes,
            "by_day": by_day,
            "TOTAL": total,
            "PRESENT": counts["PRESENT"],
            "LATE": counts["LATE"],
            "ABSENT": counts["ABSENT"],
            "APPROVED_LEAVE": counts["APPROVED_LEAVE"],
            "UNAPPROVED_ABSENCE": counts["UNAPPROVED_ABSENCE"],
            "RATE_PERCENT": round((attended * 100.0) / total, 1) if total > 0 else 0.0,
        })
    return {
        "year": yr,
        "month": mo,
        "days": days,
        "rows": matrix_rows,
        "daily_present": [day_present_counts[d] for d in days],
        "daily_recorded": [day_recorded_counts[d] for d in days],
    }


def low_attendance_alerts(
    *,
    threshold_percent: float = 75.0,
    min_unapproved: int = 3,
    offering_id: int | None = None,
    program_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    """Flag active enrollments below `threshold_percent` or with `>= min_unapproved` absences."""
    rows = student_attendance_breakdown(
        offering_id=offering_id,
        program_id=program_id,
        start_date=start_date,
        end_date=end_date,
        include_inactive=False,
    )
    alerts = []
    for row in rows:
        reasons = []
        if row["TOTAL"] > 0 and row["RATE_PERCENT"] < float(threshold_percent):
            reasons.append("LOW_RATE")
        if min_unapproved > 0 and row["UNAPPROVED_ABSENCE"] >= int(min_unapproved):
            reasons.append("UNAPPROVED_LIMIT")
        if reasons:
            alerts.append({**row, "alert_reasons": reasons})
    alerts.sort(key=lambda r: (r["RATE_PERCENT"], -r["UNAPPROVED_ABSENCE"]))
    return alerts


def daily_attendance_totals(
    start_date: str,
    end_date: str,
    *,
    offering_id: int | None = None,
    program_id: int | None = None,
) -> list[dict]:
    """Daily aggregated student attendance counts across a date range."""
    start = _parse_date(start_date, "Start date").isoformat()
    end = _parse_date(end_date, "End date").isoformat()
    if end < start:
        raise StudentAttendanceError("End date cannot precede start date.")
    with SessionLocal() as db:
        stmt = (
            select(StudentAttendance.attendance_date, StudentAttendance.status, func.count())
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .where(
                StudentAttendance.attendance_date >= start,
                StudentAttendance.attendance_date <= end,
            )
            .group_by(StudentAttendance.attendance_date, StudentAttendance.status)
            .order_by(StudentAttendance.attendance_date.asc())
        )
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        buckets: dict[str, dict] = {}
        for day, status_name, count in db.execute(stmt).all():
            entry = buckets.setdefault(day, {"date": day, **{s: 0 for s in ATTENDANCE_STATUSES}})
            entry[status_name] = int(count)
    results = []
    for day in sorted(buckets):
        entry = buckets[day]
        total = sum(entry[s] for s in ATTENDANCE_STATUSES)
        attended = entry["PRESENT"] + entry["LATE"]
        entry["TOTAL"] = total
        entry["RATE_PERCENT"] = round((attended * 100.0) / total, 1) if total > 0 else 0.0
        results.append(entry)
    return results


def export_attendance_csv(headers: list[str], rows: list[list], path: str) -> str:
    """Export attendance rows as UTF-8-SIG CSV safe for Excel and RTL text."""
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_csv_safe(h) for h in headers])
        for row in rows:
            writer.writerow([_csv_safe(cell) for cell in row])
    return path


def _attendance_html(title: str, subtitle: str, headers: list[str], rows: list[list]) -> str:
    head_cells = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    body_rows = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>"
        for row in rows
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "body{font-family:Arial,sans-serif;font-size:10pt;}"
        "h1{font-size:15pt;margin-bottom:4px;}"
        ".meta{color:#555;font-size:9pt;margin-bottom:10px;}"
        "table{border-collapse:collapse;width:100%;}"
        "th,td{border:1px solid #999;padding:4px 6px;text-align:left;}"
        "th{background:#eee;}"
        "</style></head><body>"
        f"<h1>{html.escape(title)}</h1>"
        f"<div class='meta'>{html.escape(subtitle)}</div>"
        f"<table><thead><tr>{head_cells}</tr></thead><tbody>{body_rows}</tbody></table>"
        "</body></html>"
    )


def export_attendance_pdf(title: str, subtitle: str, headers: list[str], rows: list[list], path: str) -> str:
    """Export an attendance table to PDF via Qt's QPrinter (no external PDF deps)."""
    from PySide6.QtGui import QTextDocument
    from PySide6.QtPrintSupport import QPrinter

    document = QTextDocument()
    document.setHtml(_attendance_html(title, subtitle, headers, rows))
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(path)
    document.print_(printer)
    return path
