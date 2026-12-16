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

            CREATE INDEX IF NOT EXISTS ix_ai_messages_conv ON ai_messages(conversation_id, message_id);
            CREATE INDEX IF NOT EXISTS ix_ai_approvals_status ON ai_approvals(status, approval_id);
            CREATE INDEX IF NOT EXISTS ix_ai_activity_created ON ai_activity_logs(created_at DESC);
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
            item["sources"] = json.loads(item.pop("sources_json") or "[]")
            item["tool_calls"] = json.loads(item.pop("tool_calls_json") or "[]")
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
