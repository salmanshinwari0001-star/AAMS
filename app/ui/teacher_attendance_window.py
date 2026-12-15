"""PySide6 teacher attendance and leave management window.

Attendance is recorded independently and never changes salary/commission.
Leaves move PENDING -> APPROVED / REJECTED / CANCELLED; approving a leave
marks the covered days as APPROVED_LEAVE in attendance where no record exists.
"""
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app import i18n
from app import teacher_service as svc

STATUS_LABELS = {
    "PRESENT": "Present", "ABSENT": "Absent", "LATE": "Late",
    "APPROVED_LEAVE": "Approved leave", "UNAPPROVED_ABSENCE": "Unapproved absence",
}
LEAVE_TYPE_LABELS = {
    "ANNUAL": "Annual", "SICK": "Sick", "EMERGENCY": "Emergency",
    "UNPAID": "Unpaid", "OTHER": "Other",
}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class TeacherAttendanceWindow(QDialog):
    ATT_HEADERS: ClassVar[list[str]] = ["Teacher code", "Teacher", "Date", "Status", "Remarks"]
    LEAVE_HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Type", "Start date", "End date", "Status", "Reason",
        "Requested by", "Decided by",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(980, 600)
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.teacher_filter = QComboBox()
        self.teacher_filter.currentIndexChanged.connect(self.refresh)
        self.teacher_label = QLabel()
        top.addWidget(self.teacher_label)
        top.addWidget(self.teacher_filter, 1)
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.start_date.dateChanged.connect(self.refresh)
        self.start_label = QLabel()
        top.addWidget(self.start_label)
        top.addWidget(self.start_date)
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(QDate.currentDate())
        self.end_date.dateChanged.connect(self.refresh)
        self.end_label = QLabel()
        top.addWidget(self.end_label)
        top.addWidget(self.end_date)
        root.addLayout(top)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        attendance_page = QWidget()
        att_layout = QVBoxLayout(attendance_page)
        att_buttons = QHBoxLayout()
        self.att_buttons = {}
        for label, handler in (("Record attendance", self.record_attendance),
                               ("Mark unapproved absence", self.mark_unapproved)):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            att_buttons.addWidget(button)
            self.att_buttons[label] = button
        att_buttons.addStretch(1)
        att_layout.addLayout(att_buttons)
        self.att_table = _table([i18n.t(h) for h in self.ATT_HEADERS])
        self.att_table.horizontalHeader().setStretchLastSection(True)
        att_layout.addWidget(self.att_table)
        self.att_summary = QLabel()
        att_layout.addWidget(self.att_summary)
        self.tabs.addTab(attendance_page, "")

        leave_page = QWidget()
        leave_layout = QVBoxLayout(leave_page)
        leave_buttons = QHBoxLayout()
        self.leave_buttons = {}
        for label, handler in (("Request leave", self.request_leave),
                               ("Approve leave", self.approve_leave),
                               ("Reject leave", self.reject_leave),
                               ("Cancel leave", self.cancel_leave)):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            leave_buttons.addWidget(button)
            self.leave_buttons[label] = button
        leave_buttons.addStretch(1)
        leave_layout.addLayout(leave_buttons)
        self.leave_table = _table([i18n.t(h) for h in self.LEAVE_HEADERS])
        self.leave_table.horizontalHeader().setStretchLastSection(True)
        leave_layout.addWidget(self.leave_table)
        self.tabs.addTab(leave_page, "")
        self._load_filters()
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher attendance and leaves"))
        self.teacher_label.setText(i18n.t("Teacher"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        for key, button in self.att_buttons.items():
            button.setText(i18n.t(key))
        for key, button in self.leave_buttons.items():
            button.setText(i18n.t(key))
        self.tabs.setTabText(0, i18n.t("Attendance"))
        self.tabs.setTabText(1, i18n.t("Leaves"))
        self.att_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ATT_HEADERS])
        self.leave_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.LEAVE_HEADERS])
        self._update_filter_texts()
        self.refresh()

    def _update_filter_texts(self):
        self.teacher_filter.setItemText(0, i18n.t("All teachers"))
        for index in range(1, self.teacher_filter.count()):
            data = self.teacher_filter.itemData(index)
            if data and data[1]:
                self.teacher_filter.setItemText(index, data[1])

    def _load_filters(self):
        self.teacher_filter.blockSignals(True)
        self.teacher_filter.clear()
        self.teacher_filter.addItem("", (None, None))
        for teacher in svc.list_teachers(include_inactive=True):
            label = f"{teacher.teacher_code} — {teacher.first_name} {teacher.last_name or ''}".strip()
            self.teacher_filter.addItem(label, (teacher.teacher_id, label))
        self.teacher_filter.blockSignals(False)
        self._update_filter_texts()
        self.refresh()

    def _teacher_id(self):
        data = self.teacher_filter.currentData()
        return data[0] if data else None

    def _date_range(self):
        return (self.start_date.date().toString("yyyy-MM-dd"),
                self.end_date.date().toString("yyyy-MM-dd"))

    def refresh(self, *_):
        teacher_id = self._teacher_id()
        start, end = self._date_range()
        try:
            records = svc.list_attendance(teacher_id=teacher_id, start_date=start, end_date=end)
            summary = svc.attendance_summary(teacher_id=teacher_id, start_date=start, end_date=end)
            leaves = svc.list_leaves(teacher_id=teacher_id)
        except (svc.TeacherError, SQLAlchemyError) as exc:
            self.att_summary.setText(str(exc))
            return
        teachers = {t.teacher_id: t for t in svc.list_teachers(include_inactive=True)}
        self.att_table.setRowCount(len(records))
        for row_index, record in enumerate(records):
            teacher = teachers.get(record.teacher_id)
            values = [
                teacher.teacher_code if teacher else "",
                " ".join(p for p in (teacher.first_name, teacher.last_name or "") if p) if teacher else "",
                record.attendance_date, i18n.t(STATUS_LABELS.get(record.status, record.status)),
                record.remarks or "",
            ]
            for column, value in enumerate(values):
                self.att_table.setItem(row_index, column, QTableWidgetItem(str(value)))
        self.att_summary.setText(
            i18n.t("Total records: {total} — Present: {present}, Absent: {absent}, Late: {late}, "
                   "Approved leave: {leave}, Unapproved absence: {unapproved}").format(
                total=summary["TOTAL"], present=summary["PRESENT"], absent=summary["ABSENT"],
                late=summary["LATE"], leave=summary["APPROVED_LEAVE"],
                unapproved=summary["UNAPPROVED_ABSENCE"])
        )
        self.leave_table.setRowCount(len(leaves))
        for row_index, leave in enumerate(leaves):
            teacher = teachers.get(leave.teacher_id)
            values = [
                teacher.teacher_code if teacher else "",
                " ".join(p for p in (teacher.first_name, teacher.last_name or "") if p) if teacher else "",
                i18n.t(LEAVE_TYPE_LABELS.get(leave.leave_type, leave.leave_type)),
                leave.start_date, leave.end_date, i18n.t(leave.status), leave.reason,
                leave.requested_by or "", leave.decided_by or "",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, leave.leave_id)
                self.leave_table.setItem(row_index, column, cell)

    def _choose_teacher(self):
        teachers = svc.list_teachers(include_inactive=False)
        if not teachers:
            QMessageBox.information(self, i18n.t("Teacher attendance"), i18n.t("No teacher records exist; register one first."))
            return None
        options = [f"{t.teacher_id}: {t.teacher_code} — {t.first_name} {t.last_name or ''}".strip() for t in teachers]
        value, ok = QInputDialog.getItem(self, i18n.t("Teacher attendance"), i18n.t("Teacher"), options, 0, False)
        return int(value.split(":", 1)[0]) if ok and value else None

    def record_attendance(self):
        teacher_id = self._teacher_id() or self._choose_teacher()
        if teacher_id is None:
            return
        statuses = list(STATUS_LABELS)
        labels = [i18n.t(STATUS_LABELS[s]) for s in statuses]
        choice, ok = QInputDialog.getItem(
            self, i18n.t("Record attendance"), i18n.t("Status"), labels, 0, False)
        if not ok:
            return
        date_text, ok = QInputDialog.getText(
            self, i18n.t("Record attendance"), i18n.t("Date YYYY-MM-DD"),
            text=QDate.currentDate().toString("yyyy-MM-dd"))
        if not ok or not date_text.strip():
            return
        remarks, ok = QInputDialog.getText(self, i18n.t("Record attendance"), i18n.t("Remarks"))
        if not ok:
            return
        try:
            svc.record_attendance(teacher_id, date_text.strip(), statuses[labels.index(choice)], remarks=remarks)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def mark_unapproved(self):
        teacher_id = self._teacher_id() or self._choose_teacher()
        if teacher_id is None:
            return
        date_text, ok = QInputDialog.getText(
            self, i18n.t("Mark unapproved absence"), i18n.t("Date YYYY-MM-DD"),
            text=QDate.currentDate().toString("yyyy-MM-dd"))
        if not ok or not date_text.strip():
            return
        try:
            svc.record_attendance(teacher_id, date_text.strip(), "UNAPPROVED_ABSENCE")
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def request_leave(self):
        teacher_id = self._teacher_id() or self._choose_teacher()
        if teacher_id is None:
            return
        types = list(LEAVE_TYPE_LABELS)
        labels = [i18n.t(LEAVE_TYPE_LABELS[t]) for t in types]
        choice, ok = QInputDialog.getItem(self, i18n.t("Request leave"), i18n.t("Leave type"), labels, 0, False)
        if not ok:
            return
        start, ok = QInputDialog.getText(self, i18n.t("Request leave"), i18n.t("Start YYYY-MM-DD"),
                                         text=QDate.currentDate().toString("yyyy-MM-dd"))
        if not ok or not start.strip():
            return
        end, ok = QInputDialog.getText(self, i18n.t("Request leave"), i18n.t("End YYYY-MM-DD (optional)"),
                                       text=start.strip())
        if not ok or not end.strip():
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Request leave"), i18n.t("Reason"))
        if not ok:
            return
        try:
            svc.request_leave(teacher_id, types[labels.index(choice)], start.strip(), end.strip(), reason)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _selected_leave(self):
        row = self.leave_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Leaves"), i18n.t("Select a leave request first."))
            return None
        return self.leave_table.item(row, 0).data(Qt.UserRole)

    def approve_leave(self):
        leave_id = self._selected_leave()
        if leave_id is None:
            return
        by, ok = QInputDialog.getText(self, i18n.t("Approve leave"), i18n.t("Approved by"))
        if not ok or not by.strip():
            return
        note, _ = QInputDialog.getText(self, i18n.t("Approve leave"), i18n.t("Reason"))
        try:
            svc.decide_leave(leave_id, "APPROVED", by.strip(), note)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def reject_leave(self):
        leave_id = self._selected_leave()
        if leave_id is None:
            return
        by, ok = QInputDialog.getText(self, i18n.t("Reject leave"), i18n.t("Approved by"))
        if not ok or not by.strip():
            return
        note, _ = QInputDialog.getText(self, i18n.t("Reject leave"), i18n.t("Reason"))
        try:
            svc.decide_leave(leave_id, "REJECTED", by.strip(), note)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def cancel_leave(self):
        leave_id = self._selected_leave()
        if leave_id is None:
            return
        try:
            svc.cancel_leave(leave_id)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
