# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Transactional Teacher Management services.

Covers teacher registration and profile, effective-dated commission history,
qualifications, documents, offering (course) assignments with individual
commission overrides, teacher attendance and leave management.

Money stays integer AFN pul; commission percentages are stored as basis points
(1% = 100 bps, 0..10000). This module never touches salary or fee records.
"""
from __future__ import annotations

import calendar
import hashlib
import mimetypes
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.academic_models import (
    ClassOffering,
    OfferingSchedule,
    OfferingTeacherAssignment,
    Teacher,
    TeacherAssignment,
    TeacherAttendance,
    TeacherCommissionRate,
    TeacherDocument,
    TeacherLeave,
    TeacherQualification,
)
from app.database import DATA_DIR, SessionLocal
from app.models import Enrollment
from app.validation.teacher_schema import TeacherInput

TEACHER_CODE_PREFIX = "TCH-"
ATTENDANCE_STATUSES = ("PRESENT", "ABSENT", "LATE", "APPROVED_LEAVE", "UNAPPROVED_ABSENCE")
LEAVE_TYPES = ("ANNUAL", "SICK", "EMERGENCY", "UNPAID", "OTHER")
LEAVE_STATUSES = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")
DOCUMENT_TYPES = ("NATIONAL_ID", "EDUCATION", "CONTRACT", "CERTIFICATE", "RESUME", "OTHER")
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_LEAVE_DAYS = 366
TEACHER_DOC_ROOT = (DATA_DIR / "teachers" / "documents").resolve()


class TeacherError(ValueError):
    """Raised for teacher-management validation and workflow conflicts."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _today() -> str:
    return date.today().isoformat()


def _parse_date(value, label: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise TeacherError(f"{label} must use YYYY-MM-DD.") from exc


def _audit(db, action: str, entity: str, record_id: int, actor: str | None, detail: str | None = None) -> None:
    from app.administrator_service import current_session
    from app.audit_service import log_audit_in_session

    session = current_session()
    log_audit_in_session(
        db,
        action=action,
        action_type=action,
        entity_type=entity,
        entity_id=str(record_id),
        changed_fields=f"{entity}#{record_id}" + (f": {detail}" if detail else ""),
        description=detail or f"{action} on {entity}#{record_id}",
        result="SUCCESS",
        source_module="teacher_service",
        actor=actor or (session.username if session else "Administrator"),
        administrator_id=session.admin_id if session else None,
    )


def mask_national_id(value: str | None) -> str:
    """Mask sensitive national ID values for summary/profile display (keeps last 4 chars)."""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


# ---------------------------------------------------------------- commission rates
def bps_from_percent(value) -> int | None:
    """Convert a percentage (0..100, max 2 decimals) to basis points (0..10000)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise TeacherError("Commission percent must be a number between 0 and 100.") from exc
    if not amount.is_finite() or amount < 0 or amount > 100:
        raise TeacherError("Commission percent must be between 0 and 100.")
    scaled = amount * 100
    if scaled != scaled.to_integral_value():
        raise TeacherError("Commission percent may have at most two decimal places.")
    return int(scaled)


def percent_text(bps: int | None) -> str:
    """Format basis points as a short percentage text (50, 37.5, 12.34)."""
    if bps is None:
        return ""
    value = (Decimal(int(bps)) / Decimal(100)).normalize()
    text = format(value, "f")
    return text


def percent_from_bps(bps: int | None) -> Decimal | None:
    if bps is None:
        return None
    return (Decimal(int(bps)) / Decimal(100)).quantize(Decimal("0.01"))


def _effective_rate_in_session(db, teacher_id: int, on_date: str) -> int | None:
    """Resolve the teacher's default commission rate in bps effective on a date."""
    rows = db.scalars(select(TeacherCommissionRate).where(
        TeacherCommissionRate.teacher_id == teacher_id,
    )).all()
    if not rows:
        teacher = db.get(Teacher, teacher_id)
        return teacher.commission_basis_points if teacher else None
    match = None
    for row in rows:
        if (row.effective_from <= on_date and (row.effective_to is None or row.effective_to >= on_date)
                and (match is None or row.effective_from > match.effective_from)):
            match = row
    return match.commission_basis_points if match else None


def effective_rate(teacher_id: int, on_date: str | None = None) -> int | None:
    """Public effective-date lookup for a teacher's default commission (bps)."""
    on_date = on_date or _today()
    with SessionLocal() as db:
        if db.get(Teacher, teacher_id) is None:
            raise TeacherError("Teacher not found.")
        return _effective_rate_in_session(db, teacher_id, on_date)


def commission_history(teacher_id: int) -> list[TeacherCommissionRate]:
    with SessionLocal() as db:
        return list(db.scalars(select(TeacherCommissionRate).where(
            TeacherCommissionRate.teacher_id == teacher_id,
        ).order_by(TeacherCommissionRate.effective_from.desc())).all())


def _offering_rate_total(db, offering_id: int, valid_from: str, valid_to: str | None,
                         exclude_assignment_id: int | None = None,
                         pending_teacher_id: int | None = None,
                         pending_rate_bps: int | None = None) -> int:
    """Return the PEAK combined effective commission bps across the date range.

    Evaluates every assignment boundary and every teacher default commission
    rate-change date inside the overlapping window so a mid-year rate hike can
    never silently push combined offering commission past 100%.
    """
    rows = db.scalars(select(OfferingTeacherAssignment).where(
        OfferingTeacherAssignment.offering_id == offering_id,
        OfferingTeacherAssignment.status == "Active",
    )).all()
    overlapping = [
        row for row in rows
        if (exclude_assignment_id is None or row.assignment_id != exclude_assignment_id)
        and _dates_overlap(valid_from, valid_to, row.valid_from, row.valid_to)
    ]
    window_end = valid_to or "9999-12-31"
    breakpoints = {valid_from}
    teacher_ids = {row.teacher_id for row in overlapping if row.commission_basis_points is None}
    if pending_teacher_id is not None and pending_rate_bps is None:
        teacher_ids.add(pending_teacher_id)
    for row in overlapping:
        if row.valid_from >= valid_from and row.valid_from <= window_end:
            breakpoints.add(row.valid_from)
        if row.valid_to is not None:
            next_day = (date.fromisoformat(row.valid_to) + timedelta(days=1)).isoformat()
            if valid_from <= next_day <= window_end:
                breakpoints.add(next_day)
    # Also consider active legacy TeacherAssignment overlaps on enrollments of this offering.
    assigned_teacher_ids = {row.teacher_id for row in overlapping}
    if pending_teacher_id is not None:
        assigned_teacher_ids.add(pending_teacher_id)
    legacy_candidates = db.scalars(
        select(TeacherAssignment)
        .join(Enrollment, Enrollment.enrollment_id == TeacherAssignment.enrollment_id)
        .where(Enrollment.class_id == offering_id)
    ).all()
    legacy_rows: list[TeacherAssignment] = []
    for leg in legacy_candidates:
        if leg.teacher_id in assigned_teacher_ids:
            continue
        if _dates_overlap(valid_from, valid_to, leg.assigned_from, leg.assigned_to):
            legacy_rows.append(leg)
            if leg.commission_basis_points is None:
                teacher_ids.add(leg.teacher_id)
            if valid_from <= leg.assigned_from <= window_end:
                breakpoints.add(leg.assigned_from)
            if leg.assigned_to is not None:
                next_day = (date.fromisoformat(leg.assigned_to) + timedelta(days=1)).isoformat()
                if valid_from <= next_day <= window_end:
                    breakpoints.add(next_day)
    if teacher_ids:
        rates = db.scalars(select(TeacherCommissionRate).where(
            TeacherCommissionRate.teacher_id.in_(teacher_ids)
        )).all()
        for rate_row in rates:
            if valid_from <= rate_row.effective_from <= window_end:
                breakpoints.add(rate_row.effective_from)
    peak = 0
    for day in sorted(breakpoints):
        day_total = 0
        for row in overlapping:
            if row.valid_from <= day and (row.valid_to is None or row.valid_to >= day):
                if row.commission_basis_points is not None:
                    day_total += row.commission_basis_points
                else:
                    day_total += _effective_rate_in_session(db, row.teacher_id, day) or 0
        for leg in legacy_rows:
            if leg.assigned_from <= day and (leg.assigned_to is None or leg.assigned_to >= day):
                if leg.commission_basis_points is not None:
                    day_total += leg.commission_basis_points
                else:
                    day_total += _effective_rate_in_session(db, leg.teacher_id, day) or 0
        if pending_teacher_id is not None:
            day_total += (
                pending_rate_bps
                if pending_rate_bps is not None
                else (_effective_rate_in_session(db, pending_teacher_id, day) or 0)
            )
        peak = max(peak, day_total)
    return peak


def set_teacher_commission(teacher_id: int, commission_percent, effective_from: str | None = None,
                           reason: str | None = None, actor: str | None = None) -> int:
    """Record an effective-dated default commission percentage for a teacher."""
    bps = bps_from_percent(commission_percent)
    if bps is None:
        raise TeacherError("Commission percent is required.")
    start = _parse_date(effective_from or _today(), "Effective date").isoformat()
    try:
        with SessionLocal.begin() as db:
            return _set_commission_in_session(db, teacher_id, bps, start, reason, actor)
    except IntegrityError as exc:
        raise TeacherError("A commission rate already exists for this teacher and effective date.") from exc


def _set_commission_in_session(db, teacher_id: int, bps: int, effective_from: str,
                               reason: str | None, actor: str | None) -> int:
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        raise TeacherError("Teacher not found.")
    duplicate = db.scalar(select(TeacherCommissionRate.rate_id).where(
        TeacherCommissionRate.teacher_id == teacher_id,
        TeacherCommissionRate.effective_from == effective_from,
    ))
    if duplicate:
        raise TeacherError("A commission rate already exists for this teacher and effective date.")
    prior = db.scalars(select(TeacherCommissionRate).where(
        TeacherCommissionRate.teacher_id == teacher_id,
        TeacherCommissionRate.effective_from < effective_from,
    ).order_by(TeacherCommissionRate.effective_from.desc())).first()
    if prior and (prior.effective_to is None or prior.effective_to >= effective_from):
        end = date.fromisoformat(effective_from) - timedelta(days=1)
        if end.isoformat() < prior.effective_from:
            raise TeacherError("Effective date conflicts with the current rate history.")
        prior.effective_to = end.isoformat()
    # A future-effective default rate must not push any offering over 100%.
    assignments = db.scalars(select(OfferingTeacherAssignment).where(
        OfferingTeacherAssignment.teacher_id == teacher_id,
        OfferingTeacherAssignment.status == "Active",
        OfferingTeacherAssignment.commission_basis_points.is_(None),
    )).all()
    for assignment in assignments:
        if assignment.valid_to is not None and assignment.valid_to < effective_from:
            continue
        check_start = max(assignment.valid_from, effective_from)
        peak = _offering_rate_total(
            db,
            assignment.offering_id,
            check_start,
            assignment.valid_to,
            exclude_assignment_id=assignment.assignment_id,
            pending_teacher_id=teacher_id,
            pending_rate_bps=bps,
        )
        if peak > 10000:
            raise TeacherError(
                "The total active commission for an offering would exceed 100%; "
                "lower another teacher's rate first (rates are never redistributed automatically)."
            )
    row = TeacherCommissionRate(
        teacher_id=teacher_id, commission_basis_points=bps, effective_from=effective_from,
        effective_to=None, reason=(reason or "").strip() or None, created_at=_now(),
        created_by=(actor or "Administrator").strip() or "Administrator",
    )
    db.add(row)
    db.flush()
    current = _effective_rate_in_session(db, teacher_id, _today())
    if current is not None:
        teacher.commission_basis_points = current
    teacher.updated_at = _now()
    _audit(db, "SET_TEACHER_COMMISSION", "teacher_commission_rates", row.rate_id, actor,
           f"teacher={teacher_id}; {bps} bps from {effective_from}" + (f"; {reason}" if reason else ""))
    return row.rate_id


# ---------------------------------------------------------------- teacher registry
def _next_teacher_code(db) -> str:
    codes = db.scalars(select(Teacher.teacher_code).where(
        Teacher.teacher_code.like(TEACHER_CODE_PREFIX + "%")
    )).all()
    numbers = []
    for code in codes:
        suffix = code[len(TEACHER_CODE_PREFIX):]
        if suffix.isdigit():
            numbers.append(int(suffix))
    return f"{TEACHER_CODE_PREFIX}{max(numbers, default=0) + 1:04d}"


def _validate_teacher_data(data: dict) -> tuple[dict, int | None]:
    try:
        validated = TeacherInput.model_validate(data)
    except Exception as exc:  # pydantic ValidationError
        errors = getattr(exc, "errors", list)()
        message = errors[0]["msg"] if errors else str(exc)
        raise TeacherError(message) from exc
    payload = validated.model_dump(mode="json")
    commission = validated.commission_percent
    bps = bps_from_percent(commission) if commission is not None else None
    payload.pop("commission_percent", None)
    return payload, bps


def create_teacher(data: dict, actor: str | None = None) -> tuple[int, str]:
    """Register a teacher with an automatic unique code (TCH-0001, TCH-0002, ...)."""
    payload, bps = _validate_teacher_data(data)
    now = _now()
    for _attempt in range(5):
        try:
            with SessionLocal.begin() as db:
                code = _next_teacher_code(db)
                teacher = Teacher(teacher_code=code, status="Active", created_at=now, updated_at=now,
                                  commission_basis_points=bps, **payload)
                db.add(teacher)
                db.flush()
                if bps is not None:
                    db.add(TeacherCommissionRate(
                        teacher_id=teacher.teacher_id, commission_basis_points=bps,
                        effective_from=payload.get("joining_date") or _today(), effective_to=None,
                        reason="Initial commission percentage", created_at=now,
                        created_by=(actor or "Administrator").strip() or "Administrator",
                    ))
                _audit(db, "CREATE_TEACHER", "teachers", teacher.teacher_id, actor,
                       f"{code}: {payload['first_name']} {payload.get('last_name') or ''}".strip())
                return teacher.teacher_id, code
        except IntegrityError:
            continue
    raise TeacherError("Could not allocate a unique teacher code; please retry.")


def update_teacher(teacher_id: int, data: dict, actor: str | None = None,
                   commission_effective_from: str | None = None,
                   commission_reason: str | None = None) -> None:
    with SessionLocal() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher:
            raise TeacherError("Teacher not found.")
        merged = {
            "first_name": teacher.first_name, "last_name": teacher.last_name,
            "father_name": teacher.father_name, "specialty": teacher.specialty,
            "phone": teacher.phone, "email": teacher.email, "address": teacher.address,
            "gender": teacher.gender, "date_of_birth": teacher.date_of_birth,
            "national_id": teacher.national_id, "province": teacher.province,
            "district": teacher.district, "education_level": teacher.education_level,
            "employment_type": teacher.employment_type,
            "salary_type": getattr(teacher, "salary_type", None) or "COMMISSION",
            "emergency_contact_name": teacher.emergency_contact_name,
            "emergency_contact_phone": teacher.emergency_contact_phone,
            "notes": teacher.notes, "joining_date": teacher.joining_date,
        }
        merged.update(data)
        payload, bps = _validate_teacher_data(merged)
    try:
        with SessionLocal.begin() as db:
            teacher = db.get(Teacher, teacher_id)
            if not teacher:
                raise TeacherError("Teacher not found.")
            for key, value in payload.items():
                setattr(teacher, key, value)
            teacher.updated_at = _now()
            if bps is not None:
                effective = commission_effective_from or _today()
                current = _effective_rate_in_session(db, teacher_id, effective)
                if current != bps:
                    _set_commission_in_session(db, teacher_id, bps, effective, commission_reason, actor)
            _audit(db, "UPDATE_TEACHER", "teachers", teacher_id, actor)
    except IntegrityError as exc:
        raise TeacherError("The record conflicts with a database constraint.") from exc


def set_teacher_status(teacher_id: int, status: str, actor: str | None = None) -> None:
    if status not in {"Active", "Inactive"}:
        raise TeacherError("Status must be Active or Inactive.")
    with SessionLocal.begin() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher:
            raise TeacherError("Teacher not found.")
        teacher.status = status
        teacher.updated_at = _now()
        _audit(db, "SET_TEACHER_STATUS", "teachers", teacher_id, actor, status)


def get_teacher(teacher_id: int) -> Teacher | None:
    with SessionLocal() as db:
        return db.get(Teacher, teacher_id)


def list_teachers(include_inactive: bool = True, query: str | None = None) -> list[Teacher]:
    with SessionLocal() as db:
        stmt = select(Teacher)
        if not include_inactive:
            stmt = stmt.where(Teacher.status == "Active")
        if query:
            needle = f"%{query.strip().lower()}%"
            stmt = stmt.where(
                func.lower(Teacher.teacher_code).like(needle)
                | func.lower(Teacher.first_name).like(needle)
                | func.lower(func.coalesce(Teacher.last_name, "")).like(needle)
                | func.lower(func.coalesce(Teacher.father_name, "")).like(needle)
                | func.lower(func.coalesce(Teacher.phone, "")).like(needle)
            )
        return list(db.scalars(stmt.order_by(Teacher.teacher_code)).all())


def teacher_profile(teacher_id: int) -> dict:
    """Assemble a complete DB-backed profile for the profile window and reports."""
    with SessionLocal() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher:
            raise TeacherError("Teacher not found.")
        rates = list(db.scalars(select(TeacherCommissionRate).where(
            TeacherCommissionRate.teacher_id == teacher_id
        ).order_by(TeacherCommissionRate.effective_from.desc())).all())
        qualifications = list(db.scalars(select(TeacherQualification).where(
            TeacherQualification.teacher_id == teacher_id
        ).order_by(TeacherQualification.start_year.desc().nullslast(), TeacherQualification.qualification_id.desc())).all())
        documents = list(db.scalars(select(TeacherDocument).where(
            TeacherDocument.teacher_id == teacher_id
        ).order_by(TeacherDocument.document_id.desc())).all())
        assignments = _assignment_rows(db, teacher_id=teacher_id)
        attendance = list(db.scalars(select(TeacherAttendance).where(
            TeacherAttendance.teacher_id == teacher_id
        ).order_by(TeacherAttendance.attendance_date.desc(), TeacherAttendance.attendance_id.desc())).all())
        leaves = list(db.scalars(select(TeacherLeave).where(
            TeacherLeave.teacher_id == teacher_id
        ).order_by(TeacherLeave.start_date.desc(), TeacherLeave.leave_id.desc())).all())
        return {
            "teacher": teacher,
            "current_commission_bps": _effective_rate_in_session(db, teacher_id, _today()),
            "commission_rates": rates,
            "qualifications": qualifications,
            "documents": documents,
            "assignments": assignments,
            "attendance": attendance,
            "leaves": leaves,
        }


# ---------------------------------------------------------------- qualifications
def add_qualification(teacher_id: int, title: str, institution: str | None = None,
                      field_of_study: str | None = None, level: str | None = None,
                      start_year: int | None = None, end_year: int | None = None,
                      grade: str | None = None, certificate_no: str | None = None,
                      notes: str | None = None, actor: str | None = None) -> int:
    title = (title or "").strip()
    if not title:
        raise TeacherError("Qualification title is required.")
    for year_value, label in ((start_year, "Start year"), (end_year, "End year")):
        if year_value is not None and not 1900 <= int(year_value) <= 2100:
            raise TeacherError(f"{label} must be between 1900 and 2100.")
    if start_year is not None and end_year is not None and int(end_year) < int(start_year):
        raise TeacherError("End year cannot be before the start year.")
    now = _now()
    with SessionLocal.begin() as db:
        if db.get(Teacher, teacher_id) is None:
            raise TeacherError("Teacher not found.")
        row = TeacherQualification(
            teacher_id=teacher_id, title=title, institution=(institution or "").strip() or None,
            field_of_study=(field_of_study or "").strip() or None, level=(level or "").strip() or None,
            start_year=int(start_year) if start_year is not None else None,
            end_year=int(end_year) if end_year is not None else None,
            grade=(grade or "").strip() or None, certificate_no=(certificate_no or "").strip() or None,
            notes=(notes or "").strip() or None, created_at=now, updated_at=now,
        )
        db.add(row)
        db.flush()
        _audit(db, "ADD_TEACHER_QUALIFICATION", "teacher_qualifications", row.qualification_id, actor,
               f"teacher={teacher_id}; {title}")
        return row.qualification_id


def delete_qualification(qualification_id: int, actor: str | None = None) -> None:
    with SessionLocal.begin() as db:
        row = db.get(TeacherQualification, qualification_id)
        if not row:
            raise TeacherError("Qualification not found.")
        teacher_id = row.teacher_id
        db.delete(row)
        _audit(db, "DELETE_TEACHER_QUALIFICATION", "teacher_qualifications", qualification_id, actor,
               f"teacher={teacher_id}")


def list_qualifications(teacher_id: int | None = None) -> list[TeacherQualification]:
    with SessionLocal() as db:
        stmt = select(TeacherQualification)
        if teacher_id is not None:
            stmt = stmt.where(TeacherQualification.teacher_id == teacher_id)
        return list(db.scalars(stmt.order_by(TeacherQualification.qualification_id)).all())


# ---------------------------------------------------------------- documents
def add_document(teacher_id: int, source_path: str | Path, document_type: str, title: str,
                 notes: str | None = None, actor: str | None = None) -> int:
    document_type = (document_type or "").upper()
    if document_type not in DOCUMENT_TYPES:
        raise TeacherError("Choose a valid document type.")
    title = (title or "").strip()
    if not title:
        raise TeacherError("Document title is required.")
    source = Path(source_path)
    if not source.is_file():
        raise TeacherError("Selected document file does not exist.")
    size = source.stat().st_size
    if size <= 0:
        raise TeacherError("Selected document file is empty.")
    if size > MAX_DOCUMENT_BYTES:
        raise TeacherError("Document is too large (maximum 20 MB).")
    root = TEACHER_DOC_ROOT.resolve()
    root.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower() if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", source.suffix.lower()) else ""
    filename = f"teacher-{teacher_id}-{uuid4().hex}{suffix}"
    destination = (root / filename).resolve()
    if root not in destination.parents:
        raise TeacherError("Invalid document destination.")
    data = source.read_bytes()
    destination.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    relative = destination.relative_to(DATA_DIR.resolve()).as_posix()
    mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    try:
        with SessionLocal.begin() as db:
            if db.get(Teacher, teacher_id) is None:
                raise TeacherError("Teacher not found.")
            row = TeacherDocument(
                teacher_id=teacher_id, document_type=document_type, title=title,
                file_path=relative, original_name=source.name[:255], mime_type=mime,
                size_bytes=size, file_hash=digest, uploaded_at=_now(),
                uploaded_by=(actor or "Administrator").strip() or "Administrator",
                notes=(notes or "").strip() or None,
            )
            db.add(row)
            db.flush()
            _audit(db, "ADD_TEACHER_DOCUMENT", "teacher_documents", row.document_id, actor,
                   f"teacher={teacher_id}; {title}")
            return row.document_id
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def list_documents(teacher_id: int | None = None) -> list[TeacherDocument]:
    with SessionLocal() as db:
        stmt = select(TeacherDocument)
        if teacher_id is not None:
            stmt = stmt.where(TeacherDocument.teacher_id == teacher_id)
        return list(db.scalars(stmt.order_by(TeacherDocument.document_id.desc())).all())


def document_path(document_id: int) -> Path:
    with SessionLocal() as db:
        row = db.get(TeacherDocument, document_id)
        if not row:
            raise TeacherError("Document not found.")
        relative = row.file_path
    resolved = (DATA_DIR.resolve() / relative).resolve()
    root = TEACHER_DOC_ROOT.resolve()
    if root not in resolved.parents:
        raise TeacherError("Document path is outside the managed folder.")
    if not resolved.is_file():
        raise TeacherError("Document file is missing on disk.")
    return resolved


def delete_document(document_id: int, actor: str | None = None) -> None:
    with SessionLocal.begin() as db:
        row = db.get(TeacherDocument, document_id)
        if not row:
            raise TeacherError("Document not found.")
        teacher_id, relative = row.teacher_id, row.file_path
        db.delete(row)
        _audit(db, "DELETE_TEACHER_DOCUMENT", "teacher_documents", document_id, actor,
               f"teacher={teacher_id}")
    resolved = (DATA_DIR.resolve() / relative).resolve()
    if TEACHER_DOC_ROOT.resolve() in resolved.parents:
        resolved.unlink(missing_ok=True)


# ---------------------------------------------------------------- assignments
def _dates_overlap(a_start: str, a_end: str | None, b_start: str, b_end: str | None) -> bool:
    return (a_end is None or b_start <= a_end) and (b_end is None or a_start <= b_end)


def _times_overlap(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start < b_end and b_start < a_end


def assign_teacher(offering_id: int, teacher_id: int, valid_from: str, valid_to: str | None = None,
                   commission_percent=None, confirmed_by: str = "Administrator",
                   override_reason: str | None = None) -> int:
    """Assign a teacher to an offering for a date range with an optional rate override.

    Multiple teachers may be assigned to one offering at the same time; the sum
    of the active effective commission rates for an offering must stay within
    100% (10000 bps) and is rejected rather than redistributed automatically.
    """
    start = _parse_date(valid_from, "Assignment start")
    end = _parse_date(valid_to, "Assignment end") if valid_to else None
    if end and end < start:
        raise TeacherError("Assignment end cannot precede start.")
    confirmer = (confirmed_by or "").strip()
    if not confirmer:
        raise TeacherError("Confirmed by is required.")
    override_bps = bps_from_percent(commission_percent)
    try:
        with SessionLocal.begin() as db:
            offering = db.get(ClassOffering, offering_id)
            teacher = db.get(Teacher, teacher_id)
            if not offering or not offering.is_active:
                raise TeacherError("Active Offering is required.")
            if not teacher or teacher.status != "Active":
                raise TeacherError("An active Teacher is required.")
            existing = db.scalars(select(OfferingTeacherAssignment).where(
                OfferingTeacherAssignment.offering_id == offering_id,
                OfferingTeacherAssignment.teacher_id == teacher_id,
                OfferingTeacherAssignment.status == "Active",
            )).all()
            if any(_dates_overlap(start.isoformat(), end.isoformat() if end else None,
                                  row.valid_from, row.valid_to) for row in existing):
                raise TeacherError("This teacher is already assigned to the offering for overlapping dates.")
            ours = db.scalars(select(OfferingSchedule).where(
                OfferingSchedule.offering_id == offering_id, OfferingSchedule.status == "Active")).all()
            other_assignments = db.scalars(select(OfferingTeacherAssignment).where(
                OfferingTeacherAssignment.teacher_id == teacher_id,
                OfferingTeacherAssignment.status == "Active")).all()
            for assignment in other_assignments:
                if not _dates_overlap(start.isoformat(), end.isoformat() if end else None,
                                      assignment.valid_from, assignment.valid_to):
                    continue
                theirs = db.scalars(select(OfferingSchedule).where(
                    OfferingSchedule.offering_id == assignment.offering_id,
                    OfferingSchedule.status == "Active")).all()
                if any(a.weekday == b.weekday and _dates_overlap(a.valid_from, a.valid_to, b.valid_from, b.valid_to)
                       and _times_overlap(a.start_time, a.end_time, b.start_time, b.end_time)
                       for a in ours for b in theirs):
                    raise TeacherError("Teacher has a conflicting schedule in another Offering.")
            new_rate = override_bps if override_bps is not None else (
                _effective_rate_in_session(db, teacher_id, start.isoformat()) or 0)
            peak = _offering_rate_total(
                db, offering_id, start.isoformat(),
                end.isoformat() if end else None,
                pending_teacher_id=teacher_id,
                pending_rate_bps=override_bps,
            )
            if peak > 10000:
                raise TeacherError(
                    "The total active commission for this offering would exceed 100%; "
                    "lower another teacher's rate first (rates are never redistributed automatically)."
                )
            if (override_bps is not None
                    and override_bps != (_effective_rate_in_session(db, teacher_id, start.isoformat()) or 0)
                    and not (override_reason or "").strip()):
                override_reason = "Individual assignment commission rate"
            row = OfferingTeacherAssignment(
                offering_id=offering_id, teacher_id=teacher_id, valid_from=start.isoformat(),
                valid_to=end.isoformat() if end else None, status="Active", confirmed_at=_now(),
                confirmed_by=confirmer, override_reason=(override_reason or "").strip() or None,
                commission_basis_points=override_bps,
            )
            db.add(row)
            db.flush()
            _audit(db, "CONFIRM_OFFERING_TEACHER", "offering_teacher_assignments", row.assignment_id,
                   confirmer, f"teacher={teacher_id}; offering={offering_id}; rate={new_rate} bps")
            return row.assignment_id
    except IntegrityError as exc:
        raise TeacherError("An assignment with this teacher and start date already exists.") from exc


def _assignment_rows(db, teacher_id: int | None = None, offering_id: int | None = None,
                     active_only: bool = False, on_date: str | None = None) -> list[dict]:
    stmt = (select(OfferingTeacherAssignment, Teacher, ClassOffering)
            .join(Teacher, Teacher.teacher_id == OfferingTeacherAssignment.teacher_id)
            .join(ClassOffering, ClassOffering.class_id == OfferingTeacherAssignment.offering_id))
    if teacher_id is not None:
        stmt = stmt.where(OfferingTeacherAssignment.teacher_id == teacher_id)
    if offering_id is not None:
        stmt = stmt.where(OfferingTeacherAssignment.offering_id == offering_id)
    if active_only:
        stmt = stmt.where(OfferingTeacherAssignment.status == "Active")
    if on_date:
        stmt = stmt.where(OfferingTeacherAssignment.valid_from <= on_date,
                          (OfferingTeacherAssignment.valid_to.is_(None))
                          | (OfferingTeacherAssignment.valid_to >= on_date))
    rows = db.execute(stmt.order_by(OfferingTeacherAssignment.valid_from.desc(),
                                    OfferingTeacherAssignment.assignment_id.desc())).all()
    result = []
    for assignment, teacher, offering in rows:
        anchor = max(assignment.valid_from, _today()) if assignment.valid_to is None or assignment.valid_to >= _today() else assignment.valid_from
        override = assignment.commission_basis_points
        effective = override if override is not None else _effective_rate_in_session(db, teacher.teacher_id, anchor)
        result.append({
            "assignment": assignment, "teacher": teacher, "offering": offering,
            "override_bps": override, "effective_bps": effective,
            "uses_default_rate": override is None,
        })
    return result


def list_assignments(teacher_id: int | None = None, offering_id: int | None = None,
                     active_only: bool = False) -> list[dict]:
    with SessionLocal() as db:
        return _assignment_rows(db, teacher_id, offering_id, active_only)


def update_assignment_rate(assignment_id: int, commission_percent=None,
                           reason: str | None = None, actor: str | None = None) -> None:
    """Set or clear the individual commission override of one active assignment.

    The offering-level 100% ceiling is re-validated; rates of other teachers
    are never changed automatically.
    """
    override_bps = bps_from_percent(commission_percent)
    with SessionLocal.begin() as db:
        row = db.get(OfferingTeacherAssignment, assignment_id)
        if not row:
            raise TeacherError("Assignment not found.")
        if row.status != "Active":
            raise TeacherError("Only an active assignment can change its commission rate.")
        peak = _offering_rate_total(
            db,
            row.offering_id,
            row.valid_from,
            row.valid_to,
            exclude_assignment_id=assignment_id,
            pending_teacher_id=row.teacher_id,
            pending_rate_bps=override_bps,
        )
        if peak > 10000:
            raise TeacherError(
                "The total active commission for this offering would exceed 100%; "
                "lower another teacher's rate first (rates are never redistributed automatically)."
            )
        row.commission_basis_points = override_bps
        if (reason or "").strip():
            row.override_reason = reason.strip()
        elif override_bps is not None:
            row.override_reason = row.override_reason or "Individual assignment commission rate"
        _audit(db, "SET_ASSIGNMENT_COMMISSION", "offering_teacher_assignments", assignment_id, actor,
               f"override={override_bps if override_bps is not None else 'default'}")


def end_assignment(assignment_id: int, valid_to: str, actor: str | None = None,
                   reason: str | None = None) -> None:
    end = _parse_date(valid_to, "Assignment end")
    with SessionLocal.begin() as db:
        row = db.get(OfferingTeacherAssignment, assignment_id)
        if not row:
            raise TeacherError("Assignment not found.")
        if end.isoformat() < row.valid_from:
            raise TeacherError("Assignment end cannot precede start.")
        row.valid_to = end.isoformat()
        if reason:
            row.override_reason = (reason or "").strip() or row.override_reason
        _audit(db, "END_OFFERING_TEACHER_ASSIGNMENT", "offering_teacher_assignments", assignment_id,
               actor, f"valid_to={row.valid_to}" + (f"; {reason}" if reason else ""))


def set_assignment_status(assignment_id: int, status: str, actor: str | None = None,
                          reason: str | None = None) -> None:
    if status not in {"Active", "Inactive"}:
        raise TeacherError("Assignment status must be Active or Inactive.")
    with SessionLocal.begin() as db:
        row = db.get(OfferingTeacherAssignment, assignment_id)
        if not row:
            raise TeacherError("Assignment not found.")
        row.status = status
        _audit(db, "SET_OFFERING_TEACHER_STATUS", "offering_teacher_assignments", assignment_id,
               actor, status + (f"; {reason}" if reason else ""))


def offering_rate_total(offering_id: int, on_date: str | None = None) -> int:
    """Return total active commission bps for an offering on a date."""
    day = on_date or _today()
    with SessionLocal() as db:
        rows = db.scalars(select(OfferingTeacherAssignment).where(
            OfferingTeacherAssignment.offering_id == offering_id,
            OfferingTeacherAssignment.status == "Active",
            OfferingTeacherAssignment.valid_from <= day,
            (OfferingTeacherAssignment.valid_to.is_(None)) | (OfferingTeacherAssignment.valid_to >= day),
        )).all()
        total = 0
        for row in rows:
            total += row.commission_basis_points if row.commission_basis_points is not None else (
                _effective_rate_in_session(db, row.teacher_id, day) or 0)
        return total


# ---------------------------------------------------------------- attendance
def record_attendance(teacher_id: int, attendance_date: str, status: str,
                      remarks: str | None = None, actor: str | None = None,
                      *, offering_id: int | None = None) -> int:
    """Create or update the single attendance row for a teacher and date.

    Attendance is recorded independently and never changes commission or salary
    figures automatically (policy fines are preview-only unless approved manually
    as an explicit salary adjustment, preventing duplicate deductions).
    """
    from app.administrator_service import current_session

    day = _parse_date(attendance_date, "Attendance date").isoformat()
    status = (status or "").upper()
    if status not in ATTENDANCE_STATUSES:
        raise TeacherError("Choose a valid attendance status.")
    if day > _today():
        raise TeacherError("Attendance cannot be recorded for a future date.")
    sess = current_session()
    actor_name = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    admin_id = sess.admin_id if sess else None
    now = _now()
    with SessionLocal.begin() as db:
        if db.get(Teacher, teacher_id) is None:
            raise TeacherError("Teacher not found.")
        if offering_id is not None and db.get(ClassOffering, offering_id) is None:
            raise TeacherError("Class offering not found.")
        row = db.scalar(select(TeacherAttendance).where(
            TeacherAttendance.teacher_id == teacher_id,
            TeacherAttendance.attendance_date == day,
        ))
        if row:
            row.status = status
            row.remarks = (remarks or "").strip() or None
            if offering_id is not None:
                row.offering_id = offering_id
            row.recorded_by = actor_name
            row.recorded_by_admin_id = admin_id
            row.updated_at = now
            action = "UPDATE_TEACHER_ATTENDANCE"
        else:
            row = TeacherAttendance(
                teacher_id=teacher_id,
                offering_id=offering_id,
                attendance_date=day,
                status=status,
                remarks=(remarks or "").strip() or None,
                recorded_by=actor_name,
                recorded_by_admin_id=admin_id,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            action = "RECORD_TEACHER_ATTENDANCE"
        db.flush()
        _audit(db, action, "teacher_attendance", row.attendance_id, actor_name,
               f"teacher={teacher_id}; {day}: {status}")
        return row.attendance_id


def correct_teacher_attendance(
    attendance_id: int,
    new_status: str,
    reason: str,
    remarks: str | None = None,
    actor: str | None = None,
) -> int:
    """Correct a teacher attendance row with mandatory reason and append-only history."""
    from app.administrator_service import current_session
    from app.exam_models import AttendanceCorrection

    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise TeacherError("A reason is required to correct teacher attendance.")
    code = (new_status or "").strip().upper()
    if code not in ATTENDANCE_STATUSES:
        raise TeacherError("Choose a valid attendance status.")
    sess = current_session()
    actor_name = (actor or (sess.username if sess else "Administrator")).strip() or "Administrator"
    admin_id = sess.admin_id if sess else None
    with SessionLocal.begin() as db:
        row = db.get(TeacherAttendance, attendance_id)
        if row is None:
            raise TeacherError("Teacher attendance record not found.")
        old_status = row.status
        old_remarks = row.remarks
        new_remarks = old_remarks if remarks is None else ((remarks or "").strip() or None)
        now = _now()
        corr = AttendanceCorrection(
            attendance_kind="TEACHER",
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
        _audit(db, "CORRECT_TEACHER_ATTENDANCE", "teacher_attendance", attendance_id, actor_name,
               f"{old_status} -> {code}: {cleaned_reason}")
        return corr.correction_id


def record_bulk_attendance(
    entries: list[dict],
    attendance_date: str,
    actor: str | None = None,
) -> int:
    """Atomically save daily attendance for multiple teachers."""
    day = _parse_date(attendance_date, "Attendance date").isoformat()
    if day > _today():
        raise TeacherError("Attendance cannot be recorded for a future date.")
    if not entries:
        raise TeacherError("Add at least one teacher attendance entry.")
    seen: set[int] = set()
    validated: list[tuple[int, str, str | None]] = []
    for entry in entries:
        teacher_id = int(entry["teacher_id"])
        if teacher_id in seen:
            raise TeacherError("Duplicate teacher in roll call batch.")
        seen.add(teacher_id)
        status = (entry.get("status") or "").strip().upper()
        if status not in ATTENDANCE_STATUSES:
            raise TeacherError("Choose a valid attendance status.")
        validated.append((teacher_id, status, entry.get("remarks")))
    with SessionLocal.begin() as db:
        for teacher_id, status, remarks in validated:
            if db.get(Teacher, teacher_id) is None:
                raise TeacherError("Teacher not found.")
            row = db.scalar(select(TeacherAttendance).where(
                TeacherAttendance.teacher_id == teacher_id,
                TeacherAttendance.attendance_date == day,
            ))
            cleaned = (remarks or "").strip() or None
            if row:
                row.status = status
                row.remarks = cleaned
                action = "UPDATE_TEACHER_ATTENDANCE"
            else:
                row = TeacherAttendance(
                    teacher_id=teacher_id,
                    attendance_date=day,
                    status=status,
                    remarks=cleaned,
                    created_at=_now(),
                )
                db.add(row)
                action = "RECORD_TEACHER_ATTENDANCE"
            db.flush()
            _audit(db, action, "teacher_attendance", row.attendance_id, actor,
                   f"teacher={teacher_id}; {day}: {status}")
    return len(validated)


def delete_attendance(
    attendance_id: int,
    actor: str | None = None,
    reason: str | None = None,
) -> None:
    """Delete a teacher attendance row and record the deletion in the audit log."""
    with SessionLocal.begin() as db:
        row = db.get(TeacherAttendance, attendance_id)
        if row is None:
            raise TeacherError("Attendance record not found.")
        detail = f"teacher={row.teacher_id}; {row.attendance_date}: {row.status}"
        if (reason or "").strip():
            detail += f"; {(reason or '').strip()}"
        db.delete(row)
        db.flush()
        _audit(db, "DELETE_TEACHER_ATTENDANCE", "teacher_attendance", attendance_id, actor, detail)


def teacher_attendance_roster_for_date(
    attendance_date: str,
    query: str | None = None,
    include_inactive: bool = False,
) -> list[dict]:
    """Return teachers paired with any saved attendance record for `attendance_date`."""
    day = _parse_date(attendance_date, "Attendance date").isoformat()
    needle = (query or "").strip()
    with SessionLocal() as db:
        stmt = (
            select(Teacher, TeacherAttendance)
            .outerjoin(
                TeacherAttendance,
                (TeacherAttendance.teacher_id == Teacher.teacher_id)
                & (TeacherAttendance.attendance_date == day),
            )
        )
        if not include_inactive:
            stmt = stmt.where(Teacher.status == "Active")
        if needle:
            pattern = f"%{needle}%"
            stmt = stmt.where(or_(
                Teacher.teacher_code.ilike(pattern),
                Teacher.first_name.ilike(pattern),
                Teacher.last_name.ilike(pattern),
            ))
        rows = db.execute(stmt.order_by(Teacher.teacher_code.asc())).all()
        return [
            {
                "teacher": teacher,
                "attendance": attendance,
                "status": attendance.status if attendance else None,
                "remarks": attendance.remarks or "" if attendance else "",
            }
            for teacher, attendance in rows
        ]


def list_attendance(teacher_id: int | None = None, start_date: str | None = None,
                    end_date: str | None = None, status: str | None = None,
                    limit: int | None = None) -> list[TeacherAttendance]:
    code = (status or "").strip().upper() or None
    if code and code not in ATTENDANCE_STATUSES:
        raise TeacherError("Choose a valid attendance status.")
    with SessionLocal() as db:
        stmt = select(TeacherAttendance)
        if teacher_id is not None:
            stmt = stmt.where(TeacherAttendance.teacher_id == teacher_id)
        if start_date:
            stmt = stmt.where(TeacherAttendance.attendance_date >= _parse_date(start_date, "Start date").isoformat())
        if end_date:
            stmt = stmt.where(TeacherAttendance.attendance_date <= _parse_date(end_date, "End date").isoformat())
        if code:
            stmt = stmt.where(TeacherAttendance.status == code)
        stmt = stmt.order_by(TeacherAttendance.attendance_date.desc(), TeacherAttendance.attendance_id.desc())
        if limit:
            stmt = stmt.limit(int(limit))
        return list(db.scalars(stmt).all())


def attendance_summary(teacher_id: int | None = None, start_date: str | None = None,
                       end_date: str | None = None) -> dict[str, int]:
    with SessionLocal() as db:
        stmt = select(TeacherAttendance.status, func.count()).group_by(TeacherAttendance.status)
        if teacher_id is not None:
            stmt = stmt.where(TeacherAttendance.teacher_id == teacher_id)
        if start_date:
            stmt = stmt.where(TeacherAttendance.attendance_date >= start_date)
        if end_date:
            stmt = stmt.where(TeacherAttendance.attendance_date <= end_date)
        counts = {status: int(count) for status, count in db.execute(stmt).all()}
        result = {status: counts.get(status, 0) for status in ATTENDANCE_STATUSES}
        result["TOTAL"] = sum(result.values())
        return result


def teacher_attendance_breakdown(
    start_date: str | None = None,
    end_date: str | None = None,
    query: str | None = None,
    include_inactive: bool = False,
) -> list[dict]:
    """Per-teacher attendance totals and `(PRESENT + LATE) / TOTAL` rate percent."""
    start = _parse_date(start_date, "Start date").isoformat() if start_date else None
    end = _parse_date(end_date, "End date").isoformat() if end_date else None
    if start and end and end < start:
        raise TeacherError("End date cannot precede start date.")
    needle = (query or "").strip()
    with SessionLocal() as db:
        t_stmt = select(Teacher)
        if not include_inactive:
            t_stmt = t_stmt.where(Teacher.status == "Active")
        if needle:
            pattern = f"%{needle}%"
            t_stmt = t_stmt.where(or_(
                Teacher.teacher_code.ilike(pattern),
                Teacher.first_name.ilike(pattern),
                Teacher.last_name.ilike(pattern),
            ))
        teachers = list(db.scalars(t_stmt.order_by(Teacher.teacher_code.asc())).all())
        c_stmt = select(TeacherAttendance.teacher_id, TeacherAttendance.status, func.count()).group_by(
            TeacherAttendance.teacher_id, TeacherAttendance.status
        )
        if start:
            c_stmt = c_stmt.where(TeacherAttendance.attendance_date >= start)
        if end:
            c_stmt = c_stmt.where(TeacherAttendance.attendance_date <= end)
        grouped: dict[int, dict[str, int]] = {}
        for tid, status_name, count in db.execute(c_stmt).all():
            grouped.setdefault(tid, {})[status_name] = int(count)
    rows = []
    for teacher in teachers:
        counts = grouped.get(teacher.teacher_id, {})
        bucket = {s: counts.get(s, 0) for s in ATTENDANCE_STATUSES}
        total = sum(bucket.values())
        attended = bucket["PRESENT"] + bucket["LATE"]
        bucket["TOTAL"] = total
        bucket["RATE_PERCENT"] = round((attended * 100.0) / total, 1) if total > 0 else 0.0
        rows.append({"teacher": teacher, **bucket})
    return rows


def teacher_monthly_matrix(
    year: int,
    month: int,
    *,
    query: str | None = None,
    include_inactive: bool = False,
) -> dict:
    """Return a monthly calendar grid of teacher attendance codes (`P`/`A`/`L`/`AL`/`UA`)."""
    short_codes = {
        "PRESENT": "P",
        "ABSENT": "A",
        "LATE": "L",
        "APPROVED_LEAVE": "AL",
        "UNAPPROVED_ABSENCE": "UA",
    }
    if not (1 <= int(month) <= 12) or not (1900 <= int(year) <= 2200):
        raise TeacherError("Choose a valid year and month.")
    yr, mo = int(year), int(month)
    last_day = calendar.monthrange(yr, mo)[1]
    start = f"{yr:04d}-{mo:02d}-01"
    end = f"{yr:04d}-{mo:02d}-{last_day:02d}"
    days = [f"{yr:04d}-{mo:02d}-{d:02d}" for d in range(1, last_day + 1)]
    needle = (query or "").strip()
    with SessionLocal() as db:
        t_stmt = select(Teacher)
        if not include_inactive:
            t_stmt = t_stmt.where(Teacher.status == "Active")
        if needle:
            pattern = f"%{needle}%"
            t_stmt = t_stmt.where(or_(
                Teacher.teacher_code.ilike(pattern),
                Teacher.first_name.ilike(pattern),
                Teacher.last_name.ilike(pattern),
            ))
        teachers = list(db.scalars(t_stmt.order_by(Teacher.teacher_code.asc())).all())
        ids = [t.teacher_id for t in teachers]
        cell_map: dict[int, dict[str, str]] = {}
        if ids:
            for row in db.scalars(select(TeacherAttendance).where(
                TeacherAttendance.teacher_id.in_(ids),
                TeacherAttendance.attendance_date >= start,
                TeacherAttendance.attendance_date <= end,
            )).all():
                cell_map.setdefault(row.teacher_id, {})[row.attendance_date] = row.status
    day_present = {d: 0 for d in days}
    day_recorded = {d: 0 for d in days}
    matrix_rows = []
    for teacher in teachers:
        by_day = cell_map.get(teacher.teacher_id, {})
        codes = [short_codes.get(by_day[d], "") if d in by_day else "" for d in days]
        counts = {s: 0 for s in ATTENDANCE_STATUSES}
        for d in days:
            st = by_day.get(d)
            if st:
                counts[st] += 1
                day_recorded[d] += 1
                if st in ("PRESENT", "LATE"):
                    day_present[d] += 1
        total = sum(counts.values())
        attended = counts["PRESENT"] + counts["LATE"]
        matrix_rows.append({
            "teacher": teacher,
            "codes": codes,
            "by_day": by_day,
            **counts,
            "TOTAL": total,
            "RATE_PERCENT": round((attended * 100.0) / total, 1) if total > 0 else 0.0,
        })
    return {
        "year": yr,
        "month": mo,
        "days": days,
        "rows": matrix_rows,
        "daily_present": [day_present[d] for d in days],
        "daily_recorded": [day_recorded[d] for d in days],
    }


def teacher_low_attendance_alerts(
    *,
    threshold_percent: float = 75.0,
    min_unapproved: int = 3,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    """Flag active teachers below `threshold_percent` or with `>= min_unapproved` absences."""
    rows = teacher_attendance_breakdown(start_date=start_date, end_date=end_date, include_inactive=False)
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


# ---------------------------------------------------------------- leaves
def _leave_days(start: str, end: str) -> list[str]:
    begin, finish = date.fromisoformat(start), date.fromisoformat(end)
    count = (finish - begin).days + 1
    if count > MAX_LEAVE_DAYS:
        raise TeacherError("A leave request cannot exceed 366 days.")
    return [(begin + timedelta(days=offset)).isoformat() for offset in range(count)]


def request_leave(teacher_id: int, leave_type: str, start_date: str, end_date: str,
                  reason: str, actor: str | None = None) -> int:
    kind = (leave_type or "").upper()
    if kind not in LEAVE_TYPES:
        raise TeacherError("Choose a valid leave type.")
    start = _parse_date(start_date, "Leave start").isoformat()
    end = _parse_date(end_date, "Leave end").isoformat()
    if end < start:
        raise TeacherError("Leave end cannot precede start.")
    reason = (reason or "").strip()
    if not reason:
        raise TeacherError("Leave reason is required.")
    _leave_days(start, end)
    with SessionLocal.begin() as db:
        if db.get(Teacher, teacher_id) is None:
            raise TeacherError("Teacher not found.")
        active_leaves = list(db.scalars(select(TeacherLeave).where(
            TeacherLeave.teacher_id == teacher_id,
            TeacherLeave.status.in_(("PENDING", "APPROVED")),
        )).all())
        for existing in active_leaves:
            if not (end < existing.start_date or existing.end_date < start):
                raise TeacherError(
                    f"Leave dates overlap an existing {existing.status.lower()} request "
                    f"({existing.start_date}..{existing.end_date})."
                )
        row = TeacherLeave(teacher_id=teacher_id, leave_type=kind, start_date=start, end_date=end,
                           reason=reason, status="PENDING", requested_at=_now(),
                           requested_by=(actor or "Administrator").strip() or "Administrator")
        db.add(row)
        db.flush()
        _audit(db, "REQUEST_TEACHER_LEAVE", "teacher_leaves", row.leave_id, actor,
               f"teacher={teacher_id}; {kind} {start}..{end}")
        return row.leave_id


def decide_leave(leave_id: int, decision: str, decided_by: str, note: str | None = None) -> None:
    decision = (decision or "").upper()
    if decision not in {"APPROVED", "REJECTED"}:
        raise TeacherError("Decision must be APPROVED or REJECTED.")
    decider = (decided_by or "").strip()
    if not decider:
        raise TeacherError("Decided by is required.")
    with SessionLocal.begin() as db:
        row = db.get(TeacherLeave, leave_id)
        if not row:
            raise TeacherError("Leave request not found.")
        if row.status != "PENDING":
            raise TeacherError("Only a pending leave request can be decided.")
        row.status = decision
        row.decided_at = _now()
        row.decided_by = decider
        row.decision_note = (note or "").strip() or None
        if decision == "APPROVED":
            # Approved leave is reflected in attendance for days without a record.
            for day in _leave_days(row.start_date, row.end_date):
                exists = db.scalar(select(TeacherAttendance.attendance_id).where(
                    TeacherAttendance.teacher_id == row.teacher_id,
                    TeacherAttendance.attendance_date == day,
                ))
                if not exists:
                    db.add(TeacherAttendance(
                        teacher_id=row.teacher_id, attendance_date=day, status="APPROVED_LEAVE",
                        remarks=f"Approved leave #{leave_id}", created_at=_now(),
                    ))
        db.flush()
        _audit(db, "DECIDE_TEACHER_LEAVE", "teacher_leaves", leave_id, decider,
               f"{decision} leave #{leave_id}" + (f"; {note}" if note else ""))


def cancel_leave(leave_id: int, actor: str | None = None, note: str | None = None) -> None:
    with SessionLocal.begin() as db:
        row = db.get(TeacherLeave, leave_id)
        if not row:
            raise TeacherError("Leave request not found.")
        if row.status != "PENDING":
            raise TeacherError("Only a pending leave request can be cancelled.")
        row.status = "CANCELLED"
        row.decided_at = _now()
        row.decided_by = (actor or "Administrator").strip() or "Administrator"
        row.decision_note = (note or "").strip() or None
        _audit(db, "CANCEL_TEACHER_LEAVE", "teacher_leaves", leave_id, actor, f"leave #{leave_id}")


def list_leaves(teacher_id: int | None = None, status: str | None = None) -> list[TeacherLeave]:
    with SessionLocal() as db:
        stmt = select(TeacherLeave)
        if teacher_id is not None:
            stmt = stmt.where(TeacherLeave.teacher_id == teacher_id)
        if status:
            stmt = stmt.where(TeacherLeave.status == status.upper())
        return list(db.scalars(stmt.order_by(TeacherLeave.start_date.desc(),
                                             TeacherLeave.leave_id.desc())).all())


# ---------------------------------------------------------------- teacher photos & schedules
ALLOWED_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024


def _teacher_photo_root() -> Path:
    from app import database

    root = (Path(database.DATA_DIR) / "photos" / "teachers").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def set_teacher_photo(teacher_id: int, source_path: str | Path, actor: str | None = None) -> Path:
    """Validate and save a teacher profile photo under DATA_DIR/photos/teachers/."""
    from PIL import Image, UnidentifiedImageError

    from app import database

    src = Path(source_path)
    if not src.is_file() or src.is_symlink():
        raise TeacherError("Choose a valid photo file.")
    ext = src.suffix.lower()
    if ext not in ALLOWED_PHOTO_EXTS:
        raise TeacherError("Photo must be JPG, PNG, or WEBP.")
    if src.stat().st_size > MAX_PHOTO_BYTES:
        raise TeacherError("Photo file exceeds the 5 MB limit.")
    try:
        with Image.open(src) as img:
            img.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise TeacherError("The selected file is not a valid image.") from exc

    root = _teacher_photo_root()
    dest = (root / f"teacher-{teacher_id}-{uuid4().hex[:8]}{ext}").resolve()
    if root not in dest.parents:
        raise TeacherError("Invalid teacher photo destination.")
    dest.write_bytes(src.read_bytes())
    rel_path = dest.relative_to(Path(database.DATA_DIR).resolve()).as_posix()
    with SessionLocal.begin() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher:
            dest.unlink(missing_ok=True)
            raise TeacherError("Teacher not found.")
        old_rel = teacher.photo_path
        teacher.photo_path = rel_path
        teacher.updated_at = _now()
        _audit(db, "SET_TEACHER_PHOTO", "teachers", teacher_id, actor, f"photo={dest.name}")
    if old_rel:
        old_file = (Path(database.DATA_DIR).resolve() / old_rel).resolve()
        if root in old_file.parents and old_file.is_file():
            old_file.unlink(missing_ok=True)
    return dest


def clear_teacher_photo(teacher_id: int, actor: str | None = None) -> None:
    """Remove the teacher's current profile photo cleanly."""
    from app import database

    root = _teacher_photo_root()
    with SessionLocal.begin() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher:
            raise TeacherError("Teacher not found.")
        old_rel = teacher.photo_path
        teacher.photo_path = None
        teacher.updated_at = _now()
        _audit(db, "CLEAR_TEACHER_PHOTO", "teachers", teacher_id, actor)
    if old_rel:
        old_file = (Path(database.DATA_DIR).resolve() / old_rel).resolve()
        if root in old_file.parents and old_file.is_file():
            old_file.unlink(missing_ok=True)


def teacher_photo_path(teacher_id: int) -> Path | None:
    """Return the resolved safe filesystem path of a teacher's photo, if present."""
    from app import database

    with SessionLocal() as db:
        teacher = db.get(Teacher, teacher_id)
        if not teacher or not teacher.photo_path:
            return None
        root = (Path(database.DATA_DIR) / "photos" / "teachers").resolve()
        candidate = (Path(database.DATA_DIR).resolve() / teacher.photo_path).resolve()
        if root not in candidate.parents or not candidate.is_file():
            return None
        return candidate


def teacher_schedule(teacher_id: int, on_date: str | None = None) -> list[dict]:
    """Return weekly OfferingSchedule entries for all active assignments of a teacher."""
    from app.academic_models import Classroom, Course

    day = _parse_date(on_date, "Schedule date").isoformat() if on_date else None
    with SessionLocal() as db:
        if db.get(Teacher, teacher_id) is None:
            raise TeacherError("Teacher not found.")
        stmt = (
            select(OfferingSchedule, ClassOffering, Course, Classroom, OfferingTeacherAssignment)
            .join(OfferingTeacherAssignment,
                  OfferingTeacherAssignment.offering_id == OfferingSchedule.offering_id)
            .join(ClassOffering, ClassOffering.class_id == OfferingSchedule.offering_id)
            .join(Course, Course.course_id == ClassOffering.course_id)
            .outerjoin(Classroom, Classroom.room_id == OfferingSchedule.room_id)
            .where(
                OfferingTeacherAssignment.teacher_id == teacher_id,
                OfferingTeacherAssignment.status == "Active",
                OfferingSchedule.status == "Active",
            )
            .order_by(OfferingSchedule.weekday, OfferingSchedule.start_time)
        )
        if day:
            stmt = stmt.where(
                OfferingTeacherAssignment.valid_from <= day,
                (OfferingTeacherAssignment.valid_to.is_(None))
                | (OfferingTeacherAssignment.valid_to >= day),
                OfferingSchedule.valid_from <= day,
                (OfferingSchedule.valid_to.is_(None))
                | (OfferingSchedule.valid_to >= day),
            )
        rows = db.execute(stmt).all()
        return [
            {
                "weekday": sched.weekday,
                "start_time": sched.start_time,
                "end_time": sched.end_time,
                "offering_id": offering.class_id,
                "class_code": offering.class_code,
                "course_code": course.course_code,
                "course_name": course.course_name,
                "room_name": room.room_name if room else "",
                "valid_from": sched.valid_from,
                "valid_to": sched.valid_to or "",
                "assignment_from": assign.valid_from,
                "assignment_to": assign.valid_to or "",
            }
            for sched, offering, course, room, assign in rows
        ]
