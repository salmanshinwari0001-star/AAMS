"""PySide6 attendance policies and read-only fine preview window."""
from __future__ import annotations

from typing import ClassVar

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app import attendance_policy_service as svc
from app import i18n
from app import student_attendance_service as export_svc


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class _PolicyDialog(QDialog):
    def __init__(self, parent, policy=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Attendance policy"))
        self.setMinimumWidth(400)
        form = QFormLayout(self)

        self.from_edit = QDateEdit(calendarPopup=True)
        parsed_from = QDate.fromString(policy.effective_from if policy else "", "yyyy-MM-dd")
        self.from_edit.setDate(parsed_from if parsed_from.isValid() else QDate.currentDate())
        form.addRow(i18n.t("Effective from"), self.from_edit)

        self.has_end_check = QCheckBox(i18n.t("Set end date"))
        self.to_edit = QDateEdit(calendarPopup=True)
        if policy and policy.effective_to:
            self.has_end_check.setChecked(True)
            parsed_to = QDate.fromString(policy.effective_to, "yyyy-MM-dd")
            self.to_edit.setDate(parsed_to if parsed_to.isValid() else QDate.currentDate())
        else:
            self.to_edit.setDate(QDate.currentDate())
            self.to_edit.setEnabled(False)
        self.has_end_check.toggled.connect(self.to_edit.setEnabled)
        form.addRow(self.has_end_check, self.to_edit)

        self.absence_edit = QLineEdit(svc.major_text(policy.unapproved_absence_fine_minor) if policy else "50.00")
        form.addRow(i18n.t("Unapproved absence fine"), self.absence_edit)

        self.late_edit = QLineEdit(svc.major_text(policy.late_fine_minor) if policy else "0.00")
        form.addRow(i18n.t("Late fine"), self.late_edit)

        self.currency_edit = QLineEdit(policy.currency_code if policy else "AFN")
        form.addRow(i18n.t("Currency"), self.currency_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> dict:
        return {
            "effective_from": self.from_edit.date().toString("yyyy-MM-dd"),
            "effective_to": self.to_edit.date().toString("yyyy-MM-dd") if self.has_end_check.isChecked() else None,
            "unapproved_absence_fine_text": self.absence_edit.text().strip(),
            "late_fine_text": self.late_edit.text().strip(),
            "currency_code": self.currency_edit.text().strip().upper() or "AFN",
        }


class AttendancePolicyWindow(QDialog):
    POLICY_HEADERS: ClassVar[list[str]] = [
        "ID", "Effective from", "Effective to", "Unapproved absence fine", "Late fine", "Currency",
    ]
    PREVIEW_HEADERS: ClassVar[list[str]] = [
        "Type", "Code", "Name", "Context", "Unapproved absence", "Late", "Currency", "Estimated fine",
    ]
    TAB_KEYS: ClassVar[tuple[str, ...]] = ("Policies", "Policy fine preview (read-only)")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(980, 580)
        self._policies: list = []
        self._preview_rows: list[dict] = []

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # Tab 1: Policies
        pol_page = QWidget()
        pol_layout = QVBoxLayout(pol_page)
        bar = QHBoxLayout()
        self.policy_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("Add policy", self.add_policy),
            ("Edit selected", self.edit_selected),
            ("Close policy", self.close_selected),
            ("Refresh", self.refresh),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            bar.addWidget(btn)
            self.policy_buttons[key] = btn
        bar.addStretch(1)
        pol_layout.addLayout(bar)
        self.policy_table = _table(self.POLICY_HEADERS)
        pol_layout.addWidget(self.policy_table, 1)
        self.policy_note = QLabel()
        self.policy_note.setWordWrap(True)
        pol_layout.addWidget(self.policy_note)
        self.tabs.addTab(pol_page, "")

        # Tab 2: Read-only fine preview
        prev_page = QWidget()
        prev_layout = QVBoxLayout(prev_page)
        prev_bar = QHBoxLayout()
        self.start_label = QLabel()
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.start_date.dateChanged.connect(self.refresh_preview)
        self.end_label = QLabel()
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(QDate.currentDate())
        self.end_date.dateChanged.connect(self.refresh_preview)
        self.export_btn = QPushButton()
        self.export_btn.clicked.connect(self.export_preview_csv)
        prev_bar.addWidget(self.start_label)
        prev_bar.addWidget(self.start_date)
        prev_bar.addWidget(self.end_label)
        prev_bar.addWidget(self.end_date)
        prev_bar.addWidget(self.export_btn)
        prev_bar.addStretch(1)
        prev_layout.addLayout(prev_bar)
        self.preview_table = _table(self.PREVIEW_HEADERS)
        prev_layout.addWidget(self.preview_table, 1)
        self.preview_note = QLabel()
        self.preview_note.setWordWrap(True)
        prev_layout.addWidget(self.preview_note)
        self.tabs.addTab(prev_page, "")

        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Attendance policies"))
        for key, btn in self.policy_buttons.items():
            btn.setText(i18n.t(key))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.export_btn.setText(i18n.t("Export CSV"))
        self.policy_note.setText(
            i18n.t("Policies define effective-dated fine previews only and never alter fee ledgers or salaries automatically.")
        )
        for idx, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(idx, i18n.t(key))
        self.policy_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.POLICY_HEADERS])
        self.preview_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.PREVIEW_HEADERS])
        self.refresh()

    def refresh(self, *_):
        try:
            policies = svc.list_policies()
        except (svc.AttendancePolicyError, SQLAlchemyError) as exc:
            self.policy_note.setText(str(exc))
            return
        self._policies = policies
        self.policy_table.setRowCount(len(policies))
        for r_idx, pol in enumerate(policies):
            vals = [
                str(pol.policy_id),
                pol.effective_from,
                pol.effective_to or i18n.t("Open"),
                svc.major_text(pol.unapproved_absence_fine_minor),
                svc.major_text(pol.late_fine_minor),
                pol.currency_code,
            ]
            for c_idx, val in enumerate(vals):
                self.policy_table.setItem(r_idx, c_idx, QTableWidgetItem(val))
        self.refresh_preview()

    def refresh_preview(self, *_):
        start = self.start_date.date().toString("yyyy-MM-dd")
        end = self.end_date.date().toString("yyyy-MM-dd")
        try:
            st = svc.calculate_student_fines_preview(start, end)
            tc = svc.calculate_teacher_fines_preview(start, end)
        except (svc.AttendancePolicyError, SQLAlchemyError) as exc:
            self.preview_note.setText(str(exc))
            return
        combined = [*st["rows"], *tc["rows"]]
        self._preview_rows = combined
        self.preview_table.setRowCount(len(combined))
        for r_idx, item in enumerate(combined):
            vals = [
                i18n.t("Student" if item["subject_type"] == "STUDENT" else "Teacher"),
                item["code"],
                item["name"],
                item["context"],
                str(item["unapproved_absences"]),
                str(item["late_days"]),
                item["currency_code"],
                svc.major_text(item["total_fine_minor"]),
            ]
            for c_idx, val in enumerate(vals):
                self.preview_table.setItem(r_idx, c_idx, QTableWidgetItem(val))
        merged_totals: dict[str, int] = {}
        for source in (st["totals_by_currency"], tc["totals_by_currency"]):
            for cur, amt in source.items():
                merged_totals[cur] = merged_totals.get(cur, 0) + amt
        totals = ", ".join(
            f"{svc.major_text(amt)} {cur}" for cur, amt in sorted(merged_totals.items())
        ) or "0.00"
        self.preview_note.setText(
            i18n.t(
                "Read-only preview (never posts fee charges automatically). Total: {totals} — Unmatched days: {unmatched}"
            ).format(totals=totals, unmatched=st["unmatched_days"] + tc["unmatched_days"])
        )

    def _selected_policy(self):
        row = self.policy_table.currentRow()
        if row < 0 or row >= len(self._policies):
            QMessageBox.information(self, i18n.t("Attendance policies"), i18n.t("Select a policy first."))
            return None
        return self._policies[row]

    def add_policy(self):
        dialog = _PolicyDialog(self)
        if dialog.exec():
            data = dialog.values()
            try:
                svc.create_policy(
                    data["effective_from"],
                    svc.minor_from_major(data["unapproved_absence_fine_text"], "Unapproved absence fine"),
                    late_fine_minor=svc.minor_from_major(data["late_fine_text"], "Late fine"),
                    currency_code=data["currency_code"],
                    effective_to=data["effective_to"],
                )
                self.refresh()
            except (svc.AttendancePolicyError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def edit_selected(self):
        policy = self._selected_policy()
        if policy is None:
            return
        dialog = _PolicyDialog(self, policy)
        if dialog.exec():
            data = dialog.values()
            try:
                svc.update_policy(
                    policy.policy_id,
                    effective_from=data["effective_from"],
                    effective_to=data["effective_to"],
                    clear_effective_to=data["effective_to"] is None,
                    unapproved_absence_fine_minor=svc.minor_from_major(
                        data["unapproved_absence_fine_text"], "Unapproved absence fine"
                    ),
                    late_fine_minor=svc.minor_from_major(data["late_fine_text"], "Late fine"),
                    currency_code=data["currency_code"],
                )
                self.refresh()
            except (svc.AttendancePolicyError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def close_selected(self):
        policy = self._selected_policy()
        if policy is None:
            return
        try:
            svc.close_policy(policy.policy_id, QDate.currentDate().toString("yyyy-MM-dd"))
            self.refresh()
        except (svc.AttendancePolicyError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_preview_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "attendance-fine-preview.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers = [i18n.t(h) for h in self.PREVIEW_HEADERS]
        rows = [
            [
                i18n.t("Student" if item["subject_type"] == "STUDENT" else "Teacher"),
                item["code"],
                item["name"],
                item["context"],
                item["unapproved_absences"],
                item["late_days"],
                item["currency_code"],
                svc.major_text(item["total_fine_minor"]),
            ]
            for item in self._preview_rows
        ]
        try:
            export_svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
