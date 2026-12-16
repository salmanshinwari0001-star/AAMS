# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Student attendance recording, roll call, summaries and CSV export.

Uses the existing `student_attendance` table (one record per enrollment and date)
linked to `student_enrollments`, `students`, `programs` and optional
`class_offerings`.
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import ClassOffering, StudentAttendance
from app.database import SessionLocal
from app.models import AuditLog, Enrollment, Program, Student

ATTENDANCE_STATUSES = (
    "PRESENT",
    "ABSENT",
    "LATE",
    "APPROVED_LEAVE",
    "UNAPPROVED_ABSENCE",
)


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
                       remarks: str | None, actor: str | None) -> tuple[int, bool]:
    enrollment = _validate_enrollment_for_date(db, enrollment_id, day)
    cleaned_remarks = (remarks or "").strip() or None
    row = db.scalar(select(StudentAttendance).where(
        StudentAttendance.enrollment_id == enrollment_id,
        StudentAttendance.attendance_date == day,
    ))
    created = row is None
    if row is not None:
        previous = row.status
        row.status = status
        row.remarks = cleaned_remarks
        action = "UPDATE_STUDENT_ATTENDANCE"
        detail = {"enrollment_id": enrollment_id, "date": day, "from": previous, "status": status}
    else:
        row = StudentAttendance(
            enrollment_id=enrollment_id,
            attendance_date=day,
            status=status,
            remarks=cleaned_remarks,
            created_at=_now(),
        )
        db.add(row)
        action = "RECORD_STUDENT_ATTENDANCE"
        detail = {"enrollment_id": enrollment_id, "date": day, "status": status}
    db.flush()
    _audit(db, enrollment.student_id, action, row.attendance_id, actor, detail)
    return row.attendance_id, created


def record_student_attendance(
    enrollment_id: int,
    attendance_date: str,
    status: str,
    remarks: str | None = None,
    actor: str | None = None,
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
            attendance_id, _ = _upsert_in_session(db, enrollment_id, day, code, remarks, actor)
            return attendance_id
    except IntegrityError as exc:
        raise StudentAttendanceError("Could not save attendance due to a database constraint.") from exc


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
    with SessionLocal() as db:
        stmt = (
            select(StudentAttendance, Enrollment, Student, Program, ClassOffering)
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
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
    include_inactive: bool = False,
) -> list[dict]:
    """Per-enrollment attendance totals and rate percentage for the summary tab."""
    start = _parse_date(start_date, "Start date").isoformat() if start_date else None
    end = _parse_date(end_date, "End date").isoformat() if end_date else None
    if start and end and end < start:
        raise StudentAttendanceError("End date cannot precede start date.")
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


def export_attendance_csv(headers: list[str], rows: list[list], path: str) -> str:
    """Export attendance rows as UTF-8-SIG CSV safe for Excel and RTL text."""
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_csv_safe(h) for h in headers])
        for row in rows:
            writer.writerow([_csv_safe(cell) for cell in row])
    return path
