"""Native PySide6 report export request/approval screen (Phase 5)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import i18n, teacher_reports
from app.ai import report_export_service

EXPORT_HEADERS = ("ID", "Report", "Format", "Requested by", "Status", "File", "Created")


class ReportExportWidget(QWidget):
    """Request a report export, then explicitly approve it before any file is written."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._exports: list[dict[str, Any]] = []
        root = QVBoxLayout(self)

        self.request_group = QGroupBox()
        form = QFormLayout(self.request_group)
        self.report_combo = QComboBox()
        for code, title in teacher_reports.REPORT_DEFINITIONS:
            self.report_combo.addItem(f"{code} — {title}", code)
        self.format_combo = QComboBox()
        self.format_combo.addItem("CSV", "CSV")
        self.format_combo.addItem("PDF", "PDF")
        self.period_input = QLineEdit()
        self.teacher_input = QLineEdit()
        self.labels: dict[str, QLabel] = {}
        for key, widget in (
            ("Report", self.report_combo),
            ("Format", self.format_combo),
            ("Period ID (optional)", self.period_input),
            ("Teacher ID (optional)", self.teacher_input),
        ):
            lbl = QLabel()
            self.labels[key] = lbl
            form.addRow(lbl, widget)
        row = QHBoxLayout()
        self.request_btn = QPushButton()
        self.request_btn.clicked.connect(self.request_export)
        row.addWidget(self.request_btn)
        row.addStretch(1)
        form.addRow("", row)
        root.addWidget(self.request_group)

        self.table = QTableWidget(0, len(EXPORT_HEADERS))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        self.approve_btn = QPushButton()
        self.approve_btn.clicked.connect(self.approve_selected)
        self.reject_btn = QPushButton()
        self.reject_btn.clicked.connect(self.reject_selected)
        for btn in (self.refresh_btn, self.approve_btn, self.reject_btn):
            actions.addWidget(btn)
        actions.addStretch(1)
        root.addLayout(actions)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.retranslate()
        self.refresh()

    def retranslate(self) -> None:
        self.request_group.setTitle(i18n.t("Export report"))
        for key, lbl in self.labels.items():
            lbl.setText(i18n.t(key))
        self.request_btn.setText(i18n.t("Draft export"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.approve_btn.setText(i18n.t("Approve and execute"))
        self.reject_btn.setText(i18n.t("Reject"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in EXPORT_HEADERS])

    def refresh(self) -> None:
        try:
            self._exports = report_export_service.list_exports(limit=100)
        except Exception as exc:  # noqa: BLE001 -- schema/DB error must not crash the window
            self._exports = []
            self.table.setRowCount(0)
            self.status_label.setText(str(exc))
            return
        self.table.setRowCount(len(self._exports))
        for idx, e in enumerate(self._exports):
            vals = [
                str(e["export_id"]), str(e["report_code"]), str(e["export_format"]),
                str(e.get("requested_by") or ""), str(e["status"]),
                str(e.get("file_path") or ""), str(e["created_at"]),
            ]
            for col, val in enumerate(vals):
                self.table.setItem(idx, col, QTableWidgetItem(val))

    def _selected(self) -> dict[str, Any] | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._exports):
            return None
        return self._exports[row]

    def request_export(self) -> None:
        params: dict[str, Any] = {}
        try:
            if self.period_input.text().strip():
                params["period_id"] = int(self.period_input.text().strip())
            if self.teacher_input.text().strip():
                params["teacher_id"] = int(self.teacher_input.text().strip())
        except ValueError:
            QMessageBox.warning(self, i18n.t("Export report"), i18n.t("IDs must be numbers."))
            return
        try:
            res = report_export_service.request_export(
                self.report_combo.currentData(),
                params,
                export_format=self.format_combo.currentData(),
                requested_by="desktop_operator",
            )
        except (report_export_service.ReportExportError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Export report"), str(exc))
            return
        self.status_label.setText(
            i18n.t("Export requested (not written yet).") + f" export_id={res['export_id']}"
        )
        self.refresh()

    def approve_selected(self) -> None:
        item = self._selected()
        if item is None:
            QMessageBox.information(self, i18n.t("Export report"), i18n.t("Select a request first."))
            return
        if QMessageBox.question(
            self, i18n.t("Export report"),
            i18n.t("Approve and write this report under the application data exports folder?"),
        ) != QMessageBox.Yes:
            return
        try:
            done = report_export_service.execute_export(item["export_id"], actor="desktop_operator")
        except (report_export_service.ReportExportError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Export report"), str(exc))
            self.refresh()
            return
        self.status_label.setText(f"{i18n.t('Export written to')}: {done['file_path']}")
        self.refresh()

    def reject_selected(self) -> None:
        item = self._selected()
        if item is None:
            return
        try:
            report_export_service.reject_export(item["export_id"], actor="desktop_operator")
        except (report_export_service.ReportExportError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Export report"), str(exc))
            return
        self.refresh()
