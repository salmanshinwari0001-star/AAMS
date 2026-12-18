"""Process-wide administrator authentication gate for the desktop app.

The application window (``MainWindow``) and every service call that requires an
administrator are only reachable after a successful sign-in. The session lives
in memory only: restarting the process always requires signing in again, and a
service call made without an authenticated session is refused.

No password or password hash is ever kept in the session; only the detached
identity returned by ``administrator_service.authenticate_administrator`` is
kept, and no credential material is logged.
"""
from __future__ import annotations

from app.administrator_service import (
    AdministrationError,
    AdministratorIdentity,
    authenticate_administrator,
    create_administrator,
    get_administrator,
)

SESSION_STARTED_AUDIT = "ADMIN_LOGIN"
SESSION_FAILED_AUDIT = "ADMIN_LOGIN_FAILED"
SESSION_LOGOUT_AUDIT = "ADMIN_LOGOUT"
ADMIN_SETUP_AUDIT = "ADMIN_FIRST_RUN_SETUP"


class AuthenticationRequiredError(AdministrationError):
    """Raised when an operation needs an active administrator session."""


class AuthSession:
    """The single in-memory administrator session for this process."""

    def __init__(self) -> None:
        self._identity: AdministratorIdentity | None = None

    # ------------------------------------------------------------ state
    @property
    def identity(self) -> AdministratorIdentity | None:
        return self._identity

    @property
    def is_authenticated(self) -> bool:
        return self._identity is not None

    @property
    def username(self) -> str | None:
        return self._identity.username if self._identity else None

    @property
    def admin_id(self) -> int | None:
        return self._identity.admin_id if self._identity else None

    def clear(self) -> None:
        self._identity = None

    def require_authenticated_administrator(self) -> AdministratorIdentity:
        if self._identity is None:
            raise AuthenticationRequiredError(
                "Administrator sign-in is required before this operation can run."
            )
        return self._identity

    # ------------------------------------------------------------ flows
    @staticmethod
    def administrator_exists() -> bool:
        """True when the single administrator account has been configured."""
        return get_administrator() is not None

    @staticmethod
    def needs_first_run_setup() -> bool:
        """True when no administrator exists yet (first start on a new database)."""
        return not AuthSession.administrator_exists()

    def setup_administrator(self, username: str, password: str) -> AdministratorIdentity:
        """First-run setup: create the single admin account, then sign in.

        Refuses to overwrite or reset an account that already exists.
        """
        username = (username or "").strip()
        if not username:
            raise AdministrationError("Administrator username is required.")
        if AuthSession.administrator_exists():
            raise AdministrationError(
                "An administrator account is already configured; sign in instead."
            )
        if not isinstance(password, str) or not password:
            raise AdministrationError("Administrator password is required.")
        admin_id = create_administrator(username, password, actor=username)
        identity = AdministratorIdentity(admin_id=admin_id, username=username)
        self._identity = identity
        self._audit(ADMIN_SETUP_AUDIT, f"username={username}", actor=username)
        return identity

    def login(self, username: str, password: str, *, action: str = SESSION_FAILED_AUDIT) -> AdministratorIdentity:
        """Verify credentials and open a session. Errors never include the password."""
        try:
            identity = authenticate_administrator(username, password, action=action)
        except AdministrationError:
            # The failed attempt is already audited by authenticate_administrator.
            self._identity = None
            raise
        self._identity = identity
        self._audit(SESSION_STARTED_AUDIT, f"username={identity.username}", actor=identity.username)
        return identity

    def logout(self, *, reason: str = "") -> None:
        """Close the session and record the logout in the audit log."""
        if self._identity is None:
            return
        username = self._identity.username
        self._identity = None
        self._audit(SESSION_LOGOUT_AUDIT, reason or "session ended", actor=username)

    # ------------------------------------------------------------ audit
    @staticmethod
    def _audit(action: str, detail: str, *, actor: str | None) -> None:
        from sqlalchemy.exc import SQLAlchemyError

        from app import database
        from app.administrator_service import _audit as write_audit

        try:
            with database.SessionLocal.begin() as db:
                write_audit(db, action, detail, actor)
        except (SQLAlchemyError, OSError):
            # A failed audit write must never leak credentials or crash sign-in.
            pass


# The single session used by the desktop application and by service guards.
session = AuthSession()


def require_authenticated_administrator() -> AdministratorIdentity:
    """Service-boundary guard: raise unless an administrator is signed in."""
    return session.require_authenticated_administrator()


def current_session() -> AuthSession:
    return session


def reset_session() -> None:
    """Test/helper hook: forget the current in-memory session without auditing."""
    session.clear()
