"""PySide6 teacher course assignment window with individual commission overrides."""
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from sqlalchemy.exc import SQLAlchemyError

from app import course_service as courses
from app import i18n
from app import teacher_service as svc


class TeacherAssignmentWindow(QDialog):
    HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Offering", "Section", "Valid from", "Valid to",
        "Commission %", "Override %", "Status", "Confirmed by",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1020, 600)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.teacher_filter = QComboBox()
        self.teacher_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(QLabel())
        self.teacher_filter_label = top.itemAt(0).widget()
        top.addWidget(self.teacher_filter, 1)
        self.offering_filter = QComboBox()
        self.offering_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.offering_filter, 1)
        root.addLayout(top)
        buttons = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (
            ("Assign teacher", self.assign_teacher),
            ("Change override %", self.change_override),
            ("End assignment", self.end_assignment),
            ("Set inactive", self.deactivate_assignment),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            buttons.addWidget(button)
            self.action_buttons[label] = button
        buttons.addStretch(1)
        root.addLayout(buttons)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)
        self.rate_label = QLabel()
        root.addWidget(self.rate_label)
        self.retranslate()
        self._load_filters()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher course assignments"))
        self.teacher_filter_label.setText(i18n.t("Teacher"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self._update_filter_texts()
        self.refresh()

    def _update_filter_texts(self):
        self.teacher_filter.setItemText(0, i18n.t("All teachers"))
        self.offering_filter.setItemText(0, i18n.t("All offerings"))
        for index in range(1, self.teacher_filter.count()):
            teacher = self.teacher_filter.itemData(index)
            if teacher is not None:
                self.teacher_filter.setItemText(
                    index, f"{teacher[0]} — {teacher[1]}".strip(" —"))
        for index in range(1, self.offering_filter.count()):
            offering = self.offering_filter.itemData(index)
            if offering is not None:
                self.offering_filter.setItemText(index, offering[0])

    def _load_filters(self):
        self.teacher_filter.blockSignals(True)
        self.offering_filter.blockSignals(True)
        self.teacher_filter.clear()
        self.teacher_filter.addItem("", None)
        for teacher in svc.list_teachers(include_inactive=True):
            label = " ".join(p for p in (teacher.first_name, teacher.last_name) if p)
            self.teacher_filter.addItem(teacher.teacher_code, (teacher.teacher_code, label, teacher.teacher_id))
        self.offering_filter.clear()
        self.offering_filter.addItem("", None)
        for offering in courses.list_offerings(include_inactive=True):
            self.offering_filter.addItem(offering.class_code, (offering.class_code, offering.class_id))
        self.teacher_filter.blockSignals(False)
        self.offering_filter.blockSignals(False)
        self._update_filter_texts()
        self.refresh()

    def _teacher_id(self):
        data = self.teacher_filter.currentData()
        return data[2] if data else None

    def _offering_id(self):
        data = self.offering_filter.currentData()
        return data[1] if data else None

    def refresh(self, *_):
        rows = svc.list_assignments(teacher_id=self._teacher_id(), offering_id=self._offering_id())
        self.table.setRowCount(len(rows))
        for row_index, item in enumerate(rows):
            assignment, teacher, offering = item["assignment"], item["teacher"], item["offering"]
            values = [
                teacher.teacher_code,
                " ".join(p for p in (teacher.first_name, teacher.last_name) if p),
                offering.class_code,
                offering.section_name or offering.batch_name or "",
                assignment.valid_from,
                assignment.valid_to or "",
                svc.percent_text(item["effective_bps"]) if item["effective_bps"] is not None else "",
                svc.percent_text(item["override_bps"]) if item["override_bps"] is not None else i18n.t("Default"),
                i18n.t(assignment.status),
                assignment.confirmed_by,
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, assignment.assignment_id)
                self.table.setItem(row_index, column, cell)
        offering_id = self._offering_id()
        if offering_id is not None:
            total = svc.offering_rate_total(offering_id)
            self.rate_label.setText(
                i18n.t("Total active commission for this offering: {percent}% (maximum 100%)").format(
                    percent=svc.percent_text(total))
            )
        else:
            self.rate_label.setText("")

    def _selected_assignment_id(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Teacher course assignments"), i18n.t("Select an assignment first."))
            return None
        return self.table.item(row, 0).data(Qt.UserRole)

    def _choose_teacher(self):
        teachers = svc.list_teachers(include_inactive=False)
        if not teachers:
            QMessageBox.information(self, i18n.t("Assign teacher"), i18n.t("No teacher records exist; register one first."))
            return None
        options = [f"{t.teacher_id}: {t.teacher_code} — {t.first_name} {t.last_name or ''}".strip() for t in teachers]
        value, ok = QInputDialog.getItem(self, i18n.t("Assign teacher"), i18n.t("Teacher"), options, 0, False)
        return int(value.split(":", 1)[0]) if ok and value else None

    def _choose_offering(self):
        offerings = [o for o in courses.list_offerings() if o.is_active]
        if not offerings:
            QMessageBox.information(
                self, i18n.t("Assign teacher"),
                i18n.t("Create an active Offering and set its fee plan first."))
            return None
        options = [f"{o.class_id}: {o.class_code} — {o.section_name or o.batch_name or ''}".strip() for o in offerings]
        value, ok = QInputDialog.getItem(self, i18n.t("Assign teacher"), i18n.t("Offering"), options, 0, False)
        return int(value.split(":", 1)[0]) if ok and value else None

    def assign_teacher(self):
        teacher_id = self._teacher_id() or self._choose_teacher()
        if teacher_id is None:
            return
        offering_id = self._offering_id() or self._choose_offering()
        if offering_id is None:
            return
        start, ok = QInputDialog.getText(self, i18n.t("Assign teacher"), i18n.t("Start YYYY-MM-DD"),
                                         text=QDate.currentDate().toString("yyyy-MM-dd"))
        if not ok or not start.strip():
            return
        end, ok = QInputDialog.getText(self, i18n.t("Assign teacher"), i18n.t("End YYYY-MM-DD (optional)"))
        if not ok:
            return
        override, ok = QInputDialog.getText(
            self, i18n.t("Assign teacher"),
            i18n.t("Commission % (blank uses the teacher's default rate)"))
        if not ok:
            return
        try:
            svc.assign_teacher(offering_id, teacher_id, start.strip(), end.strip() or None,
                               commission_percent=override.strip() or None)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def change_override(self):
        assignment_id = self._selected_assignment_id()
        if assignment_id is None:
            return
        value, ok = QInputDialog.getText(
            self, i18n.t("Change override %"),
            i18n.t("Commission % (blank uses the teacher's default rate)"))
        if not ok:
            return
        try:
            svc.update_assignment_rate(assignment_id, value.strip() or None)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def end_assignment(self):
        assignment_id = self._selected_assignment_id()
        if assignment_id is None:
            return
        end, ok = QInputDialog.getText(self, i18n.t("End assignment"), i18n.t("End YYYY-MM-DD"),
                                       text=QDate.currentDate().toString("yyyy-MM-dd"))
        if not ok or not end.strip():
            return
        try:
            svc.end_assignment(assignment_id, end.strip())
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def deactivate_assignment(self):
        assignment_id = self._selected_assignment_id()
        if assignment_id is None:
            return
        try:
            svc.set_assignment_status(assignment_id, "Inactive")
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
