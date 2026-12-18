# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Controlled WhatsApp communication workflow (Phase 5, Task 7).

Design rules:
* Draft-first. Every message starts as ``DRAFT``. Nothing is sent without an
  explicit human approval AND an explicitly configured, authorized WhatsApp
  Business provider (Meta Cloud API). The default provider is ``draft_only``,
  which stores the draft and reports it as NOT sent. The application never
  automates a personal WhatsApp account.
* Verified recipients only. The guardian must exist and be linked to the
  intended student, with a phone number stored in international format
  (``+<country><number>``).
* Consent aware. Sending is blocked when consent is ``OPT_OUT`` or unknown.
* Duplicate-safe. A deterministic dedupe key plus an active-duplicate check
  prevents the same message being queued/sent twice.
* Delivery truth. Status only reaches ``SENT`` after provider acceptance; the
  message is never reported as delivered without a provider receipt.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from typing import Any

from sqlalchemy import select, update

from app import database
from app.ai import conversation_service as conv
from app.ai import model_config as mc
from app.ai.ai_security import inspect_for_injection, redact_secrets
from app.messaging_models import WhatsAppConsent, WhatsAppMessage
from app.models import Enrollment, Guardian, Program, Student, StudentGuardian

TEMPLATE_LABELS = {
    "FEE_REMINDER": {"ps": "د فیس یادونه", "fa": "یادآوری فیس", "en": "Fee reminder"},
    "COURSE_ANNOUNCEMENT": {"ps": "د کورس اعلان", "fa": "اعلان کورس", "en": "Course announcement"},
    "EXAM_RESULT": {"ps": "د ازموینې نتیجه", "fa": "نتیجه امتحان", "en": "Exam result notice"},
    "CERTIFICATE_READY": {"ps": "سند چمتو شو", "fa": "تصدیق‌نامه آماده شد", "en": "Certificate ready"},
    "GENERAL": {"ps": "عمومي پیام", "fa": "پیام عمومی", "en": "General message"},
}

BODY_TEMPLATES = {
    "FEE_REMINDER": {
        "ps": "محترم {guardian}، د {student} فیس پاتې دی. مهرباني وکړئ د مرکز له دفتر سره اړیکه ونیسئ.",
        "fa": "محترم {guardian}، فیس {student} باقی مانده است. لطفاً با دفتر مرکز تماس بگیرید.",
        "en": "Dear {guardian}, a fee balance remains for {student}. Please contact the center office.",
    },
    "COURSE_ANNOUNCEMENT": {
        "ps": "محترم {guardian}، د {student} د کورس په اړه مهم اعلان شته. مهرباني وکړئ له مرکز سره اړیکه ونیسئ.",
        "fa": "محترم {guardian}، در مورد کورس {student} اعلان مهم وجود دارد. لطفاً با مرکز تماس بگیرید.",
        "en": "Dear {guardian}, there is an important course announcement for {student}. Please contact the center.",
    },
    "EXAM_RESULT": {
        "ps": "محترم {guardian}، د {student} د ازموینې نتیجه خپره شوه. مهرباني وکړئ د مرکز له دفتر څخه یې واخلئ.",
        "fa": "محترم {guardian}، نتیجه امتحان {student} نشر شد. لطفاً آن را از دفتر مرکز دریافت کنید.",
        "en": "Dear {guardian}, a published result is available for {student}. Please collect it at the center office.",
    },
    "CERTIFICATE_READY": {
        "ps": "محترم {guardian}، د {student} سند چمتو دی. مهرباني وکړئ د مرکز له دفتر څخه یې واخلئ.",
        "fa": "محترم {guardian}، تصدیق‌نامه {student} آماده است. لطفاً از دفتر مرکز دریافت کنید.",
        "en": "Dear {guardian}, a certificate is ready for {student}. Please collect it at the center office.",
    },
    "GENERAL": {
        "ps": "محترم {guardian}، {body}",
        "fa": "محترم {guardian}، {body}",
        "en": "Dear {guardian}, {body}",
    },
}

PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
MAX_BODY_LENGTH = 900
SEND_TO_WAITING_STATUSES = ("APPROVED", "QUEUED", "SUBMITTED", "SENT", "DELIVERED", "READ")
DUPLICATE_WINDOW_STATUSES = ("DRAFT", "APPROVED", "QUEUED", "SUBMITTED", "SENT", "DELIVERED", "READ")


class WhatsAppError(ValueError):
    """Raised when a WhatsApp draft, approval or send violates a rule."""


def normalize_phone(raw: str | None) -> str:
    """Strip formatting characters; keep the leading '+' when present."""
    text = re.sub(r"[\s\-().]", "", (raw or "").strip())
    return text


def is_verified_phone_number(raw: str | None) -> bool:
    """A number is considered verified only in full international format."""
    return bool(PHONE_RE.fullmatch(normalize_phone(raw)))


def _clean_body(text: str) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text or ""))
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if not cleaned:
        raise WhatsAppError("Message body cannot be empty.")
    if len(cleaned) > MAX_BODY_LENGTH:
        raise WhatsAppError(f"Message body is too long (maximum {MAX_BODY_LENGTH} characters).")
    return cleaned


def _dedupe_key(*, student_id: int | None, guardian_id: int | None, phone: str,
                template_kind: str, language: str, body: str, bucket: str) -> str:
    raw = f"{student_id}|{guardian_id}|{phone}|{template_kind}|{language}|{bucket}|{body}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- consent
def record_consent(guardian_id: int | None, phone: str, status: str, *,
                   source: str | None = None, notes: str | None = None,
                   actor: str | None = None) -> int:
    """Record explicit consent (OPT_IN / OPT_OUT / UNKNOWN) for a contact number."""
    status = (status or "").strip().upper()
    if status not in ("OPT_IN", "OPT_OUT", "UNKNOWN"):
        raise WhatsAppError("Consent status must be OPT_IN, OPT_OUT or UNKNOWN.")
    normalized = normalize_phone(phone)
    if not normalized:
        raise WhatsAppError("Guardian phone number is required to record consent.")
    with database.SessionLocal.begin() as db:
        row = db.scalar(select(WhatsAppConsent).where(
            WhatsAppConsent.phone == normalized, WhatsAppConsent.channel == "WHATSAPP"))
        if row is None:
            row = WhatsAppConsent(
                guardian_id=guardian_id, phone=normalized, channel="WHATSAPP",
                status=status, consent_source=(source or "manual")[:120],
                notes=(notes or None), consent_at=_now(), recorded_by=actor,
            )
            db.add(row)
        else:
            if guardian_id is not None:
                row.guardian_id = guardian_id
            row.status = status
            row.consent_source = (source or row.consent_source or "manual")[:120]
            row.notes = notes or row.notes
            row.consent_at = _now()
            row.recorded_by = actor
        db.flush()
        consent_id = int(row.consent_id)
    conv.log_activity("WHATSAPP_CONSENT", module="WhatsApp", status="OK",
                      detail=f"consent_id={consent_id} status={status}")
    return consent_id


def get_consent(phone: str) -> dict[str, Any] | None:
    normalized = normalize_phone(phone)
    with database.SessionLocal() as db:
        row = db.scalar(select(WhatsAppConsent).where(
            WhatsAppConsent.phone == normalized, WhatsAppConsent.channel == "WHATSAPP"))
        if row is None:
            return None
        return {
            "consent_id": row.consent_id, "guardian_id": row.guardian_id,
            "phone": row.phone, "status": row.status,
            "consent_source": row.consent_source, "consent_at": row.consent_at,
            "recorded_by": row.recorded_by,
        }


# --------------------------------------------------------------------------- recipients
def verified_guardian_recipient(student_id: int, guardian_id: int | None = None) -> dict[str, Any]:
    """Resolve and verify a guardian contact for a student.

    Returns ``{ok, reason, guardian_id, name, phone, student_code, student_name}``.
    The guardian must be linked to the student and use an international phone
    number; otherwise ``ok`` is False with a documented reason.
    """
    with database.SessionLocal() as db:
        student = db.get(Student, student_id)
        if student is None:
            return {"ok": False, "reason": "Student not found."}
        stmt = (
            select(Guardian, StudentGuardian)
            .join(StudentGuardian, StudentGuardian.guardian_id == Guardian.guardian_id)
            .where(StudentGuardian.student_id == student_id)
        )
        if guardian_id is not None:
            stmt = stmt.where(Guardian.guardian_id == guardian_id)
        rows = list(db.execute(stmt.order_by(StudentGuardian.is_primary.desc(), Guardian.guardian_id)).all())
        if not rows:
            return {"ok": False, "reason": "No linked guardian found for this student."}
        guardian, link = rows[0]
        phone = normalize_phone(guardian.phone_primary)
        student_name = f"{student.first_name} {student.last_name or ''}".strip()
        if not is_verified_phone_number(phone):
            return {
                "ok": False,
                "reason": (
                    "Guardian phone number is not stored in verified international format "
                    "(expected +<country code><number>). Update the guardian record first."
                ),
                "guardian_id": guardian.guardian_id,
                "name": guardian.full_name,
                "phone": phone,
                "student_code": student.student_code,
                "student_name": student_name,
            }
        return {
            "ok": True,
            "reason": "Verified guardian recipient.",
            "guardian_id": guardian.guardian_id,
            "name": guardian.full_name,
            "phone": phone,
            "relationship": link.relationship,
            "is_primary": bool(link.is_primary),
            "student_id": student.student_id,
            "student_code": student.student_code,
            "student_name": student_name,
        }


def _student_program(db, student_id: int):
    return db.scalar(
        select(Program)
        .join(Enrollment, Enrollment.program_id == Program.program_id)
        .where(Enrollment.student_id == student_id, Enrollment.enrollment_status == "Active")
        .order_by(Enrollment.start_date.desc())
    )


# --------------------------------------------------------------------------- drafts
def create_draft(
    *,
    student_id: int,
    template_kind: str,
    language: str = "ps",
    guardian_id: int | None = None,
    custom_body: str | None = None,
    context: str | None = None,
    created_by: str = "operator",
    conversation_id: int | None = None,
    dedupe_window: str | None = None,
    force_new: bool = False,
) -> dict[str, Any]:
    """Create a DRAFT guardian message for a student (never sends anything)."""
    template_kind = (template_kind or "").strip().upper()
    if template_kind not in TEMPLATE_LABELS:
        raise WhatsAppError(
            "Template kind must be one of: " + ", ".join(sorted(TEMPLATE_LABELS))
        )
    language = (language or "ps").lower()
    if language not in ("ps", "fa", "en"):
        raise WhatsAppError("Language must be Pashto (ps), Dari (fa) or English (en).")

    recipient = verified_guardian_recipient(student_id, guardian_id)
    if not recipient.get("ok"):
        raise WhatsAppError(recipient["reason"])

    if template_kind == "GENERAL":
        custom = _clean_body(custom_body or "")
        warnings = inspect_for_injection(custom)
        if warnings:
            raise WhatsAppError(
                "Message text contains instruction-like content and was rejected: " + ", ".join(warnings)
            )
    else:
        custom = None
        warnings = []

    guardian_name = recipient["name"]
    student_name = recipient["student_name"]
    if template_kind == "GENERAL":
        body = BODY_TEMPLATES["GENERAL"][language].format(guardian=guardian_name, body=custom)
    else:
        body = BODY_TEMPLATES[template_kind][language].format(guardian=guardian_name, student=student_name)
        if context:
            safe_context = _clean_body(context)[:300]
            if inspect_for_injection(safe_context):
                raise WhatsAppError("Additional context contains instruction-like content and was rejected.")
            body = f"{body} {safe_context}".strip()
    body = _clean_body(redact_secrets(body))

    consent = get_consent(recipient["phone"])
    consent_status = consent["status"] if consent else "UNKNOWN"
    consent_snapshot = 1 if consent_status == "OPT_IN" else 0

    bucket = (dedupe_window or _now()[:10])
    dedupe_key = _dedupe_key(
        student_id=student_id, guardian_id=recipient["guardian_id"], phone=recipient["phone"],
        template_kind=template_kind, language=language, body=body, bucket=bucket,
    )

    with database.SessionLocal.begin() as db:
        existing = db.scalar(select(WhatsAppMessage).where(WhatsAppMessage.dedupe_key == dedupe_key))
        if existing is not None and not force_new:
            return {
                "message_id": existing.message_id,
                "status": existing.status,
                "duplicate": True,
                "body": existing.body,
                "recipient_phone": existing.recipient_phone,
                "consent_status": consent_status,
                "can_send": False,
                "note": "An identical message already exists; duplicate sending is prevented.",
            }
        if existing is not None and force_new:
            # Force-new still cannot bypass the unique dedupe constraint.
            raise WhatsAppError(
                "An identical message already exists for this period; duplicate sending is prevented."
            )
        active_dupe = db.scalar(
            select(WhatsAppMessage).where(
                WhatsAppMessage.recipient_phone == recipient["phone"],
                WhatsAppMessage.template_kind == template_kind,
                WhatsAppMessage.status.in_(DUPLICATE_WINDOW_STATUSES),
                WhatsAppMessage.body == body,
            )
        )
        if active_dupe is not None:
            return {
                "message_id": active_dupe.message_id,
                "status": active_dupe.status,
                "duplicate": True,
                "body": active_dupe.body,
                "recipient_phone": active_dupe.recipient_phone,
                "consent_status": consent_status,
                "can_send": False,
                "note": "An identical message is already pending or sent; duplicate sending is prevented.",
            }
        message = WhatsAppMessage(
            student_id=student_id,
            guardian_id=recipient["guardian_id"],
            recipient_phone=recipient["phone"],
            recipient_name=recipient["name"],
            template_kind=template_kind,
            language=language,
            body=body,
            status="DRAFT",
            provider="draft_only",
            dedupe_key=dedupe_key,
            consent_snapshot=consent_snapshot,
            conversation_id=conversation_id,
            created_by=created_by,
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(message)
        db.flush()
        message_id = int(message.message_id)
    conv.log_activity(
        "WHATSAPP_DRAFT", module="WhatsApp", status="DRAFT",
        detail=f"message_id={message_id} kind={template_kind} lang={language} consent={consent_status}",
    )
    return {
        "message_id": message_id,
        "status": "DRAFT",
        "duplicate": False,
        "body": body,
        "recipient_phone": recipient["phone"],
        "recipient_name": recipient["name"],
        "consent_status": consent_status,
        "can_send": False,
        "note": "Draft created. Sending requires human approval and an authorized WhatsApp Business provider.",
        "injection_warnings": warnings,
    }


def get_message(message_id: int) -> dict[str, Any] | None:
    with database.SessionLocal() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            return None
        return _to_dict(row)


def _to_dict(row: WhatsAppMessage) -> dict[str, Any]:
    return {
        "message_id": row.message_id, "student_id": row.student_id,
        "guardian_id": row.guardian_id, "recipient_phone": row.recipient_phone,
        "recipient_name": row.recipient_name, "template_kind": row.template_kind,
        "language": row.language, "body": row.body, "status": row.status,
        "provider": row.provider, "provider_message_id": row.provider_message_id,
        "consent_snapshot": bool(row.consent_snapshot),
        "created_by": row.created_by, "created_at": row.created_at,
        "approved_by": row.approved_by, "approved_at": row.approved_at,
        "submitted_at": row.submitted_at, "provider_status_at": row.provider_status_at,
        "error": row.error,
    }


def list_messages(*, status: str | None = None, student_id: int | None = None,
                  guardian_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with database.SessionLocal() as db:
        stmt = select(WhatsAppMessage)
        if status:
            stmt = stmt.where(WhatsAppMessage.status == status)
        if student_id is not None:
            stmt = stmt.where(WhatsAppMessage.student_id == student_id)
        if guardian_id is not None:
            stmt = stmt.where(WhatsAppMessage.guardian_id == guardian_id)
        rows = db.scalars(stmt.order_by(WhatsAppMessage.message_id.desc()).limit(int(limit))).all()
        return [_to_dict(r) for r in rows]


def guardian_communication_history(guardian_id: int, limit: int = 50) -> dict[str, Any]:
    """Return sanitized communication history for one guardian (for admin review)."""
    with database.SessionLocal() as db:
        guardian = db.get(Guardian, int(guardian_id))
        if guardian is None:
            raise WhatsAppError("Guardian not found.")
        rows = db.scalars(
            select(WhatsAppMessage).where(WhatsAppMessage.guardian_id == guardian_id)
            .order_by(WhatsAppMessage.message_id.desc()).limit(int(limit))
        ).all()
        return {
            "guardian_id": guardian.guardian_id,
            "name": guardian.full_name,
            "phone_verified": is_verified_phone_number(guardian.phone_primary),
            "messages": [_to_dict(r) for r in rows],
        }


# --------------------------------------------------------------------------- approval
def approve_message(message_id: int, *, decided_by: str, note: str | None = None) -> dict[str, Any]:
    """Approve a DRAFT for sending. The AI assistant cannot approve its own draft."""
    from app.ai.authorization import AI_ACTOR_NAMES

    actor = (decided_by or "").strip()
    if not actor or actor.lower() in AI_ACTOR_NAMES:
        raise WhatsAppError("A human operator (not the AI assistant) must approve a message.")
    with database.SessionLocal.begin() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            raise WhatsAppError("Message not found.")
        if row.status != "DRAFT":
            raise WhatsAppError(f"Only DRAFT messages can be approved (current status: {row.status}).")
        recipient = verified_guardian_recipient(row.student_id, row.guardian_id) if row.student_id else None
        if recipient and not recipient.get("ok"):
            raise WhatsAppError(recipient["reason"])
        consent = get_consent(row.recipient_phone)
        consent_status = consent["status"] if consent else "UNKNOWN"
        row.status = "APPROVED"
        row.approved_by = actor
        row.approved_at = _now()
        row.updated_at = _now()
        row.consent_snapshot = 1 if consent_status == "OPT_IN" else 0
        db.flush()
        result = _to_dict(row)
    conv.log_activity("WHATSAPP_APPROVED", module="WhatsApp", status="APPROVED",
                      detail=f"message_id={message_id} by={actor}")
    result["note"] = "Approved by " + actor + (f" ({note})" if note else "")
    return result


def reject_message(message_id: int, *, decided_by: str, note: str | None = None) -> dict[str, Any]:
    with database.SessionLocal.begin() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            raise WhatsAppError("Message not found.")
        if row.status not in ("DRAFT", "APPROVED"):
            raise WhatsAppError(f"Cannot reject a message in status {row.status}.")
        row.status = "REJECTED"
        row.error = (note or "Rejected by operator")[:500]
        row.updated_at = _now()
        db.flush()
        result = _to_dict(row)
    conv.log_activity("WHATSAPP_REJECTED", module="WhatsApp", status="REJECTED",
                      detail=f"message_id={message_id} by={decided_by}")
    return result


def cancel_message(message_id: int, *, decided_by: str) -> dict[str, Any]:
    with database.SessionLocal.begin() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            raise WhatsAppError("Message not found.")
        if row.status not in ("DRAFT", "APPROVED"):
            raise WhatsAppError(f"Cannot cancel a message in status {row.status}.")
        row.status = "CANCELLED"
        row.updated_at = _now()
        db.flush()
        result = _to_dict(row)
    conv.log_activity("WHATSAPP_CANCELLED", module="WhatsApp", status="CANCELLED",
                      detail=f"message_id={message_id} by={decided_by}")
    return result


# --------------------------------------------------------------------------- provider / send
def _format_network_error(exc: BaseException) -> str:
    """Return a short message for urllib/OS errors without leaking request bodies."""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:  # noqa: BLE001 -- best-effort error body
            detail = ""
        return f"provider HTTP {exc.code} {detail or exc.reason}"
    return str(exc)


def provider_status(settings: mc.AISettings | None = None) -> dict[str, Any]:
    """Return whether an authorized WhatsApp Business provider is configured."""
    cfg = settings or mc.load_ai_settings()
    token = mc.get_whatsapp_token(cfg)
    if cfg.whatsapp_provider != "meta_cloud":
        return {
            "provider": "draft_only",
            "can_send": False,
            "reason": "No authorized WhatsApp Business provider is configured. Messages stay as drafts.",
        }
    missing = []
    if not cfg.whatsapp_phone_number_id:
        missing.append("phone number ID")
    if not token:
        missing.append("access token")
    if missing:
        return {
            "provider": "meta_cloud",
            "can_send": False,
            "reason": "WhatsApp Business provider is incomplete; missing " + ", ".join(missing) + ".",
        }
    if not cfg.whatsapp_enabled:
        return {
            "provider": "meta_cloud",
            "can_send": False,
            "reason": "WhatsApp sending is disabled in AI Settings.",
        }
    return {
        "provider": "meta_cloud",
        "can_send": True,
        "api_base": cfg.whatsapp_api_base,
        "api_version": cfg.whatsapp_api_version,
        "phone_number_id": cfg.whatsapp_phone_number_id,
        "sender_label": cfg.whatsapp_sender_label,
        "reason": "Meta WhatsApp Cloud API is configured.",
    }


def _post_to_provider(settings: mc.AISettings, token: str, phone: str, body: str) -> dict[str, Any]:
    """Send through the official Meta WhatsApp Cloud API.

    Isolated in one function so tests can monkeypatch ``_post_to_provider``.
    """
    url = (
        f"{settings.whatsapp_api_base}/{settings.whatsapp_api_version}/"
        f"{settings.whatsapp_phone_number_id}/messages"
    )
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": phone.lstrip("+"),
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw or "{}")
    except ValueError as exc:
        raise ValueError("WhatsApp provider returned a non-JSON response.") from exc
    if not isinstance(data, dict):
        data = {}
    messages = data.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    provider_message_id = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
    return {"provider_message_id": provider_message_id, "raw_status": "accepted"}


def send_message(message_id: int, *, decided_by: str, settings: mc.AISettings | None = None) -> dict[str, Any]:
    """Attempt to send an APPROVED message through the configured provider.

    Refuses to send when the provider is unavailable, the recipient is
    unverified, consent is not OPT_IN, or the message is not APPROVED. In those
    cases the message stays a draft and the result clearly says NOT sent.
    """
    cfg = settings or mc.load_ai_settings()
    with database.SessionLocal() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            raise WhatsAppError("Message not found.")
        if row.status != "APPROVED":
            raise WhatsAppError(f"Only APPROVED messages can be sent (current status: {row.status}).")
        phone = row.recipient_phone
        body = row.body
        student_id = row.student_id
        guardian_id = row.guardian_id
        existing_provider_id = row.provider_message_id

    if existing_provider_id:
        return {
            "message_id": message_id, "sent": False, "status": "SUBMITTED",
            "reason": "This message was already submitted to the provider; duplicate sending is prevented.",
        }

    recipient = verified_guardian_recipient(student_id, guardian_id) if student_id else {"ok": False, "reason": "No student linked."}
    if not recipient.get("ok"):
        return {"message_id": message_id, "sent": False, "status": "DRAFT", "reason": recipient["reason"]}

    consent = get_consent(phone)
    consent_status = consent["status"] if consent else "UNKNOWN"
    if consent_status != "OPT_IN":
        return {
            "message_id": message_id, "sent": False, "status": "APPROVED",
            "reason": f"Consent status is {consent_status}; record explicit OPT_IN before sending.",
        }

    status = provider_status(cfg)
    if not status["can_send"]:
        conv.log_activity(
            "WHATSAPP_NOT_SENT", module="WhatsApp", status="DRAFT_ONLY",
            detail=f"message_id={message_id} reason=provider_unavailable",
        )
        return {
            "message_id": message_id, "sent": False, "status": "APPROVED",
            "reason": status["reason"],
            "note": "Message remains an approved draft and was NOT sent.",
        }

    # Atomically claim the row (APPROVED -> QUEUED) so two concurrent senders
    # can never both post the same message to the provider.
    with database.SessionLocal.begin() as db:
        claimed = db.execute(
            update(WhatsAppMessage)
            .where(WhatsAppMessage.message_id == int(message_id), WhatsAppMessage.status == "APPROVED")
            .values(status="QUEUED", updated_at=_now())
        )
        if claimed.rowcount != 1:
            raise WhatsAppError("Message was already claimed by another sender.")

    token = mc.get_whatsapp_token(cfg) or ""
    try:
        delivered = _post_to_provider(cfg, token, phone, body)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        err = redact_secrets(_format_network_error(exc), (token,))[:500]
        with database.SessionLocal.begin() as db:
            row = db.get(WhatsAppMessage, int(message_id))
            if row is not None:
                row.status = "FAILED"
                row.error = f"Provider send failed: {err}"
                row.provider_status_at = _now()
                row.updated_at = _now()
        conv.log_activity("WHATSAPP_SEND_FAILED", module="WhatsApp", status="FAILED",
                          detail=f"message_id={message_id} error={err}")
        return {"message_id": message_id, "sent": False, "status": "FAILED", "reason": f"Provider send failed: {err}"}
    except Exception as exc:  # never leave a claimed row stuck in QUEUED
        err = redact_secrets(str(exc), (token,))[:500]
        with database.SessionLocal.begin() as db:
            row = db.get(WhatsAppMessage, int(message_id))
            if row is not None:
                row.status = "FAILED"
                row.error = f"Provider send failed: {err}"
                row.provider_status_at = _now()
                row.updated_at = _now()
        conv.log_activity("WHATSAPP_SEND_FAILED", module="WhatsApp", status="FAILED",
                          detail=f"message_id={message_id} error={err}")
        raise WhatsAppError(f"Provider send failed: {err}") from exc

    with database.SessionLocal.begin() as db:
        row = db.get(WhatsAppMessage, int(message_id))
        if row is None:
            raise WhatsAppError("Message not found.")
        row.status = "SUBMITTED"
        row.provider = "meta_cloud"
        row.provider_message_id = delivered.get("provider_message_id")
        row.submitted_at = _now()
        row.provider_status_at = _now()
        row.updated_at = _now()
        row.error = None
        db.flush()
        result = _to_dict(row)
    conv.log_activity("WHATSAPP_SUBMITTED", module="WhatsApp", status="SUBMITTED",
                      detail=f"message_id={message_id} by={decided_by} provider=meta_cloud")
    return {
        "message_id": message_id, "sent": True, "status": "SUBMITTED",
        "provider_message_id": delivered.get("provider_message_id"),
        "note": "Provider accepted the message (SUBMITTED). Delivery confirmation arrives only via provider receipt.",
        "message": result,
    }


def list_consents(limit: int = 200) -> list[dict[str, Any]]:
    with database.SessionLocal() as db:
        rows = db.scalars(
            select(WhatsAppConsent).order_by(WhatsAppConsent.consent_id.desc()).limit(int(limit))
        ).all()
        return [
            {"consent_id": r.consent_id, "guardian_id": r.guardian_id, "phone": r.phone,
             "status": r.status, "consent_source": r.consent_source, "consent_at": r.consent_at,
             "recorded_by": r.recorded_by}
            for r in rows
        ]


def communication_summary() -> dict[str, Any]:
    with database.SessionLocal() as db:
        rows = db.scalars(select(WhatsAppMessage)).all()
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.status] = counts.get(r.status, 0) + 1
        consents = db.scalars(select(WhatsAppConsent)).all()
        consent_counts: dict[str, int] = {}
        for c in consents:
            consent_counts[c.status] = consent_counts.get(c.status, 0) + 1
        return {
            "total_messages": len(rows),
            "status_counts": counts,
            "consent_counts": consent_counts,
            "provider": provider_status(),
        }
