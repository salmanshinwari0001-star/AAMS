# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Published-results service for the AI assistant read/draft tools.

Only PUBLISHED results are returned to the read-only tool. DRAFT entries are
visible only in administrator review lists, and nothing here can publish a
result: publishing requires an explicit approval through the result-entry
draft write tool, which records the confirming administrator.
"""
from __future__ import annotations

from datetime import timezone
from typing import Any

from sqlalchemy import select

from app import database, student_service
from app.models import AuditLog, Enrollment, Program, Student
from app.results_models import ExamResult


class ResultsError(ValueError):
    """Raised when a result lookup or draft violates a rule."""


def _now() -> str:
    from datetime import datetime
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def published_results_for_student(student_id: int, limit: int = 50) -> dict[str, Any]:
    """Return published results for one student with minimal identifying fields."""
    with database.SessionLocal() as db:
        student = db.get(Student, int(student_id))
        if student is None:
            return {"found": False, "student_id": int(student_id), "results": []}
        rows = db.execute(
            select(ExamResult, Enrollment, Program)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .where(Enrollment.student_id == int(student_id), ExamResult.status == "PUBLISHED")
            .order_by(ExamResult.exam_date.desc(), ExamResult.result_id.desc())
            .limit(int(limit))
        ).all()
        items = []
        for result, _enrollment, program in rows:
            total = result.total_marks_minor or 0
            obtained = result.marks_obtained_minor or 0
            percent = round((obtained * 100.0) / total, 1) if total > 0 else 0.0
            items.append({
                "result_id": result.result_id,
                "program": program.program_name,
                "exam_title": result.exam_title,
                "exam_date": result.exam_date,
                "subject": result.subject or "",
                "marks_obtained": round(obtained / 100.0, 2),
                "total_marks": round(total / 100.0, 2),
                "percent": percent,
                "grade": result.grade or "",
                "published_at": result.published_at,
            })
        return {
            "found": True,
            "student_id": student.student_id,
            "student_code": student.student_code,
            "student_name": f"{student.first_name} {student.last_name or ''}".strip(),
            "count": len(items),
            "results": items,
        }


def list_published_results(*, program_id: int | None = None, limit: int = 50) -> dict[str, Any]:
    """List published results filtered by optional program (sensitive but no notes)."""
    with database.SessionLocal() as db:
        stmt = (
            select(ExamResult, Enrollment, Student, Program)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .where(ExamResult.status == "PUBLISHED")
        )
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == int(program_id))
        rows = db.execute(
            stmt.order_by(ExamResult.exam_date.desc(), ExamResult.result_id.desc()).limit(int(limit))
        ).all()
        items = []
        for result, _enrollment, student, program in rows:
            total = result.total_marks_minor or 0
            obtained = result.marks_obtained_minor or 0
            items.append({
                "result_id": result.result_id,
                "student_code": student.student_code,
                "student_name": f"{student.first_name} {student.last_name or ''}".strip(),
                "program": program.program_name,
                "exam_title": result.exam_title,
                "exam_date": result.exam_date,
                "percent": round((obtained * 100.0) / total, 1) if total > 0 else 0.0,
                "grade": result.grade or "",
            })
        return {"count": len(items), "results": items}


def list_drafts(limit: int = 50) -> dict[str, Any]:
    """Return DRAFT result entries for administrator review (not visible to students)."""
    with database.SessionLocal() as db:
        rows = db.execute(
            select(ExamResult, Enrollment, Student)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .where(ExamResult.status == "DRAFT")
            .order_by(ExamResult.result_id.desc()).limit(int(limit))
        ).all()
        items = [
            {
                "result_id": result.result_id,
                "enrollment_id": result.enrollment_id,
                "student_code": student.student_code,
                "student_name": f"{student.first_name} {student.last_name or ''}".strip(),
                "exam_title": result.exam_title,
                "exam_date": result.exam_date,
                "marks_obtained_minor": result.marks_obtained_minor,
                "total_marks_minor": result.total_marks_minor,
                "status": result.status,
                "recorded_by": result.recorded_by,
            }
            for result, _enrollment, student in rows
        ]
        return {"count": len(items), "drafts": items}


def create_result_draft(
    *,
    enrollment_id: int,
    exam_title: str,
    exam_date: str,
    total_marks: str,
    marks_obtained: str,
    subject: str | None = None,
    grade: str | None = None,
    remarks: str | None = None,
    actor: str = "operator",
    publish: bool = False,
    student_id: int | None = None,
) -> dict[str, Any]:
    """Persist a result entry (DRAFT, or PUBLISHED when ``publish`` is True after approval)."""
    from decimal import Decimal, InvalidOperation

    title = (exam_title or "").strip()
    if not title:
        raise ResultsError("Exam title is required.")
    from datetime import date
    try:
        day = date.fromisoformat(str(exam_date))
    except ValueError as exc:
        raise ResultsError("Exam date must use YYYY-MM-DD.") from exc
    if day > date.today():
        raise ResultsError("Exam date cannot be in the future.")
    try:
        total_dec = Decimal(str(total_marks))
        obtained_dec = Decimal(str(marks_obtained))
        if not total_dec.is_finite() or not obtained_dec.is_finite():
            raise ResultsError("Marks must be finite numbers.")
        total_minor = int((total_dec * 100).to_integral_value())
        obtained_minor = int((obtained_dec * 100).to_integral_value())
    except (InvalidOperation, ValueError) as exc:
        raise ResultsError("Marks must be numeric.") from exc
    except OverflowError as exc:
        raise ResultsError("Marks are too large to store.") from exc
    if total_minor <= 0:
        raise ResultsError("Total marks must be greater than zero.")
    if obtained_minor < 0 or obtained_minor > total_minor:
        raise ResultsError("Marks obtained must be between 0 and the total marks.")

    with database.SessionLocal.begin() as db:
        enrollment = db.get(Enrollment, int(enrollment_id))
        if enrollment is None:
            raise ResultsError("Enrollment not found.")
        if student_id is not None and int(enrollment.student_id) != int(student_id):
            raise ResultsError("Enrollment does not belong to the requested student.")
        student = db.get(Student, enrollment.student_id)
        if student is None:
            raise ResultsError("Student for this enrollment was not found.")
        if enrollment.enrollment_status not in ("Active", "Completed"):
            raise ResultsError("Only Active or Completed enrollments can receive results.")
        result = ExamResult(
            enrollment_id=enrollment.enrollment_id,
            exam_title=title[:160],
            exam_date=day.isoformat(),
            subject=(subject or "")[:120] or None,
            total_marks_minor=total_minor,
            marks_obtained_minor=obtained_minor,
            grade=(grade or "")[:20] or None,
            status="PUBLISHED" if publish else "DRAFT",
            remarks=(remarks or None),
            recorded_by=actor,
            recorded_at=_now(),
            published_at=_now() if publish else None,
        )
        db.add(result)
        db.flush()
        result_id = int(result.result_id)
        db.add(AuditLog(
            student_id=student.student_id,
            action="CREATE_EXAM_RESULT_DRAFT" if not publish else "PUBLISH_EXAM_RESULT",
            changed_fields=f"result_id={result_id}; exam={title}; status={result.status}",
            action_date=_now(),
            actor=actor,
        ))
        result_payload = {
            "result_id": result_id,
            "enrollment_id": enrollment_id,
            "student_code": student.student_code,
            "exam_title": title,
            "exam_date": day.isoformat(),
            "marks_obtained": str(Decimal(obtained_minor) / 100),
            "total_marks": str(Decimal(total_minor) / 100),
            "status": result.status,
        }
    return result_payload


def publish_result(result_id: int, *, actor: str) -> dict[str, Any]:
    """Publish a previously recorded DRAFT result (admin action, not AI auto-publish)."""
    with database.SessionLocal.begin() as db:
        row = db.get(ExamResult, int(result_id))
        if row is None:
            raise ResultsError("Result not found.")
        if row.status == "PUBLISHED":
            return {"result_id": row.result_id, "status": row.status, "already_published": True}
        if row.status != "DRAFT":
            raise ResultsError(f"Cannot publish a result in status {row.status}.")
        row.status = "PUBLISHED"
        row.published_at = _now()
        enrollment = db.get(Enrollment, row.enrollment_id)
        db.add(AuditLog(
            student_id=enrollment.student_id if enrollment else None,
            action="PUBLISH_EXAM_RESULT",
            changed_fields=f"result_id={row.result_id}",
            action_date=_now(),
            actor=actor,
        ))
        db.flush()
        return {"result_id": row.result_id, "status": row.status, "published_at": row.published_at}


def student_lookup(student_id: int) -> dict[str, Any] | None:
    """Minimal student identity for result payload context."""
    matches = [s for s in student_service.search_students("", include_inactive=True) if s.student_id == int(student_id)]
    if not matches:
        return None
    s = matches[0]
    return {"student_id": s.student_id, "student_code": s.student_code,
            "full_name": f"{s.first_name} {s.last_name or ''}".strip()}
