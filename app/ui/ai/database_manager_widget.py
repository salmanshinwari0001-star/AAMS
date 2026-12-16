"""Dedicated Database Inventory & Safe Start Fresh screen (privacy-safe)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import backup_service, i18n
from app.ai import database_manager as dm
from app.ui.ai.workers import TaskWorker


class _SafeStartFreshDialog(QDialog):
    """Explicit confirmation wizard requiring admin auth + typed START FRESH phrase."""

    def __init__(self, preview: dict[str, Any], parent=None):
        super().__init__(parent)
        self.setMinimumWidth(520)
        self.setWindowTitle(i18n.t("Safe Start Fresh"))
        root = QVBoxLayout(self)

        inv = preview["inventory"]
        summary_lines = [
            f"{i18n.t('Database location')}: {inv['db_path']}",
            f"{i18n.t('Total records')}: {inv['total_records']}",
            f"{i18n.t('Integrity status')}: {inv['integrity_status']}",
            f"{i18n.t('Preserved lookup tables')}: {', '.join(preview['preserved_tables'].keys())}",
            "",
            preview["warning"],
        ]
        summary = QPlainTextEdit()
        summary.setReadOnly(True)
        summary.setPlainText("\n".join(summary_lines))
        summary.setMaximumHeight(160)
        root.addWidget(summary)

        form = QFormLayout()
        self.admin_user = QLineEdit()
        self.admin_pass = QLineEdit()
        self.admin_pass.setEchoMode(QLineEdit.Password)
        self.confirm_input = QLineEdit()
        self.confirm_input.setPlaceholderText(dm.CONFIRMATION_PHRASE)
        form.addRow(i18n.t("Administrator username"), self.admin_user)
        form.addRow(i18n.t("Administrator password"), self.admin_pass)
        form.addRow(
            i18n.t("Type '{phrase}' to confirm").format(phrase=dm.CONFIRMATION_PHRASE),
            self.confirm_input,
        )
        root.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.ok_btn = QPushButton(i18n.t("Create backup & start fresh"))
        self.ok_btn.clicked.connect(self.accept)
        self.cancel_btn = QPushButton(i18n.t("Cancel"))
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.ok_btn)
        buttons.addWidget(self.cancel_btn)
        root.addLayout(buttons)

    def values(self) -> tuple[str, str, str]:
        return self.admin_user.text().strip(), self.admin_pass.text(), self.confirm_input.text().strip()


class DatabaseManagerWidget(QWidget):
    """Privacy-safe database inventory, backup verification, restore and Safe Start Fresh."""

    TABLE_HEADERS = ("Table name", "Record count")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: TaskWorker | None = None
        root = QVBoxLayout(self)

        self.info_group = QGroupBox()
        form = QFormLayout(self.info_group)
        self.info_labels: dict[str, QLabel] = {}
        self.info_titles: dict[str, QLabel] = {}
        for key in (
            "Database location", "File size", "Integrity status", "Schema version",
            "Total records", "Photos count", "Audio count", "Backup status",
        ):
            t_lbl = QLabel()
            v_lbl = QLabel("—")
            v_lbl.setWordWrap(True)
            self.info_titles[key] = t_lbl
            self.info_labels[key] = v_lbl
            form.addRow(t_lbl, v_lbl)
        root.addWidget(self.info_group)

        actions = QHBoxLayout()
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh_async)
        self.backup_btn = QPushButton()
        self.backup_btn.clicked.connect(self.create_backup_async)
        self.restore_btn = QPushButton()
        self.restore_btn.clicked.connect(self.restore_backup_dialog)
        self.fresh_btn = QPushButton()
        self.fresh_btn.clicked.connect(self.run_safe_start_fresh)
        for btn in (self.refresh_btn, self.backup_btn, self.restore_btn, self.fresh_btn):
            actions.addWidget(btn)
        actions.addStretch(1)
        root.addLayout(actions)

        self.status_label = QLabel()
        root.addWidget(self.status_label)

        self.table = QTableWidget(0, len(self.TABLE_HEADERS))
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        self.retranslate()
        self.refresh_sync()

    def retranslate(self) -> None:
        self.info_group.setTitle(i18n.t("Database inventory (privacy-safe)"))
        for key, lbl in self.info_titles.items():
            lbl.setText(i18n.t(key))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.backup_btn.setText(i18n.t("Create backup"))
        self.restore_btn.setText(i18n.t("Restore backup"))
        self.fresh_btn.setText(i18n.t("Safe Start Fresh…"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.TABLE_HEADERS])

    def _apply_inventory(self, inv: dict[str, Any]) -> None:
        self.info_labels["Database location"].setText(inv["db_path"])
        kb = inv["file_size_bytes"] / 1024.0
        self.info_labels["File size"].setText(f"{kb:.1f} KB")
        self.info_labels["Integrity status"].setText(str(inv["integrity_status"]))
        self.info_labels["Schema version"].setText(f"v{inv['schema_version']} / v{inv['expected_schema_version']}")
        self.info_labels["Total records"].setText(str(inv["total_records"]))
        self.info_labels["Photos count"].setText(str(inv["photos_count"]))
        self.info_labels["Audio count"].setText(str(inv["audio_count"]))
        backup_text = (
            f"{inv['backup_count']} ({inv['latest_backup_path']})"
            if inv["latest_backup_path"]
            else str(inv["backup_count"])
        )
        self.info_labels["Backup status"].setText(backup_text)

        tables = inv.get("tables", [])
        self.table.setRowCount(len(tables))
        for idx, row in enumerate(tables):
            self.table.setItem(idx, 0, QTableWidgetItem(row["table"]))
            self.table.setItem(idx, 1, QTableWidgetItem(str(row["count"])))

    def refresh_sync(self) -> None:
        import sqlite3

        try:
            self._apply_inventory(dm.inspect_database_inventory())
        except (dm.DatabaseManagerError, sqlite3.Error, OSError, ValueError) as exc:
            self.status_label.setText(str(exc))

    def refresh_async(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.status_label.setText(i18n.t("Inspecting database…"))
        self._worker = TaskWorker(dm.inspect_database_inventory, parent=self)
        self._worker.succeeded.connect(lambda inv: (self._apply_inventory(inv), self.status_label.setText("")))
        self._worker.failed.connect(lambda err: self.status_label.setText(err))
        self._worker.start()

    def create_backup_async(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.status_label.setText(i18n.t("Creating and verifying backup…"))

        def _done(res: dict[str, Any]):
            self.status_label.setText(
                i18n.t("Backup saved: {path}").format(path=res["backup_path"])
            )
            self.refresh_sync()

        self._worker = TaskWorker(dm.create_managed_backup, "manual", parent=self)
        self._worker.succeeded.connect(_done)
        self._worker.failed.connect(lambda err: QMessageBox.warning(self, i18n.t("Backup failed"), err))
        self._worker.start()

    def restore_backup_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("Choose AMS backup"), "", "ZIP archive (*.zip)"
        )
        if not path:
            return
        ver = dm.verify_backup_archive(path)
        if not ver["valid"]:
            QMessageBox.warning(self, i18n.t("Restore failed"), str(ver.get("error")))
            return
        if QMessageBox.question(
            self, i18n.t("Restore backup"),
            i18n.t("This replaces the local database and photo/audio files. Continue?"),
        ) != QMessageBox.Yes:
            return
        try:
            backup_service.restore_backup(path)
            QMessageBox.information(
                self, i18n.t("Restore complete"),
                i18n.t("Restart AMS to use the restored data."),
            )
            self.refresh_sync()
        except (backup_service.BackupError, OSError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Restore failed"), str(exc))

    def run_safe_start_fresh(self) -> None:
        preview = dm.preview_start_fresh()
        dialog = _SafeStartFreshDialog(preview, self)
        if not dialog.exec():
            return
        username, password, confirm = dialog.values()
        if not username or not password:
            QMessageBox.warning(self, i18n.t("Safe Start Fresh"), i18n.t("Administrator credentials are required."))
            return
        self.status_label.setText(i18n.t("Running Safe Start Fresh workflow…"))

        def _done(res: dict[str, Any]):
            self.status_label.setText(i18n.t("Fresh database ready. Restart AMS to switch."))
            QMessageBox.information(
                self, i18n.t("Safe Start Fresh"),
                i18n.t("Backup verified and fresh database initialized. Restart AMS to activate: {path}").format(
                    path=res["new_db_path"]
                ),
            )
            self.refresh_sync()

        self._worker = TaskWorker(
            dm.safe_start_fresh, username, password, confirm, parent=self
        )
        self._worker.succeeded.connect(_done)
        self._worker.failed.connect(lambda err: (self.status_label.setText(err), QMessageBox.warning(self, i18n.t("Safe Start Fresh"), err)))
        self._worker.start()
