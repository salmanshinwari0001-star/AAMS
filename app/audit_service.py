# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Centralized structured audit logging with automatic secret redaction.

Uses the existing append-only ``student_audit_logs`` table (extended in
migration 11). Never writes passwords, password hashes, API keys or tokens.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.database import SessionLocal
from app.models import AuditLog

_SECRET_PATTERN = re.compile(
    r"(?i)(password|passwd|pwd|secret|api[_-]?key|token|authorization|bearer|pbkdf2_sha256\$)"
    r"(\s*[:=]\s*|\s+)([^\s,;]+)"
)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_correlation_id() -> str:
    return uuid4().hex[:16]


def sanitize_log_text(text: str | None) -> str | None:
    """Strip accidental passwords, hashes, tokens or API keys from log text."""
    if text is None:
        return None
    cleaned = str(text)
    cleaned = _SECRET_PATTERN.sub(r"\1\2[REDACTED]", cleaned)
    cleaned = re.sub(r"pbkdf2_sha256\$\d+\$[A-Fa-f0-9]+\$[A-Fa-f0-9]+", "[REDACTED_HASH]", cleaned)
    cleaned = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(r"\bhf_[A-Za-z0-9]{8,}\b", "[REDACTED_KEY]", cleaned)
    return cleaned


def log_audit_in_session(
    db,
    *,
    action: str,
    action_type: str | None = None,
    entity_type: str | None = None,
    entity_id: int | str | None = None,
    student_id: int | None = None,
    administrator_id: int | None = None,
    actor: str | None = None,
    description: str | None = None,
    reason: str | None = None,
    result: str = "SUCCESS",
    source_module: str | None = None,
    correlation_id: str | None = None,
    changed_fields: str | None = None,
) -> AuditLog:
    """Append a structured, redacted audit row inside an existing session."""
    safe_desc = sanitize_log_text(description)
    safe_reason = sanitize_log_text(reason)
    safe_fields = sanitize_log_text(changed_fields if changed_fields is not None else safe_desc)
    row = AuditLog(
        student_id=student_id,
        administrator_id=administrator_id,
        action=action,
        action_type=(action_type or action)[:80],
        entity_type=entity_type[:80] if entity_type else None,
        entity_id=str(entity_id)[:64] if entity_id is not None else None,
        changed_fields=safe_fields,
        description=safe_desc,
        reason=safe_reason,
        result=(result or "SUCCESS").upper()[:20],
        source_module=source_module[:80] if source_module else None,
        correlation_id=(correlation_id or new_correlation_id())[:64],
        action_date=_now(),
        actor=sanitize_log_text(actor),
    )
    db.add(row)
    return row


def log_audit(
    *,
    action: str,
    action_type: str | None = None,
    entity_type: str | None = None,
    entity_id: int | str | None = None,
    student_id: int | None = None,
    administrator_id: int | None = None,
    actor: str | None = None,
    description: str | None = None,
    reason: str | None = None,
    result: str = "SUCCESS",
    source_module: str | None = None,
    correlation_id: str | None = None,
    changed_fields: str | None = None,
) -> None:
    """Persist a structured audit entry in its own committed transaction."""
    try:
        with SessionLocal.begin() as db:
            log_audit_in_session(
                db,
                action=action,
                action_type=action_type,
                entity_type=entity_type,
                entity_id=entity_id,
                student_id=student_id,
                administrator_id=administrator_id,
                actor=actor,
                description=description,
                reason=reason,
                result=result,
                source_module=source_module,
                correlation_id=correlation_id,
                changed_fields=changed_fields,
            )
    except SQLAlchemyError:
        # Never crash the caller because of a secondary audit write failure
        # on an uninitialized/read-only database during error reporting.
        pass


def query_audit_logs(
    *,
    action_type: str | None = None,
    entity_type: str | None = None,
    result: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    query: str | None = None,
    limit: int = 300,
) -> list[AuditLog]:
    """Filter and return recent audit records newest first."""
    with SessionLocal() as db:
        stmt = select(AuditLog)
        if action_type:
            stmt = stmt.where(or_(AuditLog.action_type == action_type, AuditLog.action == action_type))
        if entity_type:
            stmt = stmt.where(AuditLog.entity_type == entity_type)
        if result:
            stmt = stmt.where(AuditLog.result == result.upper())
        if start_date:
            stmt = stmt.where(AuditLog.action_date >= start_date)
        if end_date:
            # Inclusive end date when YYYY-MM-DD is provided
            bound = end_date + "T23:59:59Z" if len(end_date) == 10 else end_date
            stmt = stmt.where(AuditLog.action_date <= bound)
        needle = (query or "").strip()
        if needle:
            pattern = f"%{needle}%"
            stmt = stmt.where(or_(
                AuditLog.action.ilike(pattern),
                AuditLog.action_type.ilike(pattern),
                AuditLog.entity_type.ilike(pattern),
                AuditLog.description.ilike(pattern),
                AuditLog.changed_fields.ilike(pattern),
                AuditLog.actor.ilike(pattern),
                AuditLog.reason.ilike(pattern),
            ))
        stmt = stmt.order_by(AuditLog.log_id.desc()).limit(max(1, min(int(limit), 2000)))
        return list(db.scalars(stmt).all())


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


def export_audit_csv(rows: list[AuditLog], path: str) -> str:
    """Export filtered audit logs as UTF-8-SIG CSV safe for Excel."""
    headers = [
        "ID", "Time", "Administrator ID", "Actor", "Action",
        "Entity", "Entity ID", "Result", "Source", "Reason",
        "Description", "Correlation ID",
    ]
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([
                _csv_safe(row.log_id),
                _csv_safe(row.action_date),
                _csv_safe(row.administrator_id),
                _csv_safe(row.actor),
                _csv_safe(row.action_type or row.action),
                _csv_safe(row.entity_type),
                _csv_safe(row.entity_id),
                _csv_safe(row.result or "SUCCESS"),
                _csv_safe(row.source_module),
                _csv_safe(row.reason),
                _csv_safe(row.description or row.changed_fields),
                _csv_safe(row.correlation_id),
            ])
    return path
