# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Configurable grading scales, exams, candidates, marks entry, verification, publication and history."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.academic_models import ClassOffering, Course
from app.database import SessionLocal
from app.exam_models import (
    Exam,
    ExamCandidate,
    ExamResult,
    GradeBoundary,
    GradingScale,
    ResultAdjustment,
)
from app.models import Enrollment, Program, Student

EXAM_TYPES = ("MIDTERM", "FINAL", "QUIZ", "ASSIGNMENT", "PRACTICAL", "OTHER")
EXAM_STATUSES = ("DRAFT", "OPEN", "REVIEW", "PUBLISHED", "ARCHIVED")
RESULT_ATTENDANCE_STATUSES = ("PRESENT", "ABSENT", "INCOMPLETE")
RESULT_STATUSES = ("DRAFT", "ENTERED", "VERIFIED", "PUBLISHED")


class ExamError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dec(value, label: str = "Value", *, allow_none: bool = False) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_none:
            return None
        raise ExamError(f"{label} is required.")
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ExamError(f"{label} must be a valid decimal number.") from exc
    if not d.is_finite():
        raise ExamError(f"{label} must be a finite number.")
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _audit(db, action: str, entity: str, entity_id: int | str, actor: str | None = None, detail: str = "") -> None:
    from app.administrator_service import current_session
    from app.audit_service import log_audit_in_session

    sess = current_session()
    log_audit_in_session(
        db,
        action=action,
        action_type=action,
        entity_type=entity,
        entity_id=str(entity_id),
        description=detail or f"{action} on {entity}#{entity_id}",
        result="SUCCESS",
        source_module="exam_service",
        actor=(actor or (sess.username if sess else "Administrator")).strip() or "Administrator",
        administrator_id=sess.admin_id if sess else None,
    )


# --------------------------------------------------------------------------- Grading Scales
def create_grading_scale(
    name: str,
    boundaries: list[dict],
    *,
    passing_percentage="50.00",
    course_id: int | None = None,
    is_default: bool = False,
    actor: str | None = None,
) -> int:
    """Create a configurable grading scale with non-overlapping percentage boundaries.

    Each boundary dict: `label`, `min_pct`, `max_pct`, `is_passing` (bool), optional `gpa`.
    """
    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise ExamError("Grading scale name is required.")
    if not boundaries:
        raise ExamError("Provide at least one grade boundary.")
    pass_pct = _dec(passing_percentage, "Passing percentage")
    if pass_pct < 0 or pass_pct > 100:
        raise ExamError("Passing percentage must be between 0 and 100.")
    parsed: list[tuple[str, Decimal, Decimal, int, Decimal | None]] = []
    seen_labels: set[str] = set()
    for b in boundaries:
        lbl = (b.get("label") or "").strip()
        if not lbl or lbl in seen_labels:
            raise ExamError("Each grade boundary requires a unique label.")
        seen_labels.add(lbl)
        lo = _dec(b.get("min_pct"), "Minimum percentage")
        hi = _dec(b.get("max_pct"), "Maximum percentage")
        if lo < 0 or hi > 100 or hi < lo:
            raise ExamError(f"Invalid boundary range for grade {lbl}: {lo}..{hi}.")
        gpa = _dec(b.get("gpa"), "GPA", allow_none=True)
        parsed.append((lbl, lo, hi, int(bool(b.get("is_passing", hi >= pass_pct))), gpa))
    parsed.sort(key=lambda x: x[1])
    for i in range(1, len(parsed)):
        if parsed[i][1] <= parsed[i - 1][2]:
            raise ExamError(
                f"Overlapping grade boundaries: {parsed[i - 1][0]} ({parsed[i - 1][1]}..{parsed[i - 1][2]}) "
                f"and {parsed[i][0]} ({parsed[i][1]}..{parsed[i][2]})."
            )
    try:
        with SessionLocal.begin() as db:
            if course_id is not None and db.get(Course, course_id) is None:
                raise ExamError("Course not found.")
            if is_default:
                for old in db.scalars(select(GradingScale).where(GradingScale.is_default == 1)):
                    old.is_default = 0
            scale = GradingScale(
                name=cleaned_name,
                course_id=course_id,
                passing_percentage=pass_pct,
                is_default=int(bool(is_default)),
                is_active=1,
                created_at=_now(),
            )
            db.add(scale)
            db.flush()
            for lbl, lo, hi, is_pass, gpa in parsed:
                db.add(GradeBoundary(
                    scale_id=scale.scale_id,
                    grade_label=lbl,
                    min_percentage=lo,
                    max_percentage=hi,
                    is_passing=is_pass,
                    gpa_points=gpa,
                ))
            db.flush()
            _audit(db, "CREATE_GRADING_SCALE", "grading_scales", scale.scale_id, actor, cleaned_name)
            return scale.scale_id
    except IntegrityError as exc:
        raise ExamError("Grading scale name already exists.") from exc


def ensure_default_grading_scale() -> int:
    with SessionLocal() as db:
        existing = db.scalar(select(GradingScale.scale_id).where(GradingScale.is_default == 1, GradingScale.is_active == 1))
        if existing:
            return existing
        any_scale = db.scalar(select(GradingScale.scale_id).where(GradingScale.is_active == 1))
        if any_scale:
            return any_scale
    return create_grading_scale(
        "Standard A-F (50% Pass)",
        [
            {"label": "A", "min_pct": "90.00", "max_pct": "100.00", "is_passing": True, "gpa": "4.00"},
            {"label": "B", "min_pct": "80.00", "max_pct": "89.99", "is_passing": True, "gpa": "3.00"},
            {"label": "C", "min_pct": "70.00", "max_pct": "79.99", "is_passing": True, "gpa": "2.00"},
            {"label": "D", "min_pct": "50.00", "max_pct": "69.99", "is_passing": True, "gpa": "1.00"},
            {"label": "F", "min_pct": "0.00", "max_pct": "49.99", "is_passing": False, "gpa": "0.00"},
        ],
        passing_percentage="50.00",
        is_default=True,
    )


def list_grading_scales(include_inactive: bool = False) -> list[dict]:
    with SessionLocal() as db:
        stmt = select(GradingScale)
        if not include_inactive:
            stmt = stmt.where(GradingScale.is_active == 1)
        scales = list(db.scalars(stmt.order_by(GradingScale.is_default.desc(), GradingScale.name)).all())
        out = []
        for s in scales:
            bounds = list(db.scalars(
                select(GradeBoundary).where(GradeBoundary.scale_id == s.scale_id).order_by(GradeBoundary.min_percentage.desc())
            ).all())
            out.append({"scale": s, "boundaries": bounds})
        return out


def _evaluate_grade(
    db,
    scale_id: int,
    max_marks: Decimal,
    passing_marks: Decimal,
    obtained_marks: Decimal | None,
    attendance_status: str,
) -> tuple[Decimal | None, str, int | None]:
    att = (attendance_status or "PRESENT").upper()
    if att == "ABSENT":
        return None, "AB", 0
    if att == "INCOMPLETE":
        return None, "INC", None
    if obtained_marks is None:
        raise ExamError("Obtained marks are required when exam attendance status is PRESENT.")
    if obtained_marks < 0 or obtained_marks > max_marks:
        raise ExamError(f"Obtained marks must be between 0 and {max_marks}.")
    pct = ((obtained_marks / max_marks) * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    bounds = list(db.scalars(
        select(GradeBoundary).where(GradeBoundary.scale_id == scale_id).order_by(GradeBoundary.min_percentage.desc())
    ).all())
    grade_label = "N/A"
    for b in bounds:
        if Decimal(b.min_percentage) <= pct <= Decimal(b.max_percentage):
            grade_label = b.grade_label
            break
    passed = 1 if obtained_marks >= passing_marks else 0
    return pct, grade_label, passed


# --------------------------------------------------------------------------- Exams & Candidates
def create_exam(
    offering_id: int,
    title: str,
    exam_type: str,
    exam_date: str,
    max_marks,
    passing_marks,
    *,
    grading_scale_id: int | None = None,
    academic_year_id: int | None = None,
    weight_percent=None,
    actor: str | None = None,
) -> int:
    cleaned_title = (title or "").strip()
    if not cleaned_title:
        raise ExamError("Exam title is required.")
    etype = (exam_type or "").strip().upper()
    if etype not in EXAM_TYPES:
        raise ExamError(f"Exam type must be one of {', '.join(EXAM_TYPES)}.")
    try:
        date.fromisoformat((exam_date or "").strip())
    except ValueError as exc:
        raise ExamError("Exam date must use YYYY-MM-DD.") from exc
    mx = _dec(max_marks, "Maximum marks")
    pm = _dec(passing_marks, "Passing marks")
    if mx <= 0:
        raise ExamError("Maximum marks must be positive.")
    if pm < 0 or pm > mx:
        raise ExamError("Passing marks must be between 0 and maximum marks.")
    wt = _dec(weight_percent, "Weight percent", allow_none=True)
    if wt is not None and (wt < 0 or wt > 100):
        raise ExamError("Weight percent must be between 0 and 100.")
    scale_id = grading_scale_id or ensure_default_grading_scale()
    with SessionLocal.begin() as db:
        offering = db.get(ClassOffering, offering_id)
        if not offering or not offering.is_active:
            raise ExamError("Active class offering not found.")
        scale = db.get(GradingScale, scale_id)
        if not scale or not scale.is_active:
            raise ExamError("Active grading scale not found.")
        exam = Exam(
            offering_id=offering_id,
            academic_year_id=academic_year_id,
            grading_scale_id=scale_id,
            title=cleaned_title,
            exam_type=etype,
            exam_date=exam_date.strip(),
            max_marks=mx,
            passing_marks=pm,
            weight_percent=wt,
            status="OPEN",
            created_by=(actor or "Administrator").strip() or "Administrator",
            created_at=_now(),
        )
        db.add(exam)
        db.flush()
        _audit(db, "CREATE_EXAM", "exams", exam.exam_id, actor, f"{cleaned_title} ({etype})")
        return exam.exam_id


def register_exam_candidate(exam_id: int, enrollment_id: int, *, is_eligible: bool = True, notes: str | None = None, actor: str | None = None) -> int:
    try:
        with SessionLocal.begin() as db:
            exam = db.get(Exam, exam_id)
            enr = db.get(Enrollment, enrollment_id)
            if not exam or not enr:
                raise ExamError("Exam or enrollment not found.")
            if enr.class_id != exam.offering_id:
                raise ExamError("Student enrollment belongs to a different class offering.")
            cand = ExamCandidate(
                exam_id=exam_id,
                enrollment_id=enrollment_id,
                is_eligible=bool(is_eligible),
                registered_at=_now(),
                notes=(notes or "").strip() or None,
            )
            db.add(cand)
            db.flush()
            _audit(db, "REGISTER_EXAM_CANDIDATE", "exam_candidates", cand.candidate_id, actor, f"exam={exam_id}, enr={enrollment_id}")
            return cand.candidate_id
    except IntegrityError as exc:
        raise ExamError("Student is already registered for this exam.") from exc


def auto_register_offering_candidates(exam_id: int, actor: str | None = None) -> int:
    with SessionLocal.begin() as db:
        exam = db.get(Exam, exam_id)
        if not exam:
            raise ExamError("Exam not found.")
        enrs = db.scalars(select(Enrollment).where(
            Enrollment.class_id == exam.offering_id,
            Enrollment.enrollment_status == "Active",
        )).all()
        existing = set(db.scalars(select(ExamCandidate.enrollment_id).where(ExamCandidate.exam_id == exam_id)).all())
        added = 0
        for enr in enrs:
            if enr.enrollment_id not in existing:
                db.add(ExamCandidate(
                    exam_id=exam_id,
                    enrollment_id=enr.enrollment_id,
                    is_eligible=True,
                    registered_at=_now(),
                ))
                added += 1
        db.flush()
        _audit(db, "AUTO_REGISTER_EXAM_CANDIDATES", "exams", exam_id, actor, f"added={added}")
        return added


def list_exams(offering_id: int | None = None, status: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        stmt = (
            select(Exam, ClassOffering, Course, GradingScale)
            .join(ClassOffering, ClassOffering.class_id == Exam.offering_id)
            .join(Course, Course.course_id == ClassOffering.course_id)
            .join(GradingScale, GradingScale.scale_id == Exam.grading_scale_id)
        )
        if offering_id is not None:
            stmt = stmt.where(Exam.offering_id == offering_id)
        if status:
            stmt = stmt.where(Exam.status == status.upper())
        rows = db.execute(stmt.order_by(Exam.exam_date.desc(), Exam.exam_id.desc())).all()
        return [
            {
                "exam": ex,
                "offering_code": off.class_code,
                "course_name": crs.course_name,
                "scale_name": sc.name,
            }
            for ex, off, crs, sc in rows
        ]


# --------------------------------------------------------------------------- Marks Entry, Verify, Publish & History
def enter_exam_result(
    exam_id: int,
    enrollment_id: int,
    obtained_marks=None,
    *,
    attendance_status: str = "PRESENT",
    remarks: str | None = None,
    actor: str | None = None,
) -> int:
    """Create initial exam result for `(exam_id, enrollment_id)`; blocks duplicates & published exams."""
    att = (attendance_status or "PRESENT").strip().upper()
    if att not in RESULT_ATTENDANCE_STATUSES:
        raise ExamError("Result attendance status must be PRESENT, ABSENT, or INCOMPLETE.")
    marks_val = None if att in ("ABSENT", "INCOMPLETE") else _dec(obtained_marks, "Obtained marks")
    try:
        with SessionLocal.begin() as db:
            exam = db.get(Exam, exam_id)
            if not exam:
                raise ExamError("Exam not found.")
            if exam.status in ("PUBLISHED", "ARCHIVED"):
                raise ExamError("Exam is already published; use result adjustment with a reason instead.")
            enr = db.get(Enrollment, enrollment_id)
            if not enr or enr.class_id != exam.offering_id:
                raise ExamError("Enrollment does not belong to this exam's class offering.")
            cand = db.scalar(select(ExamCandidate).where(
                ExamCandidate.exam_id == exam_id, ExamCandidate.enrollment_id == enrollment_id
            ))
            if cand is not None and not cand.is_eligible:
                raise ExamError("Student is marked ineligible for this exam.")
            if db.scalar(select(ExamResult.result_id).where(ExamResult.exam_id == exam_id, ExamResult.enrollment_id == enrollment_id)):
                raise ExamError("A result already exists for this exam and enrollment; use adjust_exam_result().")
            pct, grade, passed = _evaluate_grade(
                db, exam.grading_scale_id, Decimal(exam.max_marks), Decimal(exam.passing_marks), marks_val, att
            )
            actor_name = (actor or "Administrator").strip() or "Administrator"
            row = ExamResult(
                exam_id=exam_id,
                enrollment_id=enrollment_id,
                obtained_marks=marks_val,
                percentage=pct,
                grade=grade,
                attendance_status=att,
                passed=passed,
                status="ENTERED",
                entered_by=actor_name,
                entered_at=_now(),
                remarks=(remarks or "").strip() or None,
            )
            db.add(row)
            db.flush()
            _audit(db, "ENTER_EXAM_RESULT", "exam_results", row.result_id, actor_name,
                   f"exam={exam_id}, enr={enrollment_id}, marks={marks_val}, grade={grade}")
            return row.result_id
    except IntegrityError as exc:
        raise ExamError("Duplicate result for this exam and enrollment.") from exc


def verify_exam_result(result_id: int, actor: str | None = None) -> None:
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        row = db.get(ExamResult, result_id)
        if not row:
            raise ExamError("Exam result not found.")
        if row.status not in ("DRAFT", "ENTERED"):
            raise ExamError(f"Only DRAFT or ENTERED results can be verified (currently {row.status}).")
        row.status = "VERIFIED"
        row.verified_by = actor_name
        row.verified_at = _now()
        _audit(db, "VERIFY_EXAM_RESULT", "exam_results", result_id, actor_name, f"grade={row.grade}")


def verify_all_exam_results(exam_id: int, actor: str | None = None) -> int:
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        exam = db.get(Exam, exam_id)
        if not exam:
            raise ExamError("Exam not found.")
        rows = list(db.scalars(select(ExamResult).where(
            ExamResult.exam_id == exam_id,
            ExamResult.status.in_(("DRAFT", "ENTERED")),
        )).all())
        now = _now()
        for row in rows:
            row.status = "VERIFIED"
            row.verified_by = actor_name
            row.verified_at = now
        if exam.status in ("DRAFT", "OPEN"):
            exam.status = "REVIEW"
        _audit(db, "VERIFY_EXAM_RESULTS_BATCH", "exams", exam_id, actor_name, f"count={len(rows)}")
        return len(rows)


def publish_exam_results(exam_id: int, actor: str | None = None, *, admin_id: int | None = None) -> int:
    """Publish all VERIFIED results for an exam. Rejects exams with unverified ENTERED results."""
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        exam = db.get(Exam, exam_id)
        if not exam:
            raise ExamError("Exam not found.")
        unverified = db.scalar(select(ExamResult.result_id).where(
            ExamResult.exam_id == exam_id,
            ExamResult.status.in_(("DRAFT", "ENTERED")),
        ))
        if unverified:
            raise ExamError("All entered results must be verified before publishing.")
        verified = list(db.scalars(select(ExamResult).where(
            ExamResult.exam_id == exam_id,
            ExamResult.status == "VERIFIED",
        )).all())
        if not verified:
            raise ExamError("No verified results available to publish.")
        now = _now()
        for row in verified:
            row.status = "PUBLISHED"
            row.published_at = now
        exam.status = "PUBLISHED"
        exam.published_at = now
        exam.published_by_admin_id = admin_id
        _audit(db, "PUBLISH_EXAM_RESULTS", "exams", exam_id, actor_name, f"published={len(verified)}")
        return len(verified)


def adjust_exam_result(
    result_id: int,
    new_marks,
    reason: str,
    *,
    attendance_status: str = "PRESENT",
    adjusted_by: str | None = None,
    approved_by: str | None = None,
) -> int:
    """Adjust an existing result (even after verification/publication) with append-only history."""
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ExamError("A documented reason is required to adjust an exam result.")
    att = (attendance_status or "PRESENT").strip().upper()
    if att not in RESULT_ATTENDANCE_STATUSES:
        raise ExamError("Result attendance status must be PRESENT, ABSENT, or INCOMPLETE.")
    marks_val = None if att in ("ABSENT", "INCOMPLETE") else _dec(new_marks, "New marks")
    actor_name = (adjusted_by or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        row = db.get(ExamResult, result_id)
        if not row:
            raise ExamError("Exam result not found.")
        exam = db.get(Exam, row.exam_id)
        pct, grade, passed = _evaluate_grade(
            db, exam.grading_scale_id, Decimal(exam.max_marks), Decimal(exam.passing_marks), marks_val, att
        )
        adj = ResultAdjustment(
            result_id=result_id,
            old_marks=row.obtained_marks,
            new_marks=marks_val,
            old_grade=row.grade,
            new_grade=grade,
            old_status=row.status,
            new_status=row.status,
            reason=cleaned_reason,
            adjusted_by=actor_name,
            approved_by=(approved_by or actor_name).strip() or actor_name,
            adjusted_at=_now(),
        )
        db.add(adj)
        row.obtained_marks = marks_val
        row.percentage = pct
        row.grade = grade
        row.attendance_status = att
        row.passed = passed
        db.flush()
        _audit(db, "ADJUST_EXAM_RESULT", "exam_results", result_id, actor_name,
               f"marks {adj.old_marks}->{marks_val}; reason={cleaned_reason}")
        return adj.adjustment_id


def list_exam_results(exam_id: int) -> list[dict]:
    with SessionLocal() as db:
        rows = db.execute(
            select(ExamResult, Enrollment, Student, Exam)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Exam, Exam.exam_id == ExamResult.exam_id)
            .where(ExamResult.exam_id == exam_id)
            .order_by(Student.student_code)
        ).all()
        return [
            {
                "result": res,
                "student_code": st.student_code,
                "student_name": f"{st.first_name} {st.last_name or ''}".strip(),
                "max_marks": Decimal(ex.max_marks),
                "passing_marks": Decimal(ex.passing_marks),
            }
            for res, _enr, st, ex in rows
        ]


def list_result_adjustments(result_id: int | None = None, exam_id: int | None = None) -> list:
    with SessionLocal() as db:
        stmt = select(ResultAdjustment).join(ExamResult, ExamResult.result_id == ResultAdjustment.result_id)
        if result_id is not None:
            stmt = stmt.where(ResultAdjustment.result_id == result_id)
        if exam_id is not None:
            stmt = stmt.where(ExamResult.exam_id == exam_id)
        return list(db.scalars(stmt.order_by(ResultAdjustment.adjustment_id.desc())).all())


def student_transcript(student_id: int, *, published_only: bool = True) -> dict:
    with SessionLocal() as db:
        student = db.get(Student, student_id)
        if not student:
            raise ExamError("Student not found.")
        stmt = (
            select(ExamResult, Exam, Enrollment, ClassOffering, Course, Program)
            .join(Exam, Exam.exam_id == ExamResult.exam_id)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(ClassOffering, ClassOffering.class_id == Exam.offering_id)
            .join(Course, Course.course_id == ClassOffering.course_id)
            .join(Program, Program.program_id == Course.program_id)
            .where(Enrollment.student_id == student_id)
        )
        if published_only:
            stmt = stmt.where(ExamResult.status == "PUBLISHED")
        rows = db.execute(stmt.order_by(Exam.exam_date, Exam.exam_id)).all()
        items = []
        pct_values: list[Decimal] = []
        for res, ex, _enr, off, crs, prg in rows:
            if res.percentage is not None:
                pct_values.append(Decimal(res.percentage))
            items.append({
                "exam_date": ex.exam_date,
                "program": prg.program_name,
                "course": crs.course_name,
                "offering": off.class_code,
                "exam_title": ex.title,
                "exam_type": ex.exam_type,
                "max_marks": Decimal(ex.max_marks),
                "obtained_marks": Decimal(res.obtained_marks) if res.obtained_marks is not None else None,
                "percentage": Decimal(res.percentage) if res.percentage is not None else None,
                "grade": res.grade or "",
                "passed": res.passed,
                "attendance_status": res.attendance_status,
                "status": res.status,
            })
        avg_pct = (
            (sum(pct_values, Decimal(0)) / Decimal(len(pct_values))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if pct_values else None
        )
        return {
            "student_id": student.student_id,
            "student_code": student.student_code,
            "student_name": f"{student.first_name} {student.last_name or ''}".strip(),
            "average_percentage": avg_pct,
            "items": items,
        }
