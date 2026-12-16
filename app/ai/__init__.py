"""Adeeb AI Assistant service layer for AAMS.

All operations run locally inside the desktop Python process using
narrowly scoped tools, Pydantic validation, deterministic authorization,
and human-in-the-loop approvals for write actions.
"""
from app.ai.ai_security import (
    AISecurityError,
    inspect_for_injection,
    is_forbidden_operation,
    redact_secrets,
    sanitize_markdown_for_display,
    wrap_untrusted_content,
)
from app.ai.model_config import AISettings, load_ai_settings, save_ai_settings

__all__ = [
    "AISecurityError",
    "AISettings",
    "inspect_for_injection",
    "is_forbidden_operation",
    "load_ai_settings",
    "redact_secrets",
    "sanitize_markdown_for_display",
    "save_ai_settings",
    "wrap_untrusted_content",
]
