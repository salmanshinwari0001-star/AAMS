# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Single-administrator authentication, session management and authorization.

The desktop application has exactly one administrator row (`admin_id = 1`).
Passwords are stored only as salted PBKDF2-HMAC-SHA256 hashes; plaintext
passwords and hashes are never written to the database logs or audit trail.
This module is standard-library + SQLAlchemy only so it runs on Python 3.10+.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.academic_models import Administrator
from app.audit_service import log_audit_in_session, new_correlation_id
from app.database import SessionLocal

PBKDF2_ITERATIONS = 200_000
PASSWORD_MIN_LENGTH = 8
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
DEFAULT_SESSION_TIMEOUT_MINUTES = 15


class AdministrationError(ValueError):
    """Raised when administrator credentials or authorization are invalid."""


@dataclass(frozen=True)
class AdministratorIdentity:
    admin_id: int
    username: str


@dataclass
class AdministratorSession:
    token: str
    admin_id: int
    username: str
    login_at: datetime
    last_activity_at: datetime
    timeout_minutes: int


# In-memory session state (never persisted to disk; cleared on logout/lock/exit).
_active_session: AdministratorSession | None = None
_session_enforcement: bool = os.environ.get("AMS_REQUIRE_AUTH", "") == "1"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def set_session_enforcement(enabled: bool) -> None:
    """Enable or disable strict session checks for legacy direct-ID service APIs.

    The desktop GUI (`MainWindow.run()`) always turns enforcement ON at startup.
    """
    global _session_enforcement
    _session_enforcement = bool(enabled)


def is_session_enforcement_enabled() -> bool:
    return _session_enforcement


def hash_password(password: str, *, salt: str | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Return a self-describing PBKDF2-HMAC-SHA256 hash string."""
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        raise AdministrationError(f"Administrator password must be at least {PASSWORD_MIN_LENGTH} characters.")
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Compare a plaintext password with a stored PBKDF2 hash in constant time."""
    if not stored_hash or stored_hash.count("$") != 3:
        return False
    try:
        algorithm, iterations_text, salt, expected = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        if iterations <= 0 or not salt or not expected:
            return False
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt.encode("utf-8"), iterations).hex()
    return hmac.compare_digest(candidate, expected)


def _audit(
    db,
    action: str,
    detail: str,
    actor: str | None,
    *,
    administrator_id: int | None = None,
    result: str = "SUCCESS",
    reason: str | None = None,
    correlation_id: str | None = None,
) -> None:
    log_audit_in_session(
        db,
        action=action,
        action_type=action,
        entity_type="administrator_accounts",
        entity_id=administrator_id or 1,
        administrator_id=administrator_id,
        actor=actor,
        description=detail,
        reason=reason,
        result=result,
        source_module="administrator_service",
        correlation_id=correlation_id,
        changed_fields=detail,
    )


def get_administrator(db=None) -> Administrator | None:
    """Return the single administrator row, if one has been configured."""
    if db is not None:
        return db.scalar(select(Administrator).where(Administrator.admin_id == 1))
    with SessionLocal() as local:
        return local.scalar(select(Administrator).where(Administrator.admin_id == 1))


def has_administrator() -> bool:
    return get_administrator() is not None


def create_administrator(username: str, password: str, actor: str | None = None) -> int:
    """Create the single administrator account when none exists yet."""
    username = (username or "").strip()
    if not username:
        raise AdministrationError("Administrator username is required.")
    password_hash = hash_password(password)
    with SessionLocal.begin() as db:
        if db.get(Administrator, 1) is not None:
            raise AdministrationError("An administrator account already exists; change its password instead.")
        now = _now().isoformat()
        row = Administrator(
            admin_id=1,
            username=username,
            password_hash=password_hash,
            created_at=now,
            password_changed_at=now,
            failed_attempts=0,
            is_active=1,
            session_timeout_minutes=DEFAULT_SESSION_TIMEOUT_MINUTES,
        )
        db.add(row)
        db.flush()
        _audit(
            db,
            "CREATE_ADMINISTRATOR",
            f"username={username}",
            actor or username,
            administrator_id=row.admin_id,
            result="SUCCESS",
        )
        return row.admin_id


def _is_locked(admin: Administrator) -> bool:
    if not admin.locked_until:
        return False
    try:
        locked_until = datetime.fromisoformat(admin.locked_until)
    except ValueError:
        return False
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    return locked_until > _now()


def _record_failed_attempt(db, admin: Administrator, failed_action: str, correlation_id: str | None = None) -> None:
    admin.failed_attempts = (admin.failed_attempts or 0) + 1
    if admin.failed_attempts >= MAX_FAILED_ATTEMPTS:
        admin.locked_until = (_now() + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
    _audit(
        db,
        failed_action,
        f"failed attempts={admin.failed_attempts}",
        admin.username,
        administrator_id=admin.admin_id,
        result="FAILURE",
        correlation_id=correlation_id,
    )


def change_administrator_password(
    current_password: str,
    new_password: str,
    *,
    username: str | None = None,
    actor: str | None = None,
) -> None:
    """Change the administrator password after verifying the current password."""
    if not isinstance(new_password, str) or len(new_password) < PASSWORD_MIN_LENGTH:
        raise AdministrationError(f"New administrator password must be at least {PASSWORD_MIN_LENGTH} characters.")
    if current_password == new_password:
        raise AdministrationError("New password must differ from the current password.")
    cid = new_correlation_id()
    with SessionLocal.begin() as db:
        admin = get_administrator(db)
        if admin is None:
            raise AdministrationError("No administrator account is configured.")
        if username is not None and admin.username != username.strip():
            _audit(
                db,
                "CHANGE_ADMINISTRATOR_PASSWORD_FAILED",
                "unknown administrator username attempted",
                username,
                result="FAILURE",
                correlation_id=cid,
            )
            raise AdministrationError("Administrator username or password is incorrect.")
        if _is_locked(admin):
            _audit(
                db,
                "CHANGE_ADMINISTRATOR_PASSWORD_FAILED",
                "locked administrator account attempted",
                admin.username,
                administrator_id=admin.admin_id,
                result="DENIED",
                correlation_id=cid,
            )
            raise AdministrationError("Administrator account is temporarily locked after failed sign-in attempts.")
        if not verify_password(current_password, admin.password_hash):
            with SessionLocal.begin() as audit_db:
                failed = get_administrator(audit_db)
                if failed is not None:
                    _record_failed_attempt(audit_db, failed, "CHANGE_ADMINISTRATOR_PASSWORD_FAILED", cid)
            raise AdministrationError("Current administrator password is incorrect.")
        admin.password_hash = hash_password(new_password)
        admin.password_changed_at = _now().isoformat()
        admin.failed_attempts = 0
        admin.locked_until = None
        _audit(
            db,
            "CHANGE_ADMINISTRATOR_PASSWORD",
            "password hash updated",
            actor or admin.username,
            administrator_id=admin.admin_id,
            result="SUCCESS",
            correlation_id=cid,
        )


def authenticate_administrator(
    username: str,
    password: str,
    *,
    action: str = "ADMINISTRATOR_AUTH_FAILED",
    record_login_success: bool = False,
) -> AdministratorIdentity:
    """Verify administrator credentials and return a detached identity.

    Failed attempts are counted and audited in a separate committed transaction
    so a rejected protected action cannot erase its audit trail.
    """
    username = (username or "").strip()
    cid = new_correlation_id()
    with SessionLocal() as db:
        admin = get_administrator(db)
        if admin is None:
            raise AdministrationError("No administrator account is configured.")
        if not getattr(admin, "is_active", 1):
            with SessionLocal.begin() as audit_db:
                _audit(
                    audit_db, action, "inactive administrator account attempted", username or "unknown",
                    administrator_id=admin.admin_id, result="DENIED", correlation_id=cid,
                )
            raise AdministrationError("Administrator account is inactive.")
        if admin.username != username:
            with SessionLocal.begin() as audit_db:
                _audit(
                    audit_db, action, "unknown administrator username attempted", username or "unknown",
                    result="FAILURE", correlation_id=cid,
                )
            raise AdministrationError("Administrator username or password is incorrect.")
        if _is_locked(admin):
            with SessionLocal.begin() as audit_db:
                _audit(
                    audit_db, action, "locked administrator account attempted", username,
                    administrator_id=admin.admin_id, result="DENIED", correlation_id=cid,
                )
            raise AdministrationError("Administrator account is temporarily locked after failed sign-in attempts.")
        if not verify_password(password, admin.password_hash):
            with SessionLocal.begin() as audit_db:
                failed = get_administrator(audit_db)
                if failed is not None:
                    _record_failed_attempt(audit_db, failed, action, cid)
            raise AdministrationError("Administrator username or password is incorrect.")
        identity = AdministratorIdentity(admin_id=admin.admin_id, username=admin.username)
        if admin.failed_attempts or admin.locked_until or record_login_success:
            with SessionLocal.begin() as audit_db:
                row = get_administrator(audit_db)
                if row is not None:
                    row.failed_attempts = 0
                    row.locked_until = None
                    if record_login_success:
                        row.last_login_at = _now().isoformat()
                        _audit(
                            audit_db, "ADMINISTRATOR_LOGIN", "administrator signed in",
                            row.username, administrator_id=row.admin_id,
                            result="SUCCESS", correlation_id=cid,
                        )
        return identity


def require_administrator_credentials(username: str, password: str, *, action: str) -> AdministratorIdentity:
    """Authenticate and return the identity used by finance/admin services."""
    return authenticate_administrator(username, password, action=action)


# --------------------------------------------------------------------------- Session management

def login(username: str, password: str) -> AdministratorSession:
    """Authenticate the administrator and start an in-memory desktop session."""
    global _active_session
    identity = authenticate_administrator(
        username, password, action="ADMINISTRATOR_LOGIN_FAILED", record_login_success=True
    )
    with SessionLocal() as db:
        admin = get_administrator(db)
        timeout = int(getattr(admin, "session_timeout_minutes", None) or DEFAULT_SESSION_TIMEOUT_MINUTES)
    now = _now()
    session = AdministratorSession(
        token=secrets.token_urlsafe(32),
        admin_id=identity.admin_id,
        username=identity.username,
        login_at=now,
        last_activity_at=now,
        timeout_minutes=max(1, min(timeout, 240)),
    )
    _active_session = session
    return session


def logout(*, reason: str = "user_logout") -> None:
    """Clear the active administrator session and write an audit log entry."""
    global _active_session
    prev = _active_session
    _active_session = None
    if prev is not None:
        with SessionLocal.begin() as db:
            _audit(
                db,
                "ADMINISTRATOR_LOGOUT",
                f"administrator signed out ({reason})",
                prev.username,
                administrator_id=prev.admin_id,
                reason=reason,
                result="SUCCESS",
            )


def lock_session(*, reason: str = "manual_lock") -> None:
    """Lock the current session (requires re-authentication to resume)."""
    logout(reason=reason)


def touch_session() -> None:
    """Refresh inactivity timestamp when the active session is still valid."""
    session = current_session()
    if session is not None:
        session.last_activity_at = _now()


def current_session() -> AdministratorSession | None:
    """Return the active session, auto-expiring it if idle past timeout."""
    global _active_session
    if _active_session is None:
        return None
    elapsed = (_now() - _active_session.last_activity_at).total_seconds()
    if elapsed >= _active_session.timeout_minutes * 60:
        expired = _active_session
        _active_session = None
        with SessionLocal.begin() as db:
            _audit(
                db,
                "SESSION_EXPIRED",
                f"session expired after {expired.timeout_minutes} minute(s) of inactivity",
                expired.username,
                administrator_id=expired.admin_id,
                reason="inactivity",
                result="DENIED",
            )
        return None
    return _active_session


def is_authenticated() -> bool:
    return current_session() is not None


def reset_session_state(*, enforcement: bool = False) -> None:
    """Clear session state in tests without emitting DB audit writes."""
    global _active_session, _session_enforcement
    _active_session = None
    _session_enforcement = bool(enforcement)


def require_authenticated_session(
    *,
    action: str,
    username: str | None = None,
    password: str | None = None,
) -> AdministratorIdentity:
    """Validate authorization strictly in the service layer.

    Uses explicit ``username``/``password`` when provided; otherwise requires
    an active, non-expired server-side ``AdministratorSession``. Never trusts
    an unverified ``admin_id`` supplied by a GUI widget.
    """
    if username is not None or password is not None:
        return authenticate_administrator(username or "", password or "", action=action)
    session = current_session()
    if session is None:
        with SessionLocal.begin() as db:
            _audit(
                db,
                action,
                "unauthorized call without active administrator session",
                "unauthenticated",
                result="DENIED",
            )
        raise AdministrationError("Administrator login is required to perform this action.")
    session.last_activity_at = _now()
    return AdministratorIdentity(admin_id=session.admin_id, username=session.username)


def verify_legacy_admin_call(admin_id: int, *, action: str) -> None:
    """When strict session enforcement is active, ensure ``admin_id`` matches the live session."""
    if not _session_enforcement:
        return
    session = current_session()
    if session is None or session.admin_id != admin_id:
        with SessionLocal.begin() as db:
            _audit(
                db,
                action,
                "caller-supplied admin_id rejected (no matching authenticated session)",
                "unauthenticated" if session is None else session.username,
                administrator_id=session.admin_id if session else None,
                result="DENIED",
            )
        raise AdministrationError("Administrator authentication is required for this protected operation.")


def get_security_settings() -> dict:
    """Return non-sensitive administrator and session policy settings."""
    session = current_session()
    with SessionLocal() as db:
        admin = get_administrator(db)
        if admin is None:
            return {
                "configured": False,
                "username": None,
                "is_active": False,
                "last_login_at": None,
                "password_changed_at": None,
                "failed_attempts": 0,
                "session_timeout_minutes": DEFAULT_SESSION_TIMEOUT_MINUTES,
                "session_active": False,
                "enforcement_enabled": _session_enforcement,
            }
        return {
            "configured": True,
            "username": admin.username,
            "is_active": bool(getattr(admin, "is_active", 1)),
            "last_login_at": getattr(admin, "last_login_at", None),
            "password_changed_at": admin.password_changed_at,
            "failed_attempts": int(admin.failed_attempts or 0),
            "session_timeout_minutes": int(
                getattr(admin, "session_timeout_minutes", None) or DEFAULT_SESSION_TIMEOUT_MINUTES
            ),
            "session_active": session is not None,
            "enforcement_enabled": _session_enforcement,
        }


def update_security_settings(
    *,
    session_timeout_minutes: int,
    username: str | None = None,
    password: str | None = None,
) -> dict:
    """Update administrator security settings (requires authenticated admin)."""
    identity = require_authenticated_session(
        action="UPDATE_SECURITY_SETTINGS_DENIED", username=username, password=password
    )
    timeout = int(session_timeout_minutes)
    if not (1 <= timeout <= 240):
        raise AdministrationError("Session timeout must be between 1 and 240 minutes.")
    with SessionLocal.begin() as db:
        admin = get_administrator(db)
        if admin is None:
            raise AdministrationError("No administrator account is configured.")
        old_timeout = int(getattr(admin, "session_timeout_minutes", None) or DEFAULT_SESSION_TIMEOUT_MINUTES)
        admin.session_timeout_minutes = timeout
        _audit(
            db,
            "UPDATE_SECURITY_SETTINGS",
            f"session_timeout_minutes: {old_timeout} -> {timeout}",
            identity.username,
            administrator_id=identity.admin_id,
            result="SUCCESS",
        )
    if _active_session is not None:
        _active_session.timeout_minutes = timeout
    return get_security_settings()
