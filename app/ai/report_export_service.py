"""Approval-gated report export workflow (Phase 5 Task 4).

An export is a two-step operation: a request row is created (REQUESTED) and
nothing is written to disk until an administrator approves it. Approved
exports are limited to existing reports and to a managed export folder inside
the application data directory (never arbitrary paths).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from app import database, teacher_reports
from app.ai import conversation_service as conv
from app.ai.ai_security import redact_secrets
from app.export_models import ReportExport

ALLOWED_REPORTS = tuple(code for code, _label in teacher_reports.REPORT_DEFINITIONS)
ALLOWED_FORMATS = ("CSV", "PDF")
EXPORT_SUBDIR = "exports"


class ReportExportError(ValueError):
    """Raised when a report export request or execution is invalid."""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _export_root() -> Path:
    root = (Path(database.DATA_DIR).resolve() / EXPORT_SUBDIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def request_export(report_code: str, params: dict[str, Any] | None = None, *,
                   export_format: str = "CSV", requested_by: str = "operator") -> dict[str, Any]:
    """Create a REQUESTED export row; no file is written at this stage."""
    code = (report_code or "").strip().upper()
    if code not in ALLOWED_REPORTS:
        raise ReportExportError("Unknown report code. Allowed: " + ", ".join(ALLOWED_REPORTS))
    fmt = (export_format or "CSV").strip().upper()
    if fmt not in ALLOWED_FORMATS:
        raise ReportExportError("Export format must be CSV or PDF.")
    clean_params = {str(k): v for k, v in (params or {}).items() if v is not None}
    with database.SessionLocal.begin() as db:
        row = ReportExport(
            report_code=code,
            params_json=json.dumps(clean_params, ensure_ascii=False) if clean_params else None,
            export_format=fmt,
            requested_by=requested_by,
            status="REQUESTED",
            created_at=_now(),
        )
        db.add(row)
        db.flush()
        export_id = int(row.export_id)
    conv.log_activity("REPORT_EXPORT_REQUESTED", module="Reports", status="REQUESTED",
                      detail=f"export_id={export_id} code={code} format={fmt}")
    return {"export_id": export_id, "report_code": code, "export_format": fmt,
            "status": "REQUESTED", "params": clean_params}


def get_export(export_id: int) -> dict[str, Any] | None:
    with database.SessionLocal() as db:
        row = db.get(ReportExport, int(export_id))
        if row is None:
            return None
        try:
            params = json.loads(row.params_json or "{}")
        except (TypeError, ValueError):
            params = {}
        if not isinstance(params, dict):
            params = {}
        return {
            "export_id": row.export_id, "report_code": row.report_code,
            "params": params,
            "export_format": row.export_format, "requested_by": row.requested_by,
            "status": row.status, "file_path": row.file_path,
            "created_at": row.created_at, "completed_at": row.completed_at, "error": row.error,
        }


def list_exports(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with database.SessionLocal() as db:
        stmt = select(ReportExport)
        if status:
            stmt = stmt.where(ReportExport.status == status)
        rows = db.scalars(stmt.order_by(ReportExport.export_id.desc()).limit(int(limit))).all()
        return [
            {"export_id": r.export_id, "report_code": r.report_code, "export_format": r.export_format,
             "requested_by": r.requested_by, "status": r.status, "file_path": r.file_path,
             "created_at": r.created_at, "completed_at": r.completed_at, "error": r.error}
            for r in rows
        ]


def reject_export(export_id: int, *, actor: str, reason: str | None = None) -> dict[str, Any]:
    with database.SessionLocal.begin() as db:
        row = db.get(ReportExport, int(export_id))
        if row is None:
            raise ReportExportError("Export request not found.")
        if row.status != "REQUESTED":
            raise ReportExportError(f"Only REQUESTED exports can be rejected (current: {row.status}).")
        row.status = "REJECTED"
        row.error = (reason or "Rejected by operator")[:500]
        row.completed_at = _now()
        db.flush()
    conv.log_activity("REPORT_EXPORT_REJECTED", module="Reports", status="REJECTED",
                      detail=f"export_id={export_id} by={actor}")
    return get_export(export_id)


def execute_export(export_id: int, *, actor: str) -> dict[str, Any]:
    """Build the report and write CSV/PDF under DATA_DIR/exports after approval.

    The request row is claimed atomically (REQUESTED -> APPROVED) inside the
    first transaction so two concurrent calls can never write the same report
    twice. Only the claimer may move the row to EXPORTED/FAILED afterwards.
    """
    eid = int(export_id)
    with database.SessionLocal.begin() as db:
        row = db.get(ReportExport, eid)
        if row is None:
            raise ReportExportError("Export request not found.")
        if row.status != "REQUESTED":
            raise ReportExportError(f"Export {eid} cannot be executed from status {row.status}.")
        code = row.report_code
        fmt = row.export_format
        try:
            params = json.loads(row.params_json or "{}")
        except (TypeError, ValueError) as exc:
            raise ReportExportError("Stored export parameters are not valid JSON.") from exc
        if not isinstance(params, dict):
            raise ReportExportError("Stored export parameters must be an object.")
        claimed = db.execute(
            update(ReportExport)
            .where(ReportExport.export_id == eid, ReportExport.status == "REQUESTED")
            .values(status="APPROVED")
        )
        if claimed.rowcount != 1:
            raise ReportExportError(f"Export {eid} was already claimed by another execution.")
        db.flush()

    target: Path | None = None
    try:
        report = teacher_reports.build_report(code, **params)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{code.lower()}-{eid}-{stamp}.{fmt.lower()}"
        target = (_export_root() / filename).resolve()
        if _export_root() not in target.parents:
            raise ReportExportError("Export path is outside the managed export folder.")
        if fmt == "CSV":
            teacher_reports.export_csv(report, str(target))
        else:
            teacher_reports.export_pdf(report, str(target))
    except Exception as exc:
        safe_error = redact_secrets(str(exc))[:500]
        with database.SessionLocal.begin() as db:
            db.execute(
                update(ReportExport)
                .where(ReportExport.export_id == eid, ReportExport.status == "APPROVED")
                .values(status="FAILED", error=safe_error, completed_at=_now())
            )
        conv.log_activity("REPORT_EXPORT_FAILED", module="Reports", status="FAILED",
                          detail=f"export_id={eid} error={redact_secrets(str(exc))[:200]}")
        raise ReportExportError(f"Report export failed: {redact_secrets(str(exc))}") from exc

    with database.SessionLocal.begin() as db:
        done = db.execute(
            update(ReportExport)
            .where(ReportExport.export_id == eid, ReportExport.status == "APPROVED")
            .values(status="EXPORTED", file_path=str(target), completed_at=_now())
        )
        if done.rowcount != 1:
            db.rollback()
            if target is not None and target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
            raise ReportExportError(f"Export {eid} changed state while writing; the file was removed.")
    conv.log_activity("REPORT_EXPORT_EXECUTED", module="Reports", status="EXPORTED",
                      detail=f"export_id={eid} by={actor} code={code} format={fmt}")
    return get_export(eid)
