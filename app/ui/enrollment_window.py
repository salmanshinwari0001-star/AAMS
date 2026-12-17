"""Enrollment lifecycle management: enroll, transfer, withdraw, complete and history."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import course_service, i18n
from app.academic_models import ClassOffering
from app.database import SessionLocal
from app.models import Student
from app.ui import theme

HEADERS = ("ID", "Student code", "Student", "Program", "Offering", "Academic year", "Start", "End", "Status", "Notes")


class EnrollmentWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("Enrollment management"))
        self.resize(1100, 660)
        self._build()
        theme.apply_window_theme(self)
        self._load_combos()
        self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        filt = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(i18n.t("Search student, program or offering..."))
        self.search_edit.textChanged.connect(self.refresh)
        self.status_filter = QComboBox()
        self.status_filter.addItems(["", "Active", "Completed", "Withdrawn", "Transferred"])
        self.status_filter.currentTextChanged.connect(self.refresh)
        self.refresh_btn = QPushButton(i18n.t("Refresh"))
        self.refresh_btn.clicked.connect(self.refresh)
        filt.addWidget(self.search_edit, 1)
        filt.addWidget(self.status_filter)
        filt.addWidget(self.refresh_btn)
        root.addLayout(filt)

        form = QFormLayout()
        self.student_combo = QComboBox()
        self.offering_combo = QComboBox()
        self.start_edit = QLineEdit(date.today().isoformat())
        self.enroll_btn = QPushButton(i18n.t("Enroll in offering"))
        self.enroll_btn.clicked.connect(self._enroll)
        row_box = QHBoxLayout()
        row_box.addWidget(self.student_combo, 2)
        row_box.addWidget(self.offering_combo, 2)
        row_box.addWidget(self.start_edit, 1)
        row_box.addWidget(self.enroll_btn)
        form.addRow(i18n.t("New enrollment"), row_box)
        root.addLayout(form)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in HEADERS])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table, 1)

        self.empty_lbl = QLabel(i18n.t("No enrollments match the current filter."))
        self.empty_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty_lbl)

        actions = QHBoxLayout()
        self.transfer_btn = QPushButton(i18n.t("Transfer selected"))
        self.transfer_btn.clicked.connect(self._transfer)
        self.complete_btn = QPushButton(i18n.t("Mark completed"))
        self.complete_btn.clicked.connect(self._complete)
        self.withdraw_btn = QPushButton(i18n.t("Withdraw selected"))
        self.withdraw_btn.clicked.connect(self._withdraw)
        for b in (self.transfer_btn, self.complete_btn, self.withdraw_btn):
            actions.addWidget(b)
        actions.addStretch()
        root.addLayout(actions)

    def _load_combos(self) -> None:
        self.student_combo.clear()
        self.offering_combo.clear()
        with SessionLocal() as db:
            for st in db.scalars(select(Student).where(Student.status == "Active").order_by(Student.student_code)):
                self.student_combo.addItem(f"{st.student_code} — {st.first_name} {st.last_name or ''}".strip(), st.student_id)
            for off in db.scalars(select(ClassOffering).where(ClassOffering.is_active == 1).order_by(ClassOffering.class_code)):
                self.offering_combo.addItem(f"{off.class_code}", off.class_id)

    def _selected_enrollment_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Enrollment management"), i18n.t("Select an enrollment row first."))
            return None
        return int(self.table.item(row, 0).text())

    def refresh(self) -> None:
        rows = course_service.list_enrollment_history(
            status=self.status_filter.currentText() or None,
            search=self.search_edit.text(),
        )
        self.table.setRowCount(len(rows))
        self.empty_lbl.setVisible(not rows)
        for r, item in enumerate(rows):
            vals = (
                item["enrollment_id"],
                item["student_code"],
                item["student_name"],
                item["program_name"],
                item["class_code"],
                item["academic_year_name"],
                item["start_date"],
                item["end_date"],
                item["status"],
                item["notes"],
            )
            for c, val in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(val)))
        self.table.resizeColumnsToContents()

    def _enroll(self) -> None:
        sid = self.student_combo.currentData()
        oid = self.offering_combo.currentData()
        if not sid or not oid:
            QMessageBox.warning(self, i18n.t("Enrollment management"), i18n.t("Choose both student and offering."))
            return
        try:
            course_service.enroll_student_in_offering(sid, oid, self.start_edit.text().strip())
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Enrollment management"), str(exc))
            return
        self.refresh()

    def _transfer(self) -> None:
        eid = self._selected_enrollment_id()
        if eid is None:
            return
        options = [f"{self.offering_combo.itemData(i)}: {self.offering_combo.itemText(i)}" for i in range(self.offering_combo.count())]
        if not options:
            return
        choice, ok = QInputDialog.getItem(self, i18n.t("Transfer selected"), i18n.t("Target offering:"), options, 0, False)
        if not ok:
            return
        target_id = int(choice.split(":", 1)[0])
        reason, ok = QInputDialog.getText(self, i18n.t("Transfer selected"), i18n.t("Reason (required):"))
        if not ok:
            return
        try:
            course_service.transfer_enrollment(eid, target_id, date.today().isoformat(), reason)
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Enrollment management"), str(exc))
            return
        self.refresh()

    def _complete(self) -> None:
        eid = self._selected_enrollment_id()
        if eid is None:
            return
        when, ok = QInputDialog.getText(self, i18n.t("Mark completed"), i18n.t("Completion date (YYYY-MM-DD):"), text=date.today().isoformat())
        if not ok:
            return
        try:
            course_service.complete_enrollment(eid, when.strip())
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Enrollment management"), str(exc))
            return
        self.refresh()

    def _withdraw(self) -> None:
        eid = self._selected_enrollment_id()
        if eid is None:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Withdraw selected"), i18n.t("Reason (required):"))
        if not ok:
            return
        try:
            course_service.withdraw_enrollment(eid, date.today().isoformat(), reason)
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Enrollment management"), str(exc))
            return
        self.refresh()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Enrollment management"))
        self.search_edit.setPlaceholderText(i18n.t("Search student, program or offering..."))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.enroll_btn.setText(i18n.t("Enroll in offering"))
        self.transfer_btn.setText(i18n.t("Transfer selected"))
        self.complete_btn.setText(i18n.t("Mark completed"))
        self.withdraw_btn.setText(i18n.t("Withdraw selected"))
        self.empty_lbl.setText(i18n.t("No enrollments match the current filter."))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in HEADERS])
