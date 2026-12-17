"""Native PySide6 security, authentication, backup/restore and audit log windows."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import ClassVar

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from sqlalchemy.exc import SQLAlchemyError

from app import administrator_service as admins
from app import audit_service as audit
from app import backup_service as backups
from app import i18n
from app.database import DATA_DIR


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class LoginDialog(QDialog):
    """Startup Administrator sign-in (or first-time setup when no admin exists)."""

    def __init__(self, parent=None, *, setup_mode: bool | None = None):
        super().__init__(parent)
        self._setup_mode = (not admins.has_administrator()) if setup_mode is None else bool(setup_mode)
        self.session: admins.AdministratorSession | None = None
        self.setMinimumWidth(420)
        self.setModal(True)

        form = QFormLayout(self)
        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        form.addRow(self.info_label)

        self.username_edit = QLineEdit()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setEchoMode(QLineEdit.Password)

        self.username_label = QLabel()
        self.password_label = QLabel()
        self.confirm_label = QLabel()
        form.addRow(self.username_label, self.username_edit)
        form.addRow(self.password_label, self.password_edit)
        if self._setup_mode:
            form.addRow(self.confirm_label, self.confirm_edit)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        form.addRow(self.status_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.retranslate()

    def retranslate(self) -> None:
        if self._setup_mode:
            self.setWindowTitle(i18n.t("Create administrator account"))
            self.info_label.setText(
                i18n.t("First-time setup: create the single local administrator account (minimum 8 characters).")
            )
            self.buttons.button(QDialogButtonBox.Ok).setText(i18n.t("Create account"))
        else:
            self.setWindowTitle(i18n.t("Administrator sign in"))
            self.info_label.setText(i18n.t("Sign in with the local administrator account to access AAMS."))
            self.buttons.button(QDialogButtonBox.Ok).setText(i18n.t("Sign in"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
        self.username_label.setText(i18n.t("Username"))
        self.password_label.setText(i18n.t("Password"))
        self.confirm_label.setText(i18n.t("Confirm password"))

    def _submit(self) -> None:
        username = self.username_edit.text().strip()
        password = self.password_edit.text()
        try:
            if self._setup_mode:
                if password != self.confirm_edit.text():
                    raise admins.AdministrationError(i18n.t("Passwords do not match."))
                admins.create_administrator(username, password, actor=username)
            self.session = admins.login(username, password)
            self.password_edit.clear()
            self.confirm_edit.clear()
            self.accept()
        except (admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            self.password_edit.clear()
            self.status_label.setText(str(exc))


class PasswordChangeDialog(QDialog):
    """Change the single Administrator password securely."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.current_edit = QLineEdit()
        self.current_edit.setEchoMode(QLineEdit.Password)
        self.new_edit = QLineEdit()
        self.new_edit.setEchoMode(QLineEdit.Password)
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setEchoMode(QLineEdit.Password)

        self.current_label = QLabel()
        self.new_label = QLabel()
        self.confirm_label = QLabel()
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)

        form.addRow(self.current_label, self.current_edit)
        form.addRow(self.new_label, self.new_edit)
        form.addRow(self.confirm_label, self.confirm_edit)
        form.addRow(self.status_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Change password"))
        self.current_label.setText(i18n.t("Current password"))
        self.new_label.setText(i18n.t("New password"))
        self.confirm_label.setText(i18n.t("Confirm password"))
        self.buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))

    def _submit(self) -> None:
        current = self.current_edit.text()
        new_pw = self.new_edit.text()
        if new_pw != self.confirm_edit.text():
            self.status_label.setText(i18n.t("Passwords do not match."))
            return
        try:
            session = admins.current_session()
            admins.change_administrator_password(
                current, new_pw,
                username=session.username if session else None,
                actor=session.username if session else None,
            )
            self.current_edit.clear()
            self.new_edit.clear()
            self.confirm_edit.clear()
            QMessageBox.information(self, i18n.t("Change password"), i18n.t("Administrator password updated."))
            self.accept()
        except (admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            self.current_edit.clear()
            self.status_label.setText(str(exc))


class RestoreConfirmationDialog(QDialog):
    """Shows archive inspection preview, typed phrase confirmation and admin credentials."""

    CONFIRM_PHRASE = "RESTORE"

    def __init__(self, inspection: dict, parent=None):
        super().__init__(parent)
        self._info = inspection
        self.setMinimumWidth(500)
        form = QFormLayout(self)

        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        form.addRow(self.warning_label)

        details = (
            f"{i18n.t('Path')}: {inspection.get('archive_path', '')}\n"
            f"{i18n.t('Schema version')}: v{inspection.get('schema_version', '?')}\n"
            f"{i18n.t('App version')}: {inspection.get('app_version') or 'legacy'}\n"
            f"{i18n.t('File count')}: {inspection.get('file_count', 0)}\n"
            f"{i18n.t('Manifest verified')}: {i18n.t('Yes') if inspection.get('manifest_present') else i18n.t('No')}"
        )
        self.details_label = QLabel(details)
        self.details_label.setWordWrap(True)
        form.addRow(self.details_label)

        self.phrase_label = QLabel()
        self.phrase_edit = QLineEdit()
        self.username_label = QLabel()
        self.username_edit = QLineEdit()
        session = admins.current_session()
        if session is not None:
            self.username_edit.setText(session.username)
        self.password_label = QLabel()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)

        form.addRow(self.phrase_label, self.phrase_edit)
        form.addRow(self.username_label, self.username_edit)
        form.addRow(self.password_label, self.password_edit)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._check_accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Confirm restore"))
        self.warning_label.setText(
            i18n.t("This replaces the local database, photos, teacher documents and audio files with rollback protection.")
        )
        self.phrase_label.setText(i18n.t("Type '{phrase}' to confirm").format(phrase=self.CONFIRM_PHRASE))
        self.username_label.setText(i18n.t("Username"))
        self.password_label.setText(i18n.t("Password"))
        self.buttons.button(QDialogButtonBox.Ok).setText(i18n.t("Restore backup"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))

    def _check_accept(self) -> None:
        if self.phrase_edit.text().strip() != self.CONFIRM_PHRASE:
            QMessageBox.warning(
                self, i18n.t("Confirm restore"),
                i18n.t("Type '{phrase}' to confirm").format(phrase=self.CONFIRM_PHRASE),
            )
            return
        if not self.username_edit.text().strip() or not self.password_edit.text():
            QMessageBox.warning(self, i18n.t("Confirm restore"), i18n.t("Administrator credentials are required."))
            return
        self.accept()

    def credentials(self) -> tuple[str, str]:
        return self.username_edit.text().strip(), self.password_edit.text()


class BackupManagerWindow(QDialog):
    """Backup creation, inspection, staged restore and backup history viewer."""

    HEADERS: ClassVar[list[str]] = [
        "Time", "Action", "Status", "Schema version", "File count", "Size", "Path",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(980, 560)
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.create_btn = QPushButton()
        self.create_btn.clicked.connect(self.create_backup_dialog)
        self.inspect_btn = QPushButton()
        self.inspect_btn.clicked.connect(self.inspect_backup_dialog)
        self.restore_btn = QPushButton()
        self.restore_btn.clicked.connect(self.restore_backup_dialog)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        for btn in (self.create_btn, self.inspect_btn, self.restore_btn, self.refresh_btn):
            bar.addWidget(btn)
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = _table(self.HEADERS)
        root.addWidget(self.table, 1)
        self.note_label = QLabel()
        self.note_label.setWordWrap(True)
        root.addWidget(self.note_label)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Backup manager"))
        self.create_btn.setText(i18n.t("Create backup"))
        self.inspect_btn.setText(i18n.t("Verify backup"))
        self.restore_btn.setText(i18n.t("Restore backup"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self.note_label.setText(
            i18n.t("Backups include the SQLite snapshot, photos, teacher documents, audio files and SHA-256 manifest (no API keys).")
        )
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = backups.list_backup_history(limit=200)
        except SQLAlchemyError as exc:
            self.note_label.setText(str(exc))
            return
        self.table.setRowCount(len(rows))
        for r_idx, item in enumerate(rows):
            vals = [
                item.created_at,
                item.action,
                item.status,
                f"v{item.schema_version}" if item.schema_version is not None else "—",
                str(item.file_count),
                f"{item.size_bytes:,} B",
                item.archive_path,
            ]
            for c_idx, val in enumerate(vals):
                self.table.setItem(r_idx, c_idx, QTableWidgetItem(val))

    def create_backup_dialog(self) -> None:
        default_dir = DATA_DIR / "backups"
        default_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default_path = str(default_dir / f"ams-backup-{stamp}.zip")
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Save AMS backup"), default_path, "ZIP archive (*.zip)"
        )
        if not path:
            return
        try:
            if admins.is_session_enforcement_enabled() or admins.is_authenticated():
                backups.create_backup_authorized(path)
            else:
                backups.create_backup(path)
            QMessageBox.information(
                self, i18n.t("Backup complete"),
                i18n.t("Saved backup to {path}").format(path=path),
            )
            self.refresh()
        except (backups.BackupError, admins.AdministrationError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, i18n.t("Backup failed"), str(exc))

    def inspect_backup_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("Choose AMS backup"), "", "ZIP archive (*.zip)"
        )
        if not path:
            return
        try:
            info = backups.inspect_backup(path)
            QMessageBox.information(
                self, i18n.t("Verify backup"),
                f"{i18n.t('Valid backup archive')}\n"
                f"{i18n.t('Schema version')}: v{info['schema_version']}\n"
                f"{i18n.t('File count')}: {info['file_count']}\n"
                f"{i18n.t('Manifest verified')}: {i18n.t('Yes') if info['manifest_present'] else i18n.t('No')}",
            )
        except (backups.BackupError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, i18n.t("Backup failed"), str(exc))

    def restore_backup_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("Choose AMS backup"), "", "ZIP archive (*.zip)"
        )
        if not path:
            return
        try:
            info = backups.inspect_backup(path)
        except (backups.BackupError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, i18n.t("Restore failed"), str(exc))
            return
        dialog = RestoreConfirmationDialog(info, self)
        if not dialog.exec():
            return
        username, password = dialog.credentials()
        try:
            backups.restore_backup_authorized(path, username=username, password=password)
            QMessageBox.information(
                self, i18n.t("Restore complete"),
                i18n.t("Restart AMS to use the restored data."),
            )
            self.refresh()
        except (backups.BackupError, admins.AdministrationError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, i18n.t("Restore failed"), str(exc))


class AuditLogWindow(QDialog):
    """Read-only filterable audit log viewer with safe CSV export."""

    HEADERS: ClassVar[list[str]] = [
        "Time", "Actor", "Action", "Entity", "Result", "Source", "Reason", "Description",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1100, 620)
        self._rows: list = []
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self.refresh)
        self.result_combo = QComboBox()
        for value in ("", "SUCCESS", "FAILURE", "DENIED"):
            self.result_combo.addItem(value or i18n.t("All"), value)
        self.result_combo.currentIndexChanged.connect(self.refresh)
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(-30))
        self.start_date.dateChanged.connect(self.refresh)
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(QDate.currentDate())
        self.end_date.dateChanged.connect(self.refresh)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        self.export_btn = QPushButton()
        self.export_btn.clicked.connect(self.export_csv)

        bar.addWidget(self.search_edit, 1)
        bar.addWidget(self.result_combo)
        bar.addWidget(self.start_date)
        bar.addWidget(self.end_date)
        bar.addWidget(self.refresh_btn)
        bar.addWidget(self.export_btn)
        root.addLayout(bar)

        self.table = _table(self.HEADERS)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        root.addWidget(self.status_label)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Audit log"))
        self.search_edit.setPlaceholderText(i18n.t("Search action, actor or description…"))
        self.result_combo.setItemText(0, i18n.t("All"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.export_btn.setText(i18n.t("Export CSV"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self.refresh()

    def refresh(self, *_) -> None:
        try:
            rows = audit.query_audit_logs(
                result=self.result_combo.currentData() or None,
                start_date=self.start_date.date().toString("yyyy-MM-dd"),
                end_date=self.end_date.date().toString("yyyy-MM-dd"),
                query=self.search_edit.text().strip() or None,
                limit=300,
            )
        except SQLAlchemyError as exc:
            self.status_label.setText(str(exc))
            return
        self._rows = rows
        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            vals = [
                row.action_date,
                row.actor or "",
                row.action_type or row.action,
                row.entity_type or "",
                row.result or "SUCCESS",
                row.source_module or "",
                row.reason or "",
                row.description or row.changed_fields or "",
            ]
            for c_idx, val in enumerate(vals):
                self.table.setItem(r_idx, c_idx, QTableWidgetItem(str(val)))
        self.status_label.setText(f"{i18n.t('Records')}: {len(rows)}")

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "audit-log.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        try:
            audit.export_audit_csv(self._rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))


class SecuritySettingsWindow(QDialog):
    """Administrator security status, session timeout, lock/logout and quick links."""

    def __init__(self, parent=None, *, on_lock=None):
        super().__init__(parent)
        self._on_lock = on_lock
        self.setMinimumWidth(520)
        root = QVBoxLayout(self)

        self.info_group = QGroupBox()
        info_form = QFormLayout(self.info_group)
        self.username_val = QLabel()
        self.last_login_val = QLabel()
        self.pw_changed_val = QLabel()
        self.session_val = QLabel()
        self.info_labels = {
            "Username": QLabel(),
            "Last login": QLabel(),
            "Password changed": QLabel(),
            "Session status": QLabel(),
        }
        info_form.addRow(self.info_labels["Username"], self.username_val)
        info_form.addRow(self.info_labels["Last login"], self.last_login_val)
        info_form.addRow(self.info_labels["Password changed"], self.pw_changed_val)
        info_form.addRow(self.info_labels["Session status"], self.session_val)
        root.addWidget(self.info_group)

        self.policy_group = QGroupBox()
        policy_form = QFormLayout(self.policy_group)
        self.timeout_label = QLabel()
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(1, 240)
        self.save_btn = QPushButton()
        self.save_btn.clicked.connect(self.save_settings)
        policy_form.addRow(self.timeout_label, self.timeout_spin)
        policy_form.addRow(self.save_btn)
        root.addWidget(self.policy_group)

        btn_row = QHBoxLayout()
        self.change_pw_btn = QPushButton()
        self.change_pw_btn.clicked.connect(self.open_change_password)
        self.lock_btn = QPushButton()
        self.lock_btn.clicked.connect(self.lock_now)
        self.backup_btn = QPushButton()
        self.backup_btn.clicked.connect(lambda: BackupManagerWindow(self).exec())
        self.audit_btn = QPushButton()
        self.audit_btn.clicked.connect(lambda: AuditLogWindow(self).exec())
        for btn in (self.change_pw_btn, self.lock_btn, self.backup_btn, self.audit_btn):
            btn_row.addWidget(btn)
        root.addLayout(btn_row)

        self.encryption_note = QLabel()
        self.encryption_note.setWordWrap(True)
        root.addWidget(self.encryption_note)
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Security settings"))
        self.info_group.setTitle(i18n.t("Administrator account"))
        self.policy_group.setTitle(i18n.t("Session policy"))
        for key, lbl in self.info_labels.items():
            lbl.setText(i18n.t(key))
        self.timeout_label.setText(i18n.t("Session timeout (minutes)"))
        self.save_btn.setText(i18n.t("Save"))
        self.change_pw_btn.setText(i18n.t("Change password"))
        self.lock_btn.setText(i18n.t("Lock / sign out"))
        self.backup_btn.setText(i18n.t("Backup manager"))
        self.audit_btn.setText(i18n.t("Audit log"))
        self.encryption_note.setText(
            i18n.t("Local database and backups are unencrypted by design. Use Windows NTFS permissions and BitLocker for disk encryption.")
        )
        self.refresh()

    def refresh(self) -> None:
        cfg = admins.get_security_settings()
        self.username_val.setText(cfg["username"] or "—")
        self.last_login_val.setText(cfg["last_login_at"] or "—")
        self.pw_changed_val.setText(cfg["password_changed_at"] or "—")
        self.session_val.setText(i18n.t("Active") if cfg["session_active"] else i18n.t("Locked"))
        self.timeout_spin.setValue(int(cfg["session_timeout_minutes"]))

    def save_settings(self) -> None:
        try:
            if not admins.is_authenticated():
                dlg = LoginDialog(self, setup_mode=not admins.has_administrator())
                if not dlg.exec():
                    return
            admins.update_security_settings(session_timeout_minutes=self.timeout_spin.value())
            QMessageBox.information(self, i18n.t("Security settings"), i18n.t("Security settings saved."))
            self.refresh()
        except (admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def open_change_password(self) -> None:
        if not admins.has_administrator():
            LoginDialog(self, setup_mode=True).exec()
        else:
            PasswordChangeDialog(self).exec()
        self.refresh()

    def lock_now(self) -> None:
        admins.lock_session(reason="manual_lock")
        self.refresh()
        if callable(self._on_lock):
            self._on_lock()
        self.close()
