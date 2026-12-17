# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Opaque, non-sensitive QR student card tokens and duplicate-safe attendance scanning."""
from __future__ import annotations

import secrets
from datetime import date, datetime, timezone
from html import escape
from pathlib import Path

from sqlalchemy import select

from app import export_utils, qr_utils, student_attendance_service
from app.academic_models import StudentAttendance
from app.database import SessionLocal
from app.exam_models import StudentQrToken
from app.models import Enrollment, Student


class QrError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _generate_opaque_token() -> str:
    # Strictly opaque random identifier: contains ZERO student name, code, phone, or DOB.
    raw = secrets.token_hex(8).upper()
    return f"AAMS-{raw[:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"


def _audit(db, action: str, student_id: int, token_id: int, actor: str | None = None, detail: str = "") -> None:
    from app.administrator_service import current_session
    from app.audit_service import log_audit_in_session

    sess = current_session()
    log_audit_in_session(
        db,
        student_id=student_id,
        action=action,
        action_type=action,
        entity_type="student_qr_tokens",
        entity_id=str(token_id),
        description=detail or f"{action} on qr#{token_id}",
        result="SUCCESS",
        source_module="qr_service",
        actor=(actor or (sess.username if sess else "Administrator")).strip() or "Administrator",
        administrator_id=sess.admin_id if sess else None,
    )


def issue_or_get_qr_token(student_id: int, actor: str | None = None, *, rotate: bool = False) -> StudentQrToken:
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        student = db.get(Student, student_id)
        if not student:
            raise QrError("Student not found.")
        current = db.scalar(select(StudentQrToken).where(
            StudentQrToken.student_id == student_id,
            StudentQrToken.status == "ACTIVE",
        ))
        if current and not rotate:
            db.expunge(current)
            return current
        if current and rotate:
            current.status = "REVOKED"
            current.revoked_at = _now()
            current.revoked_reason = "Rotated"
            db.flush()
        token_val = _generate_opaque_token()
        while db.scalar(select(StudentQrToken.token_id).where(StudentQrToken.token_value == token_val)):
            token_val = _generate_opaque_token()
        row = StudentQrToken(
            student_id=student_id,
            token_value=token_val,
            status="ACTIVE",
            issued_at=_now(),
            issued_by=actor_name,
        )
        db.add(row)
        db.flush()
        _audit(db, "ISSUE_QR_TOKEN", student_id, row.token_id, actor_name, "opaque token issued")
        db.expunge(row)
        return row


def revoke_qr_token(student_id: int, reason: str, actor: str | None = None) -> None:
    cleaned = (reason or "").strip()
    if not cleaned:
        raise QrError("A reason is required to revoke a QR card.")
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        current = db.scalar(select(StudentQrToken).where(
            StudentQrToken.student_id == student_id,
            StudentQrToken.status == "ACTIVE",
        ))
        if not current:
            raise QrError("No active QR token found for this student.")
        current.status = "REVOKED"
        current.revoked_at = _now()
        current.revoked_reason = cleaned
        _audit(db, "REVOKE_QR_TOKEN", student_id, current.token_id, actor_name, cleaned)


def validate_qr_token(token_value: str) -> dict:
    cleaned = (token_value or "").strip().upper()
    if not cleaned:
        raise QrError("QR identifier cannot be blank.")
    with SessionLocal() as db:
        tok = db.scalar(select(StudentQrToken).where(StudentQrToken.token_value == cleaned))
        if not tok:
            raise QrError("Unknown QR identifier.")
        if tok.status != "ACTIVE":
            raise QrError("This QR card has been revoked.")
        student = db.get(Student, tok.student_id)
        if not student or student.status != "Active":
            raise QrError("Student associated with this QR card is inactive.")
        return {
            "token_id": tok.token_id,
            "token_value": tok.token_value,
            "student_id": student.student_id,
            "student_code": student.student_code,
            "student_name": f"{student.first_name} {student.last_name or ''}".strip(),
        }


def scan_qr_for_attendance(
    token_value: str,
    enrollment_id: int | None = None,
    *,
    attendance_date: str | None = None,
    status: str = "PRESENT",
    actor: str | None = None,
) -> dict:
    """Validate an opaque QR token and record attendance once per (enrollment, date).

    Repeated scans on the same date never create duplicates and never silently
    overwrite an already-recorded attendance row (`duplicate=True`).
    """
    info = validate_qr_token(token_value)
    day = (attendance_date or date.today().isoformat()).strip()
    with SessionLocal() as db:
        if enrollment_id is not None:
            enr = db.get(Enrollment, enrollment_id)
            if not enr or enr.student_id != info["student_id"]:
                raise QrError("QR token does not match the selected student enrollment.")
        else:
            enrs = list(db.scalars(select(Enrollment).where(
                Enrollment.student_id == info["student_id"],
                Enrollment.enrollment_status == "Active",
            )).all())
            if not enrs:
                raise QrError("Student has no active enrollment.")
            if len(enrs) > 1:
                raise QrError("Student has multiple active enrollments; select the class offering first.")
            enr = enrs[0]
        existing = db.scalar(select(StudentAttendance).where(
            StudentAttendance.enrollment_id == enr.enrollment_id,
            StudentAttendance.attendance_date == day,
        ))
        if existing is not None:
            return {
                "duplicate": True,
                "attendance_id": existing.attendance_id,
                "status": existing.status,
                "student_code": info["student_code"],
                "student_name": info["student_name"],
                "enrollment_id": enr.enrollment_id,
                "attendance_date": day,
            }
        target_enrollment_id = enr.enrollment_id

    attendance_id = student_attendance_service.record_student_attendance(
        target_enrollment_id,
        day,
        status,
        remarks=f"QR scan ({info['token_value'][:9]}…)",
        actor=actor,
        source="QR",
    )
    return {
        "duplicate": False,
        "attendance_id": attendance_id,
        "status": status.upper(),
        "student_code": info["student_code"],
        "student_name": info["student_name"],
        "enrollment_id": target_enrollment_id,
        "attendance_date": day,
    }


def render_student_card_html(student_id: int, actor: str | None = None) -> str:
    tok = issue_or_get_qr_token(student_id, actor=actor)
    with SessionLocal() as db:
        st = db.get(Student, student_id)
    svg = qr_utils.render_qr_svg(tok.token_value, scale=5, border=3)
    full_name = f"{st.first_name} {st.last_name or ''}".strip()
    return (
        '<div style="border:2px solid #1d3557;border-radius:10px;padding:20px;width:320px;text-align:center;font-family:sans-serif;">'
        '<h3>Adeeb Management System — Student Card</h3>'
        f'<p><b>{escape(full_name)}</b><br/>{escape(st.student_code)}</p>'
        f'{svg}'
        f'<p style="font-size:10px;color:#555;">ID: {escape(tok.token_value)}</p>'
        '</div>'
    )


def export_student_card_png(student_id: int, path: str | Path, actor: str | None = None) -> str:
    tok = issue_or_get_qr_token(student_id, actor=actor)
    png_bytes = qr_utils.render_qr_png_bytes(tok.token_value, scale=8, border=4)
    Path(path).write_bytes(png_bytes)
    return str(path)


def export_student_card_pdf(student_id: int, path: str | Path, actor: str | None = None) -> str:
    tok = issue_or_get_qr_token(student_id, actor=actor)
    with SessionLocal() as db:
        st = db.get(Student, student_id)
    full_name = f"{st.first_name} {st.last_name or ''}".strip()
    html_doc = render_student_card_html(student_id, actor=actor)
    plain = [
        "Adeeb Management System — Student QR Card",
        f"Student: {full_name}",
        f"Student Code: {st.student_code}",
        f"Opaque QR Token: {tok.token_value}",
        "(Contains NO confidential personal data)",
    ]
    return export_utils.export_html_pdf(html_doc, plain, path)
