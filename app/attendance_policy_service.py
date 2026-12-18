# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Attendance policy management and strictly read-only fine preview calculations.

Uses the existing `attendance_policies` table. Policy fine calculations NEVER
create financial charges, fee invoices, ledger entries or salary deductions
automatically.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.academic_models import (
    AttendancePolicy,
    ClassOffering,
    StudentAttendance,
    Teacher,
    TeacherAttendance,
)
from app.database import SessionLocal
from app.models import AuditLog, Enrollment, Program, Student


class AttendancePolicyError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_date(value: str, label: str = "Date") -> str:
    try:
        return date.fromisoformat((value or "").strip()).isoformat()
    except (TypeError, ValueError) as exc:
        raise AttendancePolicyError(f"{label} must use YYYY-MM-DD.") from exc


def _audit(db, action: str, record_id: int, actor: str | None, detail: dict) -> None:
    db.add(AuditLog(
        student_id=None,
        action=action,
        changed_fields=json.dumps({"entity": "attendance_policies", "id": record_id, **detail}, ensure_ascii=False),
        action_date=_now(),
        actor=(actor or "Administrator").strip() or "Administrator",
    ))


def _dates_overlap(a_start: str, a_end: str | None, b_start: str, b_end: str | None) -> bool:
    if a_end is not None and a_end < b_start:
        return False
    return b_end is None or b_end >= a_start


def minor_from_major(value: str | float | Decimal, label: str = "Amount") -> int:
    """Convert a major currency amount (e.g. '50.00') to integer minor units (puls)."""
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise AttendancePolicyError(f"{label} must be a valid non-negative number.") from exc
    if not dec.is_finite() or dec < 0:
        raise AttendancePolicyError(f"{label} cannot be negative.")
    try:
        scaled = (dec * Decimal(100)).quantize(Decimal(1))
    except (InvalidOperation, OverflowError) as exc:
        raise AttendancePolicyError(f"{label} is too large to store.") from exc
    return int(scaled)


def major_text(minor: int | None) -> str:
    return f"{Decimal(int(minor or 0)) / Decimal(100):.2f}"


MAX_SQLITE_INT = 9_223_372_036_854_775_807


def _minor_amount(value, label: str) -> int:
    """Validate an integer fine amount in minor units (puls) before storing it."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise AttendancePolicyError(f"{label} is required and must be a whole number of puls.")
    if isinstance(value, bool):
        raise AttendancePolicyError(f"{label} must be a whole number of puls.")
    try:
        if isinstance(value, int):
            amount = value
        elif isinstance(value, Decimal):
            if not value.is_finite():
                raise AttendancePolicyError(f"{label} must be a finite number.")
            amount = int(value)
        else:
            text = str(value).strip()
            try:
                amount = int(text)
            except ValueError:
                dec = Decimal(text)
                if not dec.is_finite():
                    raise AttendancePolicyError(f"{label} must be a finite number.") from None
                if dec != dec.to_integral_value():
                    raise AttendancePolicyError(
                        f"{label} must be a whole number of puls (minor units)."
                    ) from None
                amount = int(dec)
    except AttendancePolicyError:
        raise
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        raise AttendancePolicyError(f"{label} must be a whole number of puls.") from exc
    if amount < 0:
        raise AttendancePolicyError("Fine amounts cannot be negative.")
    if amount > MAX_SQLITE_INT:
        raise AttendancePolicyError(f"{label} is too large to store.")
    return amount


def _check_no_overlap(
    db, effective_from: str, effective_to: str | None, exclude_policy_id: int | None = None
) -> None:
    rows = list(db.scalars(select(AttendancePolicy)).all())
    for row in rows:
        if exclude_policy_id is not None and row.policy_id == exclude_policy_id:
            continue
        if _dates_overlap(effective_from, effective_to, row.effective_from, row.effective_to):
            existing_range = f"{row.effective_from}..{row.effective_to or 'open'}"
            raise AttendancePolicyError(
                f"Policy dates overlap existing policy #{row.policy_id} ({existing_range})."
            )


def create_policy(
    effective_from: str,
    unapproved_absence_fine_minor: int,
    late_fine_minor: int = 0,
    currency_code: str = "AFN",
    effective_to: str | None = None,
    approved_by_admin_id: int | None = None,
    actor: str | None = None,
) -> int:
    """Create an effective-dated attendance policy without overlapping existing policies."""
    start = _parse_date(effective_from, "Effective from")
    end = _parse_date(effective_to, "Effective to") if (effective_to or "").strip() else None
    if end is not None and end < start:
        raise AttendancePolicyError("Effective to date cannot precede effective from date.")
    abs_fine = _minor_amount(unapproved_absence_fine_minor, "Unapproved absence fine")
    late_fine = _minor_amount(late_fine_minor, "Late fine")
    currency = (currency_code or "AFN").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise AttendancePolicyError("Currency code must be a 3-letter ISO code (e.g. AFN).")
    try:
        with SessionLocal.begin() as db:
            _check_no_overlap(db, start, end)
            row = AttendancePolicy(
                effective_from=start,
                effective_to=end,
                unapproved_absence_fine_minor=abs_fine,
                late_fine_minor=late_fine,
                currency_code=currency,
                approved_by_admin_id=approved_by_admin_id,
                created_at=_now(),
            )
            db.add(row)
            db.flush()
            _audit(db, "CREATE_ATTENDANCE_POLICY", row.policy_id, actor, {
                "effective_from": start,
                "effective_to": end,
                "unapproved_absence_fine_minor": abs_fine,
                "late_fine_minor": late_fine,
                "currency_code": currency,
            })
            return row.policy_id
    except IntegrityError as exc:
        raise AttendancePolicyError("Could not save attendance policy due to a database constraint.") from exc


def update_policy(
    policy_id: int,
    *,
    effective_from: str | None = None,
    effective_to: str | None = None,
    clear_effective_to: bool = False,
    unapproved_absence_fine_minor: int | None = None,
    late_fine_minor: int | None = None,
    currency_code: str | None = None,
    actor: str | None = None,
) -> int:
    """Update an existing attendance policy while enforcing non-overlapping dates."""
    with SessionLocal.begin() as db:
        row = db.get(AttendancePolicy, policy_id)
        if row is None:
            raise AttendancePolicyError("Attendance policy not found.")
        start = _parse_date(effective_from, "Effective from") if effective_from is not None else row.effective_from
        if clear_effective_to:
            end = None
        elif effective_to is not None:
            end = _parse_date(effective_to, "Effective to") if effective_to.strip() else None
        else:
            end = row.effective_to
        if end is not None and end < start:
            raise AttendancePolicyError("Effective to date cannot precede effective from date.")
        abs_fine = (
            row.unapproved_absence_fine_minor if unapproved_absence_fine_minor is None
            else _minor_amount(unapproved_absence_fine_minor, "Unapproved absence fine")
        )
        late_fine = (
            row.late_fine_minor if late_fine_minor is None
            else _minor_amount(late_fine_minor, "Late fine")
        )
        currency = row.currency_code if currency_code is None else (currency_code.strip().upper())
        if len(currency) != 3 or not currency.isalpha():
            raise AttendancePolicyError("Currency code must be a 3-letter ISO code (e.g. AFN).")
        _check_no_overlap(db, start, end, exclude_policy_id=policy_id)
        row.effective_from = start
        row.effective_to = end
        row.unapproved_absence_fine_minor = abs_fine
        row.late_fine_minor = late_fine
        row.currency_code = currency
        db.flush()
        _audit(db, "UPDATE_ATTENDANCE_POLICY", row.policy_id, actor, {
            "effective_from": start,
            "effective_to": end,
            "unapproved_absence_fine_minor": abs_fine,
            "late_fine_minor": late_fine,
            "currency_code": currency,
        })
        return row.policy_id


def close_policy(policy_id: int, effective_to: str, actor: str | None = None) -> int:
    """Set the closing date (`effective_to`) on an open attendance policy."""
    return update_policy(policy_id, effective_to=effective_to, actor=actor)


def list_policies() -> list[AttendancePolicy]:
    """List all attendance policies newest first."""
    with SessionLocal() as db:
        return list(
            db.scalars(select(AttendancePolicy).order_by(AttendancePolicy.effective_from.desc())).all()
        )


def _effective_policy_from_list(policies: list[AttendancePolicy], on_date: str) -> AttendancePolicy | None:
    for policy in policies:
        if policy.effective_from <= on_date and (policy.effective_to is None or policy.effective_to >= on_date):
            return policy
    return None


def get_effective_policy(on_date: str) -> AttendancePolicy | None:
    """Return the attendance policy in effect on `on_date`, if any."""
    day = _parse_date(on_date, "Date")
    with SessionLocal() as db:
        return db.scalar(
            select(AttendancePolicy).where(
                AttendancePolicy.effective_from <= day,
                (AttendancePolicy.effective_to.is_(None)) | (AttendancePolicy.effective_to >= day),
            ).order_by(AttendancePolicy.effective_from.desc())
        )


def calculate_student_fines_preview(
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    program_id: int | None = None,
    offering_id: int | None = None,
    student_id: int | None = None,
) -> dict:
    """Read-only preview of policy fines for student `UNAPPROVED_ABSENCE` and `LATE` rows.

    Does NOT write to any fee, payment, ledger or audit table.
    """
    start = _parse_date(start_date, "Start date") if start_date else None
    end = _parse_date(end_date, "End date") if end_date else None
    if start and end and end < start:
        raise AttendancePolicyError("End date cannot precede start date.")

    with SessionLocal() as db:
        policies = list(db.scalars(select(AttendancePolicy).order_by(AttendancePolicy.effective_from.desc())).all())
        stmt = (
            select(StudentAttendance, Enrollment, Student, Program, ClassOffering)
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .where(StudentAttendance.status.in_(("UNAPPROVED_ABSENCE", "LATE")))
        )
        if program_id is not None:
            stmt = stmt.where(Enrollment.program_id == program_id)
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        if student_id is not None:
            stmt = stmt.where(Enrollment.student_id == student_id)
        if start:
            stmt = stmt.where(StudentAttendance.attendance_date >= start)
        if end:
            stmt = stmt.where(StudentAttendance.attendance_date <= end)

        buckets: dict[tuple[int, str], dict] = {}
        total_minor_by_currency: dict[str, int] = {}
        unmatched_days = 0
        for att, enrollment, student, program, offering in db.execute(stmt).all():
            policy = _effective_policy_from_list(policies, att.attendance_date)
            if policy is None:
                unmatched_days += 1
                continue
            fine = (
                policy.unapproved_absence_fine_minor
                if att.status == "UNAPPROVED_ABSENCE"
                else policy.late_fine_minor
            )
            key = (enrollment.enrollment_id, policy.currency_code)
            entry = buckets.setdefault(key, {
                "subject_type": "STUDENT",
                "id": enrollment.enrollment_id,
                "student_id": student.student_id,
                "code": student.student_code,
                "name": " ".join(p for p in (student.first_name, student.last_name or "") if p),
                "context": f"{program.program_name} / {offering.class_code}" if offering else program.program_name,
                "currency_code": policy.currency_code,
                "unapproved_absences": 0,
                "late_days": 0,
                "unapproved_fine_minor": 0,
                "late_fine_minor": 0,
                "total_fine_minor": 0,
            })
            if att.status == "UNAPPROVED_ABSENCE":
                entry["unapproved_absences"] += 1
                entry["unapproved_fine_minor"] += fine
            else:
                entry["late_days"] += 1
                entry["late_fine_minor"] += fine
            entry["total_fine_minor"] += fine
            total_minor_by_currency[policy.currency_code] = (
                total_minor_by_currency.get(policy.currency_code, 0) + fine
            )

        rows = sorted(
            (r for r in buckets.values() if r["total_fine_minor"] > 0 or r["unapproved_absences"] > 0 or r["late_days"] > 0),
            key=lambda r: (-r["total_fine_minor"], r["code"]),
        )
        return {
            "read_only_preview": True,
            "rows": rows,
            "totals_by_currency": total_minor_by_currency,
            "unmatched_days": unmatched_days,
        }


def calculate_teacher_fines_preview(
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    teacher_id: int | None = None,
) -> dict:
    """Read-only preview of policy fines for teacher `UNAPPROVED_ABSENCE` and `LATE` rows.

    Does NOT alter salaries, commissions or payroll records.
    """
    start = _parse_date(start_date, "Start date") if start_date else None
    end = _parse_date(end_date, "End date") if end_date else None
    if start and end and end < start:
        raise AttendancePolicyError("End date cannot precede start date.")

    with SessionLocal() as db:
        policies = list(db.scalars(select(AttendancePolicy).order_by(AttendancePolicy.effective_from.desc())).all())
        stmt = (
            select(TeacherAttendance, Teacher)
            .join(Teacher, Teacher.teacher_id == TeacherAttendance.teacher_id)
            .where(TeacherAttendance.status.in_(("UNAPPROVED_ABSENCE", "LATE")))
        )
        if teacher_id is not None:
            stmt = stmt.where(TeacherAttendance.teacher_id == teacher_id)
        if start:
            stmt = stmt.where(TeacherAttendance.attendance_date >= start)
        if end:
            stmt = stmt.where(TeacherAttendance.attendance_date <= end)

        buckets: dict[tuple[int, str], dict] = {}
        total_minor_by_currency: dict[str, int] = {}
        unmatched_days = 0
        for att, teacher in db.execute(stmt).all():
            policy = _effective_policy_from_list(policies, att.attendance_date)
            if policy is None:
                unmatched_days += 1
                continue
            fine = (
                policy.unapproved_absence_fine_minor
                if att.status == "UNAPPROVED_ABSENCE"
                else policy.late_fine_minor
            )
            key = (teacher.teacher_id, policy.currency_code)
            entry = buckets.setdefault(key, {
                "subject_type": "TEACHER",
                "id": teacher.teacher_id,
                "teacher_id": teacher.teacher_id,
                "code": teacher.teacher_code,
                "name": " ".join(p for p in (teacher.first_name, teacher.last_name or "") if p),
                "context": "Teacher",
                "currency_code": policy.currency_code,
                "unapproved_absences": 0,
                "late_days": 0,
                "unapproved_fine_minor": 0,
                "late_fine_minor": 0,
                "total_fine_minor": 0,
            })
            if att.status == "UNAPPROVED_ABSENCE":
                entry["unapproved_absences"] += 1
                entry["unapproved_fine_minor"] += fine
            else:
                entry["late_days"] += 1
                entry["late_fine_minor"] += fine
            entry["total_fine_minor"] += fine
            total_minor_by_currency[policy.currency_code] = (
                total_minor_by_currency.get(policy.currency_code, 0) + fine
            )

        rows = sorted(
            (r for r in buckets.values() if r["total_fine_minor"] > 0 or r["unapproved_absences"] > 0 or r["late_days"] > 0),
            key=lambda r: (-r["total_fine_minor"], r["code"]),
        )
        return {
            "read_only_preview": True,
            "rows": rows,
            "totals_by_currency": total_minor_by_currency,
            "unmatched_days": unmatched_days,
        }
