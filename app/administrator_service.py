# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Single-administrator credentials used to authorize monthly closes and reopens.

The desktop application has exactly one administrator row (`admin_id = 1`).
Passwords are stored only as salted PBKDF2-HMAC-SHA256 hashes; plaintext
passwords are never written to the database or the audit log. This module is
deliberately small and standard-library only so it works on Python 3.10.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.academic_models import Administrator
from app.database import SessionLocal
from app.models import AuditLog

PBKDF2_ITERATIONS = 200_000
PASSWORD_MIN_LENGTH = 8
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


class AdministrationError(ValueError):
    """Raised when administrator credentials or authorization are invalid."""


@dataclass(frozen=True)
class AdministratorIdentity:
    admin_id: int
    username: str


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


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


def _audit(db, action: str, detail: str, actor: str | None) -> None:
    db.add(AuditLog(
        student_id=None, action=action, changed_fields=detail,
        action_date=_now().isoformat(), actor=actor,
    ))


def get_administrator(db=None) -> Administrator | None:
    """Return the single administrator row, if one has been configured."""
    if db is not None:
        return db.scalar(select(Administrator).where(Administrator.admin_id == 1))
    with SessionLocal() as local:
        return local.scalar(select(Administrator).where(Administrator.admin_id == 1))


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
            admin_id=1, username=username, password_hash=password_hash,
            created_at=now, password_changed_at=now, failed_attempts=0,
        )
        db.add(row)
        db.flush()
        _audit(db, "CREATE_ADMINISTRATOR", f"username={username}", actor or username)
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


def _record_failed_attempt(db, admin: Administrator, failed_action: str) -> None:
    admin.failed_attempts = (admin.failed_attempts or 0) + 1
    if admin.failed_attempts >= MAX_FAILED_ATTEMPTS:
        admin.locked_until = (_now() + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
    _audit(db, failed_action, f"failed attempts={admin.failed_attempts}", admin.username)


def change_administrator_password(current_password: str, new_password: str, *, username: str | None = None,
                                  actor: str | None = None) -> None:
    """Change the administrator password after verifying the current password."""
    if not isinstance(new_password, str) or len(new_password) < PASSWORD_MIN_LENGTH:
        raise AdministrationError(f"New administrator password must be at least {PASSWORD_MIN_LENGTH} characters.")
    with SessionLocal.begin() as db:
        admin = get_administrator(db)
        if admin is None:
            raise AdministrationError("No administrator account is configured.")
        if username is not None and admin.username != username.strip():
            db.add(AuditLog(student_id=None, action="CHANGE_ADMINISTRATOR_PASSWORD_FAILED",
                            changed_fields="unknown administrator username attempted",
                            action_date=_now().isoformat(), actor=username))
            raise AdministrationError("Administrator username or password is incorrect.")
        if _is_locked(admin):
            db.add(AuditLog(student_id=None, action="CHANGE_ADMINISTRATOR_PASSWORD_FAILED",
                            changed_fields="locked administrator account attempted",
                            action_date=_now().isoformat(), actor=admin.username))
            raise AdministrationError("Administrator account is temporarily locked after failed sign-in attempts.")
        if not verify_password(current_password, admin.password_hash):
            # Preserve only the failed-attempt counter and audit trail.
            admin.password_hash = admin.password_hash
            with SessionLocal.begin() as audit_db:
                failed = get_administrator(audit_db)
                if failed is not None:
                    _record_failed_attempt(audit_db, failed, "CHANGE_ADMINISTRATOR_PASSWORD_FAILED")
            raise AdministrationError("Current administrator password is incorrect.")
        admin.password_hash = hash_password(new_password)
        admin.password_changed_at = _now().isoformat()
        admin.failed_attempts = 0
        admin.locked_until = None
        _audit(db, "CHANGE_ADMINISTRATOR_PASSWORD", "password hash updated", actor or admin.username)


def authenticate_administrator(username: str, password: str, *, action: str = "ADMINISTRATOR_AUTH_FAILED") -> AdministratorIdentity:
    """Verify administrator credentials and return a detached identity.

    Failed attempts are counted and audited in a separate committed transaction
    so a rejected protected action cannot erase its audit trail.
    """
    username = (username or "").strip()
    with SessionLocal() as db:
        admin = get_administrator(db)
        if admin is None:
            raise AdministrationError("No administrator account is configured.")
        if admin.username != username:
            with SessionLocal.begin() as audit_db:
                _audit(audit_db, action, "unknown administrator username attempted", username or "unknown")
            raise AdministrationError("Administrator username or password is incorrect.")
        if _is_locked(admin):
            with SessionLocal.begin() as audit_db:
                _audit(audit_db, action, "locked administrator account attempted", username)
            raise AdministrationError("Administrator account is temporarily locked after failed sign-in attempts.")
        if not verify_password(password, admin.password_hash):
            with SessionLocal.begin() as audit_db:
                failed = get_administrator(audit_db)
                if failed is not None:
                    _record_failed_attempt(audit_db, failed, action)
            raise AdministrationError("Administrator username or password is incorrect.")
        identity = AdministratorIdentity(admin_id=admin.admin_id, username=admin.username)
        if admin.failed_attempts or admin.locked_until:
            with SessionLocal.begin() as audit_db:
                failed = get_administrator(audit_db)
                if failed is not None:
                    failed.failed_attempts = 0
                    failed.locked_until = None
        return identity


def require_administrator_credentials(username: str, password: str, *, action: str) -> AdministratorIdentity:
    """Authenticate and return the identity used by finance services."""
    return authenticate_administrator(username, password, action=action)
