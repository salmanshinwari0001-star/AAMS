
"""Deterministic authorization for AI tool calls (Phase 5, Tasks 3, 4 and 9).

Authorization is ALWAYS decided in Python here, never by the language model.
A model response can request any tool name or argument it likes; the tool
registry consults this service before returning sensitive data or queuing a
write approval, and every decision is recorded in the AI tool-execution audit
table with the authenticated administrator (when one is available).

Rules:
* The AI is never an administrator and can never approve its own action.
  ``assert_human_decider`` rejects any decider that identifies itself as the AI.
* Sensitive read tools (fee balances, monthly financial summaries, salaries,
  guardian communication history) require a configured Administrator account.
* Financial write tools (``admin_write``) require re-authentication with the
  Administrator username/password at approval time.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from app import administrator_service
from app.ai.ai_security import AISecurityError, verify_admin_authorization

AI_ACTOR_NAMES = frozenset({"ai_assistant", "ai", "assistant", "model", "agent", "smolagents"})

SENSITIVE_READ_MODULES = frozenset({"Fees", "Finance", "Payroll", "WhatsApp"})

# Action categories used in the execution audit trail.
ACTION_READ = "READ"
ACTION_DRAFT = "PREPARE_DRAFT"
ACTION_WRITE = "WRITE"
ACTION_EXPORT = "EXPORT"
ACTION_MESSAGE = "MESSAGE"


class AuthorizationError(PermissionError):
    """Raised when a requested AI action is not authorized."""


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str
    requires_admin_credentials: bool = False
    administrator_id: int | None = None


class AIAuthorizationService:
    """Answers 'may this tool run, for whom, with which approval level?'."""

    def administrator(self):
        """Return the configured single Administrator row, or ``None``."""
        try:
            return administrator_service.get_administrator()
        except Exception:  # noqa: BLE001 -- missing/mocked DB must never crash authorization
            return None

    def administrator_configured(self) -> bool:
        return self.administrator() is not None

    def authenticated_administrator_id(self) -> int | None:
        admin = self.administrator()
        return int(admin.admin_id) if admin is not None else None

    def can_read_sensitive(self) -> tuple[bool, str, bool, int | None]:
        """Sensitive read tools require a configured Administrator account.

        Returns ``(allowed, reason, requires_admin_credentials, admin_id)``. The
        third element is always False here: the tool registry withholds the data
        outright (it never merely asks the model to behave).
        """
        admin = self.administrator()
        if admin is not None:
            return True, "Administrator account is configured.", False, int(admin.admin_id)
        return (
            False,
            (
                "Administrator authorization required: configure the Administrator account before "
                "viewing fee, finance, salary or communication records through the AI assistant."
            ),
            False,
            None,
        )

    def check_read(self, *, module: str, sensitive: bool) -> AuthorizationDecision:
        if not sensitive:
            return AuthorizationDecision(True, "Read-only tool permitted.", administrator_id=None)
        allowed, reason, requires_credentials, admin_id = self.can_read_sensitive()
        return AuthorizationDecision(
            allowed=allowed,
            reason=reason,
            requires_admin_credentials=requires_credentials,
            administrator_id=admin_id if allowed else None,
        )

    def check_write(self, *, permission: str) -> AuthorizationDecision:
        """Write/admin_write tools are never executed by the model; they are queued."""
        if permission not in {"write", "admin_write"}:
            return AuthorizationDecision(False, "Unknown write permission level.")
        admin_id = self.authenticated_administrator_id()
        return AuthorizationDecision(
            allowed=True,
            reason="Queued for explicit human approval." + (
                " Administrator re-authentication is required at approval time."
                if permission == "admin_write" else ""
            ),
            requires_admin_credentials=permission == "admin_write",
            administrator_id=admin_id,
        )

    def authorize_approval(
        self,
        *,
        permission: str,
        decided_by: str,
        admin_username: str | None = None,
        admin_password: str | None = None,
        action: str = "AI_APPROVAL_AUTH_FAILED",
    ) -> tuple[str, int | None]:
        """Verify the human decider and return ``(actor_name, administrator_id)``.

        The AI can never approve its own draft: any decider name that resolves to
        the assistant is rejected before credentials are even examined.
        """
        actor = (decided_by or "").strip()
        if not actor:
            raise AuthorizationError("A human operator must confirm this action.")
        if actor.lower() in AI_ACTOR_NAMES:
            raise AuthorizationError("The AI assistant cannot approve its own action.")
        if permission == "admin_write":
            identity = verify_admin_authorization(admin_username or "", admin_password or "", action=action)
            return identity.username, int(identity.admin_id)
        return actor, self.authenticated_administrator_id()

    def require_admin_credentials(self, username: str, password: str, *, action: str) -> Any:
        if not (username or "").strip() or not password:
            raise AISecurityError("Administrator username and password are required for this action.")
        return verify_admin_authorization(username, password, action=action)


def arguments_fingerprint(arguments: dict[str, Any]) -> str:
    """Return a short, stable, privacy-safe fingerprint of sensitive arguments.

    Used in the audit log so sensitive queries (e.g. a student name search) are
    traceable without storing unnecessary personal data.
    """
    canonical = "&".join(f"{k}={arguments[k]!r}" for k in sorted(arguments or {}))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


_authorization = AIAuthorizationService()


def get_authorization_service() -> AIAuthorizationService:
    return _authorization
