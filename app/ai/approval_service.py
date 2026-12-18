# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Human-in-the-loop approval gateway for write and privileged AI actions.

Every write tool queued by the AI assistant stays ``PENDING`` until a human
reviews the structured preview and explicitly approves (or rejects) it.
Privileged actions (``admin_write``) additionally verify administrator
credentials via ``app.administrator_service.authenticate_administrator``.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from app.administrator_service import AdministratorIdentity
from app.ai import conversation_service as conv
from app.ai.ai_security import (
    AISecurityError,
    redact_secrets,
)
from app.ai.authorization import (
    AIAuthorizationService,
    AuthorizationError,
)


class ApprovalError(ValueError):
    """Raised when an approval request is missing, invalid, or unauthorized."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_result(value: str | None) -> Any:
    """Parse a stored tool result; ``null``/corrupt rows become ``None``."""
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def create_approval_request(
    tool_name: str,
    module: str,
    permission: str,
    args: dict[str, Any],
    preview_text: str,
    *,
    conversation_id: int | None = None,
    requested_by: str = "ai_assistant",
) -> int:
    if permission not in {"write", "admin_write"}:
        raise ApprovalError("Only write and admin_write tools require approval requests.")
    conv.init_ai_db()
    safe_args = json.loads(redact_secrets(json.dumps(args, ensure_ascii=False, default=str)))
    safe_preview = redact_secrets(preview_text)[:4000]
    with closing(conv._connect()) as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_approvals(
                conversation_id, tool_name, module, permission, args_json,
                preview_text, status, requested_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?, ?)
            """,
            (
                conversation_id,
                tool_name,
                module,
                permission,
                json.dumps(safe_args, ensure_ascii=False),
                safe_preview,
                requested_by,
                _now(),
            ),
        )
        conn.commit()
        approval_id = int(cur.lastrowid)
    conv.log_activity(
        "APPROVAL_REQUESTED",
        module=module,
        tool_name=tool_name,
        status="PENDING",
        detail=f"approval_id={approval_id} permission={permission}",
    )
    return approval_id


def get_approval(approval_id: int) -> dict[str, Any] | None:
    conv.init_ai_db()
    with closing(conv._connect()) as conn:
        row = conn.execute("SELECT * FROM ai_approvals WHERE approval_id = ?", (int(approval_id),)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["args"] = conv._loads_or(item.pop("args_json"), {})
    item["result"] = _load_result(item.pop("result_json"))
    return item


def list_approvals(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    conv.init_ai_db()
    with closing(conv._connect()) as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM ai_approvals WHERE status = ? ORDER BY approval_id DESC LIMIT ?",
                (status, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ai_approvals ORDER BY approval_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["args"] = conv._loads_or(item.pop("args_json"), {})
        item["result"] = _load_result(item.pop("result_json"))
        items.append(item)
    return items


def reject_approval(approval_id: int, decided_by: str = "operator", note: str = "") -> dict[str, Any]:
    item = get_approval(approval_id)
    if item is None:
        raise ApprovalError("Approval request not found.")
    if item["status"] != "PENDING":
        raise ApprovalError(f"Approval {approval_id} is already {item['status']}.")
    safe_note = redact_secrets(note)[:500]
    with closing(conv._connect()) as conn:
        conn.execute(
            "UPDATE ai_approvals SET status = 'REJECTED', decided_by = ?, decision_note = ?, decided_at = ? "
            "WHERE approval_id = ? AND status = 'PENDING'",
            ((decided_by or "operator").strip(), safe_note, _now(), int(approval_id)),
        )
        conn.commit()
    conv.log_activity(
        "APPROVAL_REJECTED",
        module=item["module"],
        tool_name=item["tool_name"],
        status="REJECTED",
        detail=f"approval_id={approval_id} by={decided_by} note={safe_note}",
    )
    return get_approval(approval_id)


def approve_and_execute(
    approval_id: int,
    executor: Callable[[str, dict[str, Any], str], Any],
    *,
    decided_by: str = "operator",
    note: str = "",
    admin_username: str | None = None,
    admin_password: str | None = None,
) -> dict[str, Any]:
    """Approve a pending request, verify admin auth if required, execute once, and log.

    Deterministic safety checks:
    * A human must decide: the AI assistant name is rejected outright, so the
      model can never approve its own draft.
    * ``admin_write`` actions re-verify the Administrator username/password and
      record the authenticated administrator as the actor.
    * A request can only be decided while PENDING (single execution).
    """
    item = get_approval(approval_id)
    if item is None:
        raise ApprovalError("Approval request not found.")
    if item["status"] != "PENDING":
        raise ApprovalError(f"Approval {approval_id} cannot be executed from status {item['status']}.")

    auth = AIAuthorizationService()
    admin_id: int | None = None
    try:
        actor, admin_id = auth.authorize_approval(
            permission=item["permission"],
            decided_by=decided_by,
            admin_username=admin_username,
            admin_password=admin_password,
            action=f"AI_APPROVAL_AUTH_FAILED:{item['tool_name']}",
        )
    except (AuthorizationError, AISecurityError) as exc:
        conv.log_activity(
            "APPROVAL_BLOCKED",
            module=item["module"],
            tool_name=item["tool_name"],
            status="BLOCKED",
            detail=f"approval_id={approval_id} reason={'admin_auth_failed' if item['permission'] == 'admin_write' else 'ai_self_approval'}",
        )
        conv.record_tool_execution(
            tool_name=item["tool_name"], action_category="APPROVAL", status="BLOCKED",
            conversation_id=item.get("conversation_id"),
            actor_administrator_id=admin_id,
            permission=item["permission"],
            approval_status="REJECTED", approval_id=approval_id,
            error_code="APPROVAL_NOT_AUTHORIZED",
            detail=str(exc),
        )
        raise ApprovalError(str(exc)) from exc

    if item["permission"] == "admin_write" and admin_id is not None:
        from app import auth_session

        # The administrator credentials were verified above; the privileged
        # service call that runs next is authorized by that verified identity.
        auth_session.session._identity = AdministratorIdentity(admin_id=int(admin_id), username=actor)
    safe_note = redact_secrets(note)[:500]
    now = _now()
    with closing(conv._connect()) as conn:
        updated = conn.execute(
            "UPDATE ai_approvals SET status = 'APPROVED', decided_by = ?, decision_note = ?, decided_at = ? "
            "WHERE approval_id = ? AND status = 'PENDING'",
            (actor, safe_note, now, int(approval_id)),
        )
        conn.commit()
        if updated.rowcount != 1:
            raise ApprovalError("Approval request was already decided.")

    try:
        result = executor(item["tool_name"], item["args"], actor)
        result_json = redact_secrets(json.dumps(result, ensure_ascii=False, default=str))
        with closing(conv._connect()) as conn:
            conn.execute(
                "UPDATE ai_approvals SET status = 'EXECUTED', result_json = ?, executed_at = ? "
                "WHERE approval_id = ?",
                (result_json, _now(), int(approval_id)),
            )
            conn.commit()
        conv.log_activity(
            "APPROVAL_EXECUTED",
            module=item["module"],
            tool_name=item["tool_name"],
            status="EXECUTED",
            detail=f"approval_id={approval_id} by={actor}",
        )
        conv.mark_approval_executed(
            approval_id=approval_id,
            actor_administrator_id=admin_id,
            confirmed_by=actor,
        )
        return get_approval(approval_id)
    except Exception as exc:
        err_text = redact_secrets(str(exc))[:1000]
        with closing(conv._connect()) as conn:
            conn.execute(
                "UPDATE ai_approvals SET status = 'FAILED', result_json = ?, executed_at = ? "
                "WHERE approval_id = ?",
                (json.dumps({"error": err_text}, ensure_ascii=False), _now(), int(approval_id)),
            )
            conn.commit()
        conv.log_activity(
            "APPROVAL_FAILED",
            module=item["module"],
            tool_name=item["tool_name"],
            status="FAILED",
            detail=f"approval_id={approval_id} error={err_text}",
        )
        conv.record_tool_execution(
            tool_name=item["tool_name"], action_category="APPROVAL", status="FAILED",
            conversation_id=item.get("conversation_id"),
            actor_administrator_id=admin_id, permission=item["permission"],
            approval_status="APPROVED", approval_id=approval_id,
            error_code=type(exc).__name__, detail=err_text,
        )
        raise ApprovalError(err_text) from exc
