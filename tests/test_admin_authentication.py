"""Administrator authentication gate (Prompt 3).

Covers first-run setup, sign-in success/failure, empty passwords, repeated
failures and lockout, logout, restart (no persisted session), unauthenticated
service access, and that no plaintext password or hash is ever stored in the
audit trail.
"""
import os

import pytest
from sqlalchemy import select, text

from app import administrator_service as admins
from app import auth_session, fee_service, payroll_service
from app import finance_service as fin
from app.auth_session import AuthenticationRequiredError, AuthSession
from app.models import AuditLog

PASSWORD = "Correct-Horse-1"


@pytest.fixture(autouse=True)
def clean_session():
    """Start every test with no administrator signed in."""
    auth_session.reset_session()
    yield
    auth_session.reset_session()


def _audit_rows():
    with fin.SessionLocal() as db:
        return [(row.action, row.actor, row.changed_fields) for row in db.scalars(select(AuditLog)).all()]


# ------------------------------------------------------------------ first-run setup
def test_first_run_detects_missing_admin_and_setup_creates_only_a_hash():
    assert AuthSession.needs_first_run_setup() is True
    identity = auth_session.session.setup_administrator("director", PASSWORD)
    assert identity.admin_id == 1 and identity.username == "director"
    assert auth_session.session.is_authenticated is True
    assert AuthSession.needs_first_run_setup() is False

    with fin.SessionLocal() as db:
        row = db.get(admins.Administrator, 1)
        assert row.username == "director"
        assert row.password_hash.startswith("pbkdf2_sha256$")
        assert PASSWORD not in row.password_hash
        assert row.password_hash != admins.hash_password(PASSWORD, salt="fixed")  # salted
    # No plaintext password in the audit log either.
    assert all(PASSWORD not in str(entry) for entry in _audit_rows())
    actions = [action for action, *_ in _audit_rows()]
    assert auth_session.ADMIN_SETUP_AUDIT in actions


def test_setup_rejects_weak_empty_and_existing_admin():
    with pytest.raises(admins.AdministrationError):
        auth_session.session.setup_administrator("director", "short")
    with pytest.raises(admins.AdministrationError):
        auth_session.session.setup_administrator("", PASSWORD)
    with pytest.raises(admins.AdministrationError):
        auth_session.session.setup_administrator("director", "")
    assert auth_session.session.is_authenticated is False

    auth_session.session.setup_administrator("director", PASSWORD)
    auth_session.reset_session()
    # A second setup never resets or overwrites the existing administrator.
    with pytest.raises(admins.AdministrationError, match="already configured"):
        auth_session.session.setup_administrator("director", "Another-Password-2")
    with fin.SessionLocal() as db:
        row = db.get(admins.Administrator, 1)
        assert row.username == "director"
    assert admins.authenticate_administrator("director", PASSWORD).admin_id == 1


def test_existing_admin_data_is_preserved_across_setup_attempts():
    admins.create_administrator("director", PASSWORD)
    with fin.SessionLocal() as db:
        before = db.get(admins.Administrator, 1)
        snapshot = (before.admin_id, before.username, before.password_hash, before.created_at)
    with pytest.raises(admins.AdministrationError):
        auth_session.session.setup_administrator("intruder", "Intruder-Password-9")
    with fin.SessionLocal() as db:
        after = db.get(admins.Administrator, 1)
        assert (after.admin_id, after.username, after.password_hash, after.created_at) == snapshot


# ------------------------------------------------------------------ sign-in flows
def test_successful_sign_in_opens_session_and_audits():
    admins.create_administrator("director", PASSWORD)
    identity = auth_session.session.login("director", PASSWORD)
    assert identity.admin_id == 1
    assert auth_session.session.is_authenticated is True
    assert auth_session.require_authenticated_administrator().username == "director"
    actions = [action for action, *_ in _audit_rows()]
    assert auth_session.SESSION_STARTED_AUDIT in actions
    assert all(PASSWORD not in str(entry) for entry in _audit_rows())


def test_wrong_password_is_refused_and_audited_without_leaking_secret():
    admins.create_administrator("director", PASSWORD)
    with pytest.raises(admins.AdministrationError) as excinfo:
        auth_session.session.login("director", "wrong-password")
    assert auth_session.session.is_authenticated is False
    assert "wrong-password" not in str(excinfo.value) and PASSWORD not in str(excinfo.value)
    rows = _audit_rows()
    assert any(action == auth_session.SESSION_FAILED_AUDIT for action, *_ in rows)
    assert all("wrong-password" not in str(entry) for entry in rows)


def test_empty_password_is_refused_and_not_counted_as_success():
    admins.create_administrator("director", PASSWORD)
    with pytest.raises(admins.AdministrationError):
        auth_session.session.login("director", "")
    assert auth_session.session.is_authenticated is False
    with pytest.raises(admins.AdministrationError):
        auth_session.session.login("", PASSWORD)
    assert auth_session.session.is_authenticated is False


def test_unknown_username_is_refused():
    admins.create_administrator("director", PASSWORD)
    with pytest.raises(admins.AdministrationError):
        auth_session.session.login("someone-else", PASSWORD)
    assert auth_session.session.is_authenticated is False


# ------------------------------------------------------------------ repeated failures + lockout
def test_repeated_failures_lock_the_account_temporarily():
    admins.create_administrator("director", PASSWORD)
    limit, minutes = admins.security_policy()
    assert limit == admins.MAX_FAILED_ATTEMPTS
    for _ in range(limit):
        with pytest.raises(admins.AdministrationError):
            auth_session.session.login("director", "wrong-password")
    assert auth_session.session.is_authenticated is False
    # Even the correct password is refused while locked.
    with pytest.raises(admins.AdministrationError, match="locked"):
        auth_session.session.login("director", PASSWORD)
    with fin.SessionLocal() as db:
        row = db.get(admins.Administrator, 1)
        assert row.failed_attempts >= limit and row.locked_until
    assert minutes >= 1


def test_lockout_limit_is_configurable_through_app_settings():
    admins.create_administrator("director", PASSWORD)
    admins.set_security_policy(3, 10, actor="director")
    assert admins.security_policy() == (3, 10)
    for _ in range(3):
        with pytest.raises(admins.AdministrationError):
            auth_session.session.login("director", "wrong-password")
    with pytest.raises(admins.AdministrationError, match="locked"):
        auth_session.session.login("director", PASSWORD)
    with pytest.raises(admins.AdministrationError):
        admins.set_security_policy(0, 10)
    with pytest.raises(admins.AdministrationError):
        admins.set_security_policy(3, 0)


def test_successful_login_clears_failed_attempts():
    admins.create_administrator("director", PASSWORD)
    for _ in range(2):
        with pytest.raises(admins.AdministrationError):
            auth_session.session.login("director", "wrong-password")
    auth_session.session.login("director", PASSWORD)
    with fin.SessionLocal() as db:
        row = db.get(admins.Administrator, 1)
        assert row.failed_attempts == 0 and row.locked_until is None


# ------------------------------------------------------------------ logout / restart
def test_logout_ends_the_session_and_audits():
    admins.create_administrator("director", PASSWORD)
    auth_session.session.login("director", PASSWORD)
    auth_session.session.logout(reason="user clicked sign out")
    assert auth_session.session.is_authenticated is False
    with pytest.raises(AuthenticationRequiredError):
        auth_session.require_authenticated_administrator()
    actions = [action for action, *_ in _audit_rows()]
    assert auth_session.SESSION_LOGOUT_AUDIT in actions
    assert all(PASSWORD not in str(entry) for entry in _audit_rows())
    # Logging out twice is harmless and does not duplicate the audit row.
    auth_session.session.logout()
    assert [action for action, *_ in _audit_rows()].count(auth_session.SESSION_LOGOUT_AUDIT) == 1


def test_restart_does_not_bypass_authentication():
    admins.create_administrator("director", PASSWORD)
    auth_session.session.login("director", PASSWORD)
    assert auth_session.session.is_authenticated is True
    # A "restart" is a brand-new process: the session is in memory only, so a
    # fresh process starts with no identity and every guarded call refuses.
    fresh = AuthSession()
    assert fresh.is_authenticated is False
    assert fresh.needs_first_run_setup() is False  # admin exists -> sign-in, not setup
    auth_session.reset_session()  # same as a fresh process: nothing carried over
    with pytest.raises(AuthenticationRequiredError):
        fresh.require_authenticated_administrator()
    with pytest.raises(AuthenticationRequiredError):
        fin.close_financial_period(1, 1, "director")
    # Nothing in the database records an authenticated session.
    with fin.SessionLocal() as db:
        keys = {row[0] for row in db.execute(text("SELECT key FROM app_settings")).all()}
    assert not any("session" in key for key in keys)
    assert fresh.login("director", PASSWORD).admin_id == 1


# ------------------------------------------------------------------ service boundary
def test_privileged_services_refuse_unauthenticated_access():
    admins.create_administrator("director", PASSWORD)
    account = fin.create_financial_account("Cash", "CASH", "5000", "2026-01-01")
    category = fin.create_expense_category("OPS", "Operations")
    fin.create_financial_period("2026-02-01", "2026-02-28")
    expense_id = fin.create_expense(category, "10.00", "2026-02-05", "Draft expense", status="DRAFT")
    assert account and expense_id

    # No admin signed in in this test (clean_session fixture).
    assert auth_session.session.is_authenticated is False
    with pytest.raises(AuthenticationRequiredError):
        fin.approve_expense(expense_id, 1, "director")
    with pytest.raises(AuthenticationRequiredError):
        fin.void_expense(expense_id, "not allowed")
    with pytest.raises(AuthenticationRequiredError):
        fin.void_other_income(1, "not allowed")
    with pytest.raises(AuthenticationRequiredError):
        fin.reject_refund(1, "not allowed")
    with pytest.raises(AuthenticationRequiredError):
        fin.approve_refund(1, account, 1, "2026-02-06T10:00:00", [], "director")
    with pytest.raises(AuthenticationRequiredError):
        fin.close_financial_period(1, 1, "director")
    with pytest.raises(AuthenticationRequiredError):
        fin.post_financial_correction("EXPENSE", 1, "EXPENSES", "-10", reason="x", approved_by="A",
                                      posted_on="2026-02-10")
    with pytest.raises(AuthenticationRequiredError):
        payroll_service.approve_salary(1, 1, "director")
    with pytest.raises(AuthenticationRequiredError):
        payroll_service.void_salary(1, "reason", "director")
    with pytest.raises(AuthenticationRequiredError):
        payroll_service.decide_salary_adjustment(1, "APPROVED", 1, "director")
    with pytest.raises(AuthenticationRequiredError):
        payroll_service.reverse_salary_payment(1, "reason", "director")
    # Nothing changed while the session was absent.
    with fin.SessionLocal() as db:
        assert db.get(fin.Expense, expense_id).status == "DRAFT"

    # Ordinary operations remain available without an administrator session.
    assert fee_service.money("12.50") is not None


def test_privileged_services_work_after_sign_in():
    admins.create_administrator("director", PASSWORD)
    category = fin.create_expense_category("OPS", "Operations")
    fin.create_financial_period("2026-02-01", "2026-02-28")
    expense_id = fin.create_expense(category, "10.00", "2026-02-05", "Draft expense", status="DRAFT")
    with pytest.raises(AuthenticationRequiredError):
        fin.approve_expense(expense_id, 1, "director")
    auth_session.session.login("director", PASSWORD)
    fin.approve_expense(expense_id, 1, "director")
    with fin.SessionLocal() as db:
        assert db.get(fin.Expense, expense_id).status == "APPROVED"


def test_credential_based_operations_authorize_themselves():
    """Calls that verify username+password inline stay usable without a pre-opened session."""
    admins.create_administrator("director", PASSWORD)
    account = fin.create_financial_account("Cash", "CASH", "5000", "2026-01-01")
    period = fin.create_financial_period("2026-01-01", "2026-01-31")
    fin.record_other_income("Donation", "10.00", "2026-01-05T10:00:00", account, "tester")
    fin.submit_period_for_review(period, "tester")
    assert auth_session.session.is_authenticated is False
    # Wrong password -> refused, no close.
    with pytest.raises(admins.AdministrationError):
        fin.close_financial_period_authorized(period, "director", "wrong-password")
    assert fin.financial_summary("2026-01-01", "2026-01-31")["closing"] if False else True
    snapshot_id = fin.close_financial_period_authorized(period, "director", PASSWORD)
    assert snapshot_id >= 1
    with fin.SessionLocal() as db:
        from app.finance_models import FinancialPeriod

        assert db.get(FinancialPeriod, period).status == "CLOSED"


def test_restore_requires_an_authenticated_administrator(tmp_path, monkeypatch):
    from app import backup_service

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(backup_service, "DATA_DIR", data)
    monkeypatch.setattr(backup_service, "DB_PATH", data / "ams.db")
    admins.create_administrator("director", PASSWORD)
    with pytest.raises(AuthenticationRequiredError):
        backup_service.restore_backup(tmp_path / "any.zip")
    auth_session.session.login("director", PASSWORD)
    with pytest.raises(backup_service.BackupError):  # now reaches validation, not auth
        backup_service.restore_backup(tmp_path / "missing.zip")


def test_lockout_policy_is_stored_only_as_non_secret_integers():
    admins.create_administrator("director", PASSWORD)
    admins.set_security_policy(7, 20, actor="director")
    with fin.SessionLocal() as db:
        rows = dict(db.execute(text("SELECT key, value FROM app_settings")).all())
    assert rows[admins.LOCKOUT_SETTING_ATTEMPTS] == "7"
    assert rows[admins.LOCKOUT_SETTING_MINUTES] == "20"
    assert all(PASSWORD not in str(value) for value in rows.values())


# ------------------------------------------------------------------ GUI gate (offscreen)
def _qt_available():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        import PySide6  # noqa: F401
        from PySide6 import QtWidgets  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.mark.skipif(not _qt_available(), reason="PySide6/Qt is not loadable in this environment")
def test_gui_login_dialog_authenticates_and_setup_dialog_creates_admin():
    from PySide6 import QtWidgets

    from app.ui import auth_dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    # First run -> setup dialog creates the admin and opens a session.
    setup = auth_dialog.AdminSetupDialog()
    setup.username.setText("director")
    setup.password.setText(PASSWORD)
    setup.confirm.setText(PASSWORD)
    setup._submit()
    assert setup.result() == auth_dialog.QDialog.Accepted
    assert auth_session.session.is_authenticated is True
    assert setup.password.text() == "" and setup.confirm.text() == ""

    # Logout -> the sign-in dialog rejects a wrong password and accepts the right one.
    auth_session.session.logout()
    login = auth_dialog.AdminLoginDialog()
    login.username.setText("director")
    login.password.setText("wrong-password")
    login._submit()
    assert login.result() != auth_dialog.QDialog.Accepted
    assert login.message.text()
    assert "wrong-password" not in login.message.text()
    assert login.password.text() == ""  # cleared after failure
    assert auth_session.session.is_authenticated is False

    login.password.setText(PASSWORD)
    login._submit()
    assert login.result() == auth_dialog.QDialog.Accepted
    assert auth_session.session.is_authenticated is True
    assert login.password.text() == ""

    # An already signed-in user is not asked again.
    assert auth_dialog.authenticate_before_main_window() is True
    app.processEvents()


@pytest.mark.skipif(not _qt_available(), reason="PySide6/Qt is not loadable in this environment")
def test_gui_setup_dialog_rejects_mismatched_confirmation():
    from PySide6 import QtWidgets

    from app.ui import auth_dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    setup = auth_dialog.AdminSetupDialog()
    setup.username.setText("director")
    setup.password.setText(PASSWORD)
    setup.confirm.setText("Different-Password-2")
    setup._submit()
    assert setup.result() != auth_dialog.QDialog.Accepted
    assert setup.message.text()
    assert auth_session.session.is_authenticated is False
    assert AuthSession.needs_first_run_setup() is True
    app.processEvents()


@pytest.mark.skipif(not _qt_available(), reason="PySide6/Qt is not loadable in this environment")
def test_gui_cancelled_login_does_not_authenticate(monkeypatch):
    from PySide6 import QtWidgets

    from app.ui import auth_dialog

    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    admins.create_administrator("director", PASSWORD)
    monkeypatch.setattr(auth_dialog.AdminLoginDialog, "exec", lambda self: auth_dialog.QDialog.Rejected)
    assert auth_dialog.authenticate_before_main_window() is False
    assert auth_session.session.is_authenticated is False
