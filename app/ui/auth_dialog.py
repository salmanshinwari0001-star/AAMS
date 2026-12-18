"""Administrator sign-in and first-run setup dialogs.

The main window is only reachable after one of these dialogs succeeds. No
password is ever stored in the dialog beyond the moment of submission, and
error messages never echo the password or a password hash.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from app import auth_session, i18n
from app.administrator_service import PASSWORD_MIN_LENGTH, AdministrationError


class _CredentialDialog(QDialog):
    """Shared form: username + password (+ confirmation for first-run setup)."""

    def __init__(self, parent=None, *, setup: bool):
        super().__init__(parent)
        self.setup = setup
        self._identity = None
        self.setWindowTitle(i18n.t("Administrator setup") if setup else i18n.t("Administrator sign in"))
        self.setMinimumWidth(420)
        root = QVBoxLayout(self)
        self.intro = QLabel(
            i18n.t("Create the single administrator account for this installation.")
            if setup else i18n.t("Sign in as administrator to open Adeeb Management System.")
        )
        self.intro.setWordWrap(True)
        root.addWidget(self.intro)

        form = QFormLayout()
        self.username = QLineEdit()
        self.username.setMaxLength(80)
        form.addRow(i18n.t("Administrator username"), self.username)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setMaxLength(256)
        hint = i18n.t("Password (minimum {count} characters)").format(count=PASSWORD_MIN_LENGTH) if setup \
            else i18n.t("Administrator password")
        form.addRow(hint, self.password)
        root.addLayout(form)

        if setup:
            form2 = QFormLayout()
            self.confirm = QLineEdit()
            self.confirm.setEchoMode(QLineEdit.Password)
            self.confirm.setMaxLength(256)
            form2.addRow(i18n.t("Confirm administrator password"), self.confirm)
            root.addLayout(form2)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setStyleSheet("color: #b3261e;")
        root.addWidget(self.message)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    def _fail(self, text: str) -> None:
        self.message.setText(text)
        self.password.clear()
        if self.setup:
            self.confirm.clear()
        self.password.setFocus()

    def _submit(self) -> None:
        username = self.username.text().strip()
        password = self.password.text()
        if not username:
            self._fail(i18n.t("Administrator username is required."))
            return
        if not password:
            self._fail(i18n.t("Administrator password is required."))
            return
        if self.setup and password != self.confirm.text():
            self._fail(i18n.t("Passwords do not match."))
            return
        try:
            if self.setup:
                self._identity = auth_session.session.setup_administrator(username, password)
            else:
                self._identity = auth_session.session.login(username, password)
        except AdministrationError as exc:
            self._fail(str(exc))
            return
        self.password.clear()
        if self.setup:
            self.confirm.clear()
        self.accept()

    @property
    def identity(self):
        return self._identity


class AdminSetupDialog(_CredentialDialog):
    """First-run setup: create the single administrator account."""

    def __init__(self, parent=None):
        super().__init__(parent, setup=True)


class AdminLoginDialog(_CredentialDialog):
    """Sign-in dialog shown before the main window opens."""

    def __init__(self, parent=None):
        super().__init__(parent, setup=False)


def authenticate_before_main_window(parent=None) -> bool:
    """Run the setup/sign-in flow; return True only when a session is authenticated.

    - No administrator configured yet -> first-run setup dialog.
    - Administrator configured -> sign-in dialog.
    - Cancelled / closed / failed -> returns False and the main window must not open.
    """
    if auth_session.session.is_authenticated:
        return True
    if auth_session.session.needs_first_run_setup():
        dialog = AdminSetupDialog(parent)
    else:
        dialog = AdminLoginDialog(parent)
    accepted = dialog.exec() == QDialog.Accepted
    return accepted and auth_session.session.is_authenticated
