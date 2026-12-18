# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Local SQLite storage for AI conversations, approvals, voice history and activity logs.

Stored in a dedicated database (``DATA_DIR / "ai_assistant.db"``) so the core
AAMS database schema remains at version 9 and Safe Start Fresh never destroys
the audit history of approvals or reset operations.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import database
from app.ai.ai_security import redact_secrets

AI_DB_FILENAME = "ai_assistant.db"
_custom_ai_db_path: Path | None = None


def set_ai_db_path(path: Path | str | None) -> None:
    """Override the AI database path (used by tests for complete isolation)."""
    global _custom_ai_db_path
    _custom_ai_db_path = Path(path).resolve() if path is not None else None


def get_ai_db_path() -> Path:
    if _custom_ai_db_path is not None:
        return _custom_ai_db_path
    return Path(database.DATA_DIR).resolve() / AI_DB_FILENAME


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _loads_or(value: str | None, default: Any) -> Any:
    """Parse persisted JSON, falling back to ``default`` on corrupt rows."""
    if not value:
        return default
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _connect() -> sqlite3.Connection:
    path = get_ai_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_ai_db() -> Path:
    """Create AI assistant tables if they do not exist yet."""
    path = get_ai_db_path()
    with closing(_connect()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ai_conversations (
                conversation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                module_context TEXT,
                language TEXT DEFAULT 'en',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'error')),
                content TEXT NOT NULL,
                sources_json TEXT,
                tool_calls_json TEXT,
                model_id TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES ai_conversations(conversation_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS ai_approvals (
                approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER,
                tool_name TEXT NOT NULL,
                module TEXT NOT NULL,
                permission TEXT NOT NULL CHECK (permission IN ('write', 'admin_write')),
                args_json TEXT NOT NULL,
                preview_text TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXECUTED', 'FAILED')),
                requested_by TEXT,
                decided_by TEXT,
                decision_note TEXT,
                result_json TEXT,
                created_at TEXT NOT NULL,
                decided_at TEXT,
                executed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ai_activity_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                module TEXT,
                tool_name TEXT,
                status TEXT NOT NULL,
                duration_ms INTEGER,
                char_count INTEGER,
                detail TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_voice_history (
                history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                voice_session_id INTEGER,
                mode TEXT NOT NULL CHECK (mode IN ('STT', 'TTS', 'RECORD', 'IMPORT')),
                language TEXT,
                duration_seconds REAL,
                preview_text TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_tool_executions (
                execution_id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER,
                actor_administrator_id INTEGER,
                tool_name TEXT NOT NULL,
                action_category TEXT NOT NULL,
                permission TEXT,
                target_entity_type TEXT,
                target_entity_id TEXT,
                arguments_fingerprint TEXT,
                parameters TEXT,
                status TEXT NOT NULL,
                approval_status TEXT,
                approval_id INTEGER,
                error_code TEXT,
                duration_ms INTEGER,
                created_at TEXT NOT NULL,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ai_execution_audit (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id INTEGER,
                conversation_id INTEGER,
                actor_administrator_id INTEGER,
                tool_name TEXT,
                action_category TEXT NOT NULL,
                target_entity_type TEXT,
                target_entity_id TEXT,
                status TEXT NOT NULL,
                approval_status TEXT,
                error_code TEXT,
                detail TEXT,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY (execution_id) REFERENCES ai_tool_executions(execution_id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS ix_ai_messages_conv ON ai_messages(conversation_id, message_id);
            CREATE INDEX IF NOT EXISTS ix_ai_approvals_status ON ai_approvals(status, approval_id);
            CREATE INDEX IF NOT EXISTS ix_ai_activity_created ON ai_activity_logs(created_at DESC);
            CREATE INDEX IF NOT EXISTS ix_ai_tool_exec_conv ON ai_tool_executions(conversation_id, execution_id);
            CREATE INDEX IF NOT EXISTS ix_ai_tool_exec_tool ON ai_tool_executions(tool_name, created_at DESC);
            CREATE INDEX IF NOT EXISTS ix_ai_exec_audit_created ON ai_execution_audit(created_at DESC);
            CREATE INDEX IF NOT EXISTS ix_ai_exec_audit_tool ON ai_execution_audit(tool_name, created_at DESC);
            """
        )
        conn.commit()
    return path


def create_conversation(title: str = "New chat", *, module_context: str | None = None,
                        language: str = "en") -> int:
    init_ai_db()
    now = _now()
    safe_title = redact_secrets((title or "New chat").strip())[:160] or "New chat"
    with closing(_connect()) as conn:
        cur = conn.execute(
            "INSERT INTO ai_conversations(title, module_context, language, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (safe_title, module_context, language, now, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def rename_conversation(conversation_id: int, title: str) -> None:
    init_ai_db()
    safe_title = redact_secrets((title or "").strip())[:160]
    if not safe_title:
        raise ValueError("Conversation title cannot be empty.")
    with closing(_connect()) as conn:
        conn.execute(
            "UPDATE ai_conversations SET title = ?, updated_at = ? WHERE conversation_id = ?",
            (safe_title, _now(), conversation_id),
        )
        conn.commit()


def delete_conversation(conversation_id: int) -> None:
    init_ai_db()
    with closing(_connect()) as conn:
        conn.execute("DELETE FROM ai_conversations WHERE conversation_id = ?", (conversation_id,))
        conn.commit()


def list_conversations(query: str = "", limit: int = 100) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        if query.strip():
            pattern = f"%{query.strip()}%"
            rows = conn.execute(
                """
                SELECT c.*, COUNT(m.message_id) AS message_count
                FROM ai_conversations c
                LEFT JOIN ai_messages m ON m.conversation_id = c.conversation_id
                WHERE c.title LIKE ?
                GROUP BY c.conversation_id
                ORDER BY c.updated_at DESC, c.conversation_id DESC
                LIMIT ?
                """,
                (pattern, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.*, COUNT(m.message_id) AS message_count
                FROM ai_conversations c
                LEFT JOIN ai_messages m ON m.conversation_id = c.conversation_id
                GROUP BY c.conversation_id
                ORDER BY c.updated_at DESC, c.conversation_id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]


def add_message(conversation_id: int, role: str, content: str, *,
                sources: list[dict[str, str]] | None = None,
                tool_calls: list[dict[str, Any]] | None = None,
                model_id: str | None = None,
                extra_secrets: tuple[str, ...] = ()) -> int:
    init_ai_db()
    if role not in {"user", "assistant", "system", "error"}:
        raise ValueError(f"Unsupported message role: {role}")
    now = _now()
    safe_content = redact_secrets(content, extra_secrets)
    sources_json = json.dumps(sources or [], ensure_ascii=False)
    tools_json = json.dumps(tool_calls or [], ensure_ascii=False)
    with closing(_connect()) as conn:
        cur = conn.execute(
            "INSERT INTO ai_messages(conversation_id, role, content, sources_json, tool_calls_json, model_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (conversation_id, role, safe_content, sources_json, tools_json, model_id, now),
        )
        conn.execute(
            "UPDATE ai_conversations SET updated_at = ? WHERE conversation_id = ?",
            (now, conversation_id),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_messages(conversation_id: int) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_messages WHERE conversation_id = ? ORDER BY message_id ASC",
            (conversation_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["sources"] = _loads_or(item.pop("sources_json"), [])
            item["tool_calls"] = _loads_or(item.pop("tool_calls_json"), [])
            result.append(item)
        return result


def clear_conversation(conversation_id: int) -> None:
    init_ai_db()
    with closing(_connect()) as conn:
        conn.execute("DELETE FROM ai_messages WHERE conversation_id = ?", (conversation_id,))
        conn.execute(
            "UPDATE ai_conversations SET updated_at = ? WHERE conversation_id = ?",
            (_now(), conversation_id),
        )
        conn.commit()


def log_activity(event_type: str, *, module: str | None = None, tool_name: str | None = None,
                 status: str = "OK", duration_ms: int | None = None, char_count: int | None = None,
                 detail: str | None = None, extra_secrets: tuple[str, ...] = ()) -> int:
    init_ai_db()
    safe_detail = redact_secrets(detail, extra_secrets)[:1000] if detail else None
    with closing(_connect()) as conn:
        cur = conn.execute(
            "INSERT INTO ai_activity_logs(event_type, module, tool_name, status, duration_ms, char_count, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event_type[:60], module, tool_name, status[:40], duration_ms, char_count, safe_detail, _now()),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_activity_logs(limit: int = 200) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_activity_logs ORDER BY log_id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]


def usage_summary() -> dict[str, Any]:
    init_ai_db()
    with closing(_connect()) as conn:
        conversations = conn.execute("SELECT COUNT(*) FROM ai_conversations").fetchone()[0]
        messages = conn.execute("SELECT COUNT(*) FROM ai_messages").fetchone()[0]
        tool_events = conn.execute("SELECT COUNT(*) FROM ai_activity_logs WHERE tool_name IS NOT NULL").fetchone()[0]
        blocked = conn.execute("SELECT COUNT(*) FROM ai_activity_logs WHERE status = 'BLOCKED'").fetchone()[0]
        pending_approvals = conn.execute("SELECT COUNT(*) FROM ai_approvals WHERE status = 'PENDING'").fetchone()[0]
        executed_approvals = conn.execute("SELECT COUNT(*) FROM ai_approvals WHERE status = 'EXECUTED'").fetchone()[0]
        voice_count = conn.execute("SELECT COUNT(*) FROM ai_voice_history").fetchone()[0]
    return {
        "conversations": conversations,
        "messages": messages,
        "tool_events": tool_events,
        "blocked_events": blocked,
        "pending_approvals": pending_approvals,
        "executed_approvals": executed_approvals,
        "voice_events": voice_count,
    }


def log_voice_event(mode: str, *, voice_session_id: int | None = None, language: str | None = None,
                    duration_seconds: float | None = None, preview_text: str | None = None,
                    status: str = "OK") -> int:
    init_ai_db()
    safe_preview = redact_secrets(preview_text)[:300] if preview_text else None
    with closing(_connect()) as conn:
        cur = conn.execute(
            "INSERT INTO ai_voice_history(voice_session_id, mode, language, duration_seconds, preview_text, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (voice_session_id, mode, language, duration_seconds, safe_preview, status[:40], _now()),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_voice_history(limit: int = 100) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_voice_history ORDER BY history_id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- Task 9 entities
def record_tool_execution(
    *,
    tool_name: str,
    action_category: str,
    status: str,
    conversation_id: int | None = None,
    actor_administrator_id: int | None = None,
    permission: str | None = None,
    target_entity_type: str | None = None,
    target_entity_id: str | None = None,
    arguments_fingerprint: str | None = None,
    parameters: dict[str, Any] | None = None,
    approval_status: str | None = None,
    approval_id: int | None = None,
    error_code: str | None = None,
    duration_ms: int | None = None,
    detail: str | None = None,
) -> int:
    """Persist an AIToolExecution row and a matching AIExecutionAudit row.

    Only a redacted, allow-listed ``parameters`` snapshot is stored: raw query
    text is replaced by its fingerprint to avoid keeping unnecessary personal
    data in the audit trail.
    """
    init_ai_db()
    now = _now()
    safe_parameters = None
    if parameters:
        safe_parameters = redact_secrets(json.dumps(parameters, ensure_ascii=False, default=str))[:2000]
    safe_detail = redact_secrets(detail)[:1000] if detail else None
    with closing(_connect()) as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_tool_executions(
                conversation_id, actor_administrator_id, tool_name, action_category,
                permission, target_entity_type, target_entity_id, arguments_fingerprint,
                parameters, status, approval_status, approval_id, error_code,
                duration_ms, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id, actor_administrator_id, tool_name, action_category,
                permission, target_entity_type, target_entity_id, arguments_fingerprint,
                safe_parameters, status, approval_status, approval_id, error_code,
                duration_ms, now, None if status in {"QUEUED", "PENDING", "RUNNING"} else now,
            ),
        )
        execution_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO ai_execution_audit(
                execution_id, conversation_id, actor_administrator_id, tool_name,
                action_category, target_entity_type, target_entity_id, status,
                approval_status, error_code, detail, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_id, conversation_id, actor_administrator_id, tool_name,
                action_category, target_entity_type, target_entity_id, status,
                approval_status, error_code, safe_detail, now,
                None if status in {"QUEUED", "PENDING", "RUNNING"} else now,
            ),
        )
        conn.commit()
        return execution_id


def complete_tool_execution(
    execution_id: int,
    *,
    status: str,
    approval_status: str | None = None,
    approval_id: int | None = None,
    error_code: str | None = None,
    detail: str | None = None,
    action_category: str | None = None,
) -> None:
    """Mark an existing tool execution (and its audit row) complete."""
    init_ai_db()
    now = _now()
    safe_detail = redact_secrets(detail)[:1000] if detail else None
    with closing(_connect()) as conn:
        conn.execute(
            "UPDATE ai_tool_executions SET status = ?, approval_status = COALESCE(?, approval_status), "
            "approval_id = COALESCE(?, approval_id), error_code = COALESCE(?, error_code), "
            "completed_at = ? WHERE execution_id = ?",
            (status, approval_status, approval_id, error_code, now, int(execution_id)),
        )
        conn.execute(
            "INSERT INTO ai_execution_audit(execution_id, conversation_id, actor_administrator_id, "
            "tool_name, action_category, target_entity_type, target_entity_id, status, approval_status, "
            "error_code, detail, created_at, completed_at) "
            "SELECT execution_id, conversation_id, actor_administrator_id, tool_name, "
            "COALESCE(?, action_category), target_entity_type, target_entity_id, ?, ?, ?, ?, ?, ? "
            "FROM ai_tool_executions WHERE execution_id = ?",
            (
                action_category, status, approval_status, error_code, safe_detail, now, now,
                int(execution_id),
            ),
        )
        conn.commit()


def mark_approval_executed(*, approval_id: int, actor_administrator_id: int | None = None,
                           confirmed_by: str) -> int:
    """Update the original QUEUED execution row to EXECUTED after human approval."""
    init_ai_db()
    now = _now()
    detail = redact_secrets(f"approval_id={approval_id} confirmed_by={confirmed_by}")[:1000]
    with closing(_connect()) as conn:
        cur = conn.execute(
            "UPDATE ai_tool_executions SET status = 'EXECUTED', approval_status = 'APPROVED', "
            "actor_administrator_id = COALESCE(?, actor_administrator_id), completed_at = ?, "
            "error_code = NULL WHERE approval_id = ? AND status IN ('QUEUED', 'PENDING')",
            (actor_administrator_id, now, int(approval_id)),
        )
        changed = cur.rowcount or 0
        conn.commit()
    if not changed:
        record_tool_execution(
            tool_name=f"approval:{approval_id}", action_category="APPROVAL", status="EXECUTED",
            actor_administrator_id=actor_administrator_id, approval_status="APPROVED",
            approval_id=approval_id, detail=detail,
        )
    else:
        with closing(_connect()) as conn:
            conn.execute(
                "INSERT INTO ai_execution_audit(execution_id, conversation_id, actor_administrator_id, "
                "tool_name, action_category, target_entity_type, target_entity_id, status, "
                "approval_status, error_code, detail, created_at, completed_at) "
                "SELECT execution_id, conversation_id, COALESCE(?, actor_administrator_id), tool_name, "
                "action_category, target_entity_type, target_entity_id, 'EXECUTED', 'APPROVED', NULL, ?, ?, ? "
                "FROM ai_tool_executions WHERE approval_id = ? ORDER BY execution_id DESC LIMIT 1",
                (actor_administrator_id, detail, now, now, int(approval_id)),
            )
            conn.commit()
    return changed


def list_tool_executions(limit: int = 100, conversation_id: int | None = None) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        if conversation_id is None:
            rows = conn.execute(
                "SELECT * FROM ai_tool_executions ORDER BY execution_id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ai_tool_executions WHERE conversation_id = ? ORDER BY execution_id DESC LIMIT ?",
                (int(conversation_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]


def list_execution_audit(limit: int = 200) -> list[dict[str, Any]]:
    init_ai_db()
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_execution_audit ORDER BY audit_id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- retention policy
def retention_policy() -> dict[str, Any]:
    """Describe the data-retention policy for the local AI assistant database.

    * Conversation transcripts are kept for ``ai_conversation_retention_days``
      (default 90 days) and can be purged on demand.
    * Tool-execution/approval audit rows are kept for ``ai_audit_retention_days``
      (default 365 days). Executed approval records are never silently deleted.
    * API keys/tokens are never written to this database (they live in
      ``DATA_DIR/ai_secrets.json`` or environment variables only).
    """
    from app.ai.model_config import load_ai_settings

    cfg = load_ai_settings()
    return {
        "conversation_retention_days": int(cfg.ai_conversation_retention_days),
        "audit_retention_days": int(cfg.ai_audit_retention_days),
        "purgeable_tables": ["ai_messages", "ai_conversations", "ai_voice_history", "ai_activity_logs"],
        "preserved_audit_tables": ["ai_approvals", "ai_tool_executions", "ai_execution_audit"],
        "secrets_location": "DATA_DIR/ai_secrets.json or environment variables (never in conversation history)",
    }


def purge_expired_history(*, conversation_days: int | None = None, activity_days: int | None = None,
                          now: str | None = None) -> dict[str, int]:
    """Delete expired conversation/activity rows according to the retention policy.

    Approval and execution-audit tables are intentionally NOT purged automatically,
    so an action trail cannot disappear with old chats.
    """
    from datetime import timedelta

    init_ai_db()
    policy = retention_policy()
    conv_days = int(conversation_days or policy["conversation_retention_days"])
    act_days = int(activity_days or policy["audit_retention_days"])
    reference = (
        # .replace keeps Python 3.10 compatibility (3.10 fromisoformat rejects "Z")
        datetime.fromisoformat(now.replace("Z", "+00:00")) if now else datetime.now(timezone.utc)  # noqa: FURB162
    )
    conv_cutoff = (reference - timedelta(days=conv_days)).isoformat(timespec="seconds")
    act_cutoff = (reference - timedelta(days=act_days)).isoformat(timespec="seconds")
    removed = {"conversations": 0, "messages": 0, "activity_logs": 0, "voice_history": 0}
    with closing(_connect()) as conn:
        old_conv_ids = [
            row[0] for row in conn.execute(
                "SELECT conversation_id FROM ai_conversations WHERE updated_at < ?", (conv_cutoff,)
            ).fetchall()
        ]
        if old_conv_ids:
            marks = ",".join("?" for _ in old_conv_ids)
            cur = conn.execute(f"DELETE FROM ai_messages WHERE conversation_id IN ({marks})", old_conv_ids)
            removed["messages"] = cur.rowcount or 0
            cur = conn.execute(f"DELETE FROM ai_conversations WHERE conversation_id IN ({marks})", old_conv_ids)
            removed["conversations"] = cur.rowcount or 0
        cur = conn.execute("DELETE FROM ai_activity_logs WHERE created_at < ?", (act_cutoff,))
        removed["activity_logs"] = cur.rowcount or 0
        cur = conn.execute("DELETE FROM ai_voice_history WHERE created_at < ?", (act_cutoff,))
        removed["voice_history"] = cur.rowcount or 0
        conn.commit()
    log_activity(
        "RETENTION_PURGE", module="ai_chat", status="OK",
        detail=f"conv_days={conv_days} act_days={act_days} removed={removed}",
    )
    return removed
