# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Certificate templates, immutable issuance snapshots, PDF generation, reprint log and revocation."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import calendar_utils, export_utils
from app.academic_models import ClassOffering, Course
from app.database import SessionLocal
from app.exam_models import Certificate, CertificateReprint, CertificateTemplate
from app.models import Enrollment, Program, Student


class CertificateError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
        source_module="certificate_service",
        actor=(actor or (sess.username if sess else "Administrator")).strip() or "Administrator",
        administrator_id=sess.admin_id if sess else None,
    )


def create_template(
    name: str,
    title_text: str,
    body_template: str,
    *,
    footer_text: str = "Adeeb Management System — Official Certificate",
    is_default: bool = False,
) -> int:
    cleaned_name = (name or "").strip()
    if not cleaned_name or not (title_text or "").strip() or not (body_template or "").strip():
        raise CertificateError("Template name, title and body are required.")
    try:
        with SessionLocal.begin() as db:
            if is_default:
                for old in db.scalars(select(CertificateTemplate).where(CertificateTemplate.is_default == 1)):
                    old.is_default = 0
            tpl = CertificateTemplate(
                name=cleaned_name,
                title_text=title_text.strip(),
                body_template=body_template.strip(),
                footer_text=(footer_text or "").strip() or None,
                is_default=int(bool(is_default)),
                is_active=1,
                created_at=_now(),
            )
            db.add(tpl)
            db.flush()
            return tpl.template_id
    except IntegrityError as exc:
        raise CertificateError("Template name already exists.") from exc


def ensure_default_template() -> int:
    with SessionLocal() as db:
        found = db.scalar(select(CertificateTemplate.template_id).where(
            CertificateTemplate.is_default == 1, CertificateTemplate.is_active == 1
        ))
        if found:
            return found
        any_tpl = db.scalar(select(CertificateTemplate.template_id).where(CertificateTemplate.is_active == 1))
        if any_tpl:
            return any_tpl
    return create_template(
        "Standard Completion Certificate",
        "Certificate of Completion",
        "This certifies that {student_name} ({student_code}) has successfully completed "
        "{course_or_program} on {completion_date} with final result: {final_result}.",
        footer_text="Issued on {issue_date} by {issued_by} — Certificate No: {certificate_no}",
        is_default=True,
    )


def list_templates() -> list[CertificateTemplate]:
    with SessionLocal() as db:
        return list(db.scalars(select(CertificateTemplate).where(CertificateTemplate.is_active == 1).order_by(CertificateTemplate.name)).all())


def _next_certificate_no(db, issue_date: str) -> str:
    year = issue_date[:4]
    count = db.scalar(select(func.count()).select_from(Certificate).where(Certificate.certificate_no.like(f"AAMS-CERT-{year}-%"))) or 0
    seq = int(count) + 1
    while True:
        cand = f"AAMS-CERT-{year}-{seq:04d}"
        exists = db.scalar(select(Certificate.certificate_id).where(Certificate.certificate_no == cand, Certificate.status == "ISSUED"))
        if not exists:
            return cand
        seq += 1


def _snapshot_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def issue_certificate(
    enrollment_id: int,
    completion_date: str,
    final_result_text: str,
    *,
    certificate_no: str | None = None,
    template_id: int | None = None,
    final_percentage=None,
    final_grade: str | None = None,
    issue_date: str | None = None,
    issued_by: str | None = None,
    admin_id: int | None = None,
) -> tuple[int, str]:
    """Issue a uniquely numbered certificate with an immutable result snapshot."""
    try:
        date.fromisoformat((completion_date or "").strip())
    except ValueError as exc:
        raise CertificateError("Completion date must use YYYY-MM-DD.") from exc
    issued_day = (issue_date or date.today().isoformat()).strip()
    try:
        date.fromisoformat(issued_day)
    except ValueError as exc:
        raise CertificateError("Issue date must use YYYY-MM-DD.") from exc
    result_text = (final_result_text or "").strip()
    if not result_text:
        raise CertificateError("Final result summary is required.")
    pct = Decimal(str(final_percentage)).quantize(Decimal("0.01")) if final_percentage not in (None, "") else None
    tpl_id = template_id or ensure_default_template()
    issuer = (issued_by or "Administrator").strip() or "Administrator"
    try:
        with SessionLocal.begin() as db:
            enr = db.get(Enrollment, enrollment_id)
            if not enr:
                raise CertificateError("Enrollment not found.")
            if not db.get(CertificateTemplate, tpl_id):
                raise CertificateError("Certificate template not found.")
            student = db.get(Student, enr.student_id)
            program = db.get(Program, enr.program_id)
            cert_no = (certificate_no or "").strip().upper() or _next_certificate_no(db, issued_day)
            dup = db.scalar(select(Certificate.certificate_id).where(
                Certificate.certificate_no == cert_no, Certificate.status == "ISSUED"
            ))
            if dup:
                raise CertificateError(f"Active certificate number '{cert_no}' already exists.")
            snap = _snapshot_hash({
                "certificate_no": cert_no,
                "student_id": student.student_id,
                "student_code": student.student_code,
                "enrollment_id": enr.enrollment_id,
                "program_id": program.program_id,
                "offering_id": enr.class_id,
                "completion_date": completion_date.strip(),
                "final_result_text": result_text,
                "final_percentage": str(pct) if pct is not None else None,
                "final_grade": (final_grade or "").strip() or None,
                "issue_date": issued_day,
            })
            cert = Certificate(
                certificate_no=cert_no,
                template_id=tpl_id,
                student_id=student.student_id,
                enrollment_id=enr.enrollment_id,
                offering_id=enr.class_id,
                program_id=program.program_id,
                completion_date=completion_date.strip(),
                final_result_text=result_text,
                final_percentage=pct,
                final_grade=(final_grade or "").strip() or None,
                issue_date=issued_day,
                issued_by_admin_id=admin_id,
                issued_by=issuer,
                status="ISSUED",
                snapshot_hash=snap,
                created_at=_now(),
            )
            db.add(cert)
            db.flush()
            _audit(db, "ISSUE_CERTIFICATE", "certificates", cert.certificate_id, issuer, f"no={cert_no}")
            return cert.certificate_id, cert_no
    except IntegrityError as exc:
        raise CertificateError("Duplicate active certificate number.") from exc


def revoke_certificate(certificate_id: int, reason: str, actor: str | None = None) -> None:
    cleaned = (reason or "").strip()
    if not cleaned:
        raise CertificateError("A reason is required to revoke a certificate.")
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        cert = db.get(Certificate, certificate_id)
        if not cert:
            raise CertificateError("Certificate not found.")
        if cert.status == "REVOKED":
            raise CertificateError("Certificate is already revoked.")
        cert.status = "REVOKED"
        cert.revoked_at = _now()
        cert.revoked_by = actor_name
        cert.revoke_reason = cleaned
        _audit(db, "REVOKE_CERTIFICATE", "certificates", certificate_id, actor_name, cleaned)


def record_reprint(certificate_id: int, reason: str = "Reprint requested", actor: str | None = None) -> int:
    """Record an append-only reprint event without modifying historical certificate/result fields."""
    actor_name = (actor or "Administrator").strip() or "Administrator"
    with SessionLocal.begin() as db:
        cert = db.get(Certificate, certificate_id)
        if not cert:
            raise CertificateError("Certificate not found.")
        if cert.status == "REVOKED":
            raise CertificateError("Revoked certificates cannot be reprinted.")
        rep = CertificateReprint(
            certificate_id=certificate_id,
            reprinted_at=_now(),
            reprinted_by=actor_name,
            reason=(reason or "").strip() or None,
        )
        db.add(rep)
        db.flush()
        _audit(db, "REPRINT_CERTIFICATE", "certificates", certificate_id, actor_name, rep.reason or "reprint")
        return rep.reprint_id


def certificate_detail(certificate_id: int) -> dict:
    with SessionLocal() as db:
        row = db.execute(
            select(Certificate, CertificateTemplate, Student, Program, ClassOffering, Course)
            .join(CertificateTemplate, CertificateTemplate.template_id == Certificate.template_id)
            .join(Student, Student.student_id == Certificate.student_id)
            .join(Program, Program.program_id == Certificate.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Certificate.offering_id)
            .outerjoin(Course, Course.course_id == ClassOffering.course_id)
            .where(Certificate.certificate_id == certificate_id)
        ).first()
        if not row:
            raise CertificateError("Certificate not found.")
        cert, tpl, st, prg, off, crs = row
        reprints = list(db.scalars(
            select(CertificateReprint).where(CertificateReprint.certificate_id == certificate_id)
            .order_by(CertificateReprint.reprint_id.desc())
        ).all())
        return {
            "certificate": cert,
            "template": tpl,
            "student_code": st.student_code,
            "student_name": f"{st.first_name} {st.last_name or ''}".strip(),
            "father_name": st.father_name,
            "program_name": prg.program_name,
            "course_name": crs.course_name if crs else "",
            "offering_code": off.class_code if off else "",
            "reprints": reprints,
        }


def list_certificates(status: str | None = None, student_id: int | None = None) -> list[dict]:
    with SessionLocal() as db:
        stmt = (
            select(Certificate, Student, Program, ClassOffering)
            .join(Student, Student.student_id == Certificate.student_id)
            .join(Program, Program.program_id == Certificate.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Certificate.offering_id)
        )
        if status:
            stmt = stmt.where(Certificate.status == status.upper())
        if student_id is not None:
            stmt = stmt.where(Certificate.student_id == student_id)
        rows = db.execute(stmt.order_by(Certificate.issue_date.desc(), Certificate.certificate_id.desc())).all()
        return [
            {
                "certificate": cert,
                "student_code": st.student_code,
                "student_name": f"{st.first_name} {st.last_name or ''}".strip(),
                "program_name": prg.program_name,
                "offering_code": off.class_code if off else "",
            }
            for cert, st, prg, off in rows
        ]


def format_certificate_html(detail: dict) -> str:
    cert: Certificate = detail["certificate"]
    tpl: CertificateTemplate = detail["template"]
    course_or_prog = detail["course_name"] or detail["program_name"]
    comp_dual = calendar_utils.format_dual_date(cert.completion_date)
    iss_dual = calendar_utils.format_dual_date(cert.issue_date)
    ctx = {
        "student_name": escape(detail["student_name"]),
        "student_code": escape(detail["student_code"]),
        "course_or_program": escape(course_or_prog),
        "completion_date": escape(comp_dual),
        "final_result": escape(cert.final_result_text),
        "issue_date": escape(iss_dual),
        "issued_by": escape(cert.issued_by),
        "certificate_no": escape(cert.certificate_no),
    }
    body = tpl.body_template.format(**ctx)
    footer = (tpl.footer_text or "").format(**ctx)
    revoked_banner = (
        f'<p style="color:#a00;font-weight:bold;">REVOKED ({escape(cert.revoke_reason or "")})</p>'
        if cert.status == "REVOKED" else ""
    )
    return (
        '<div style="border:6px double #1d3557;padding:36px;text-align:center;font-family:sans-serif;">'
        f'<h1>{escape(tpl.title_text)}</h1>'
        f'{revoked_banner}'
        f'<p style="font-size:15px;margin:24px 0;">{body}</p>'
        f'<p style="font-size:12px;color:#444;">{footer}</p>'
        f'<p style="font-size:10px;color:#777;">Verification hash: {escape(cert.snapshot_hash[:24])}…</p>'
        '</div>'
    )


def export_certificate_pdf(certificate_id: int, path: str | Path, *, actor: str | None = None, log_reprint: bool = False) -> str:
    if log_reprint:
        record_reprint(certificate_id, "PDF export reprint", actor=actor)
    detail = certificate_detail(certificate_id)
    cert: Certificate = detail["certificate"]
    tpl: CertificateTemplate = detail["template"]
    plain = [
        tpl.title_text,
        f"Certificate No: {cert.certificate_no}",
        f"Status: {cert.status}",
        f"Student: {detail['student_name']} ({detail['student_code']})",
        f"Program / Course: {detail['course_name'] or detail['program_name']}",
        f"Completion Date: {calendar_utils.format_dual_date(cert.completion_date)}",
        f"Final Result: {cert.final_result_text}",
        f"Issued Date: {calendar_utils.format_dual_date(cert.issue_date)} by {cert.issued_by}",
        f"Snapshot Hash: {cert.snapshot_hash}",
    ]
    return export_utils.export_html_pdf(format_certificate_html(detail), plain, path)
