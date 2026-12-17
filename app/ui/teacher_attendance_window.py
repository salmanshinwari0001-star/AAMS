"""PySide6 teacher attendance and leave management window.

Attendance is recorded independently and never changes salary/commission.
Leaves move PENDING -> APPROVED / REJECTED / CANCELLED; approving a leave
marks the covered days as APPROVED_LEAVE in attendance where no record exists.
"""
from __future__ import annotations

from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app import i18n
from app import student_attendance_service as export_svc
from app import teacher_service as svc

STATUS_LABELS = {
    "PRESENT": "Present", "ABSENT": "Absent", "LATE": "Late",
    "APPROVED_LEAVE": "Approved leave", "UNAPPROVED_ABSENCE": "Unapproved absence",
}
LEAVE_TYPE_LABELS = {
    "ANNUAL": "Annual", "SICK": "Sick", "EMERGENCY": "Emergency",
    "UNPAID": "Unpaid", "OTHER": "Other",
}
MATRIX_COLORS = {
    "P": "#d4edda",
    "L": "#fff3cd",
    "A": "#f8d7da",
    "AL": "#d1ecf1",
    "UA": "#f5c6cb",
}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _teacher_name(teacher) -> str:
    return " ".join(p for p in (teacher.first_name, teacher.last_name or "") if p)


class _TeacherAttendanceDialog(QDialog):
    def __init__(self, parent, teachers: list, *, current_teacher_id: int | None = None,
                 current_date: str | None = None, current_status: str = "PRESENT",
                 current_remarks: str = "", lock_key: bool = False):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Record attendance"))
        self.setMinimumWidth(400)
        form = QFormLayout(self)

        self.teacher_combo = QComboBox()
        for t in teachers:
            self.teacher_combo.addItem(f"{t.teacher_code} — {_teacher_name(t)}", t.teacher_id)
        if current_teacher_id is not None:
            idx = self.teacher_combo.findData(current_teacher_id)
            if idx >= 0:
                self.teacher_combo.setCurrentIndex(idx)
        self.teacher_combo.setEnabled(not lock_key)
        form.addRow(i18n.t("Teacher"), self.teacher_combo)

        self.date_edit = QDateEdit(calendarPopup=True)
        parsed = QDate.fromString(current_date or "", "yyyy-MM-dd")
        self.date_edit.setDate(parsed if parsed.isValid() else QDate.currentDate())
        self.date_edit.setMaximumDate(QDate.currentDate())
        self.date_edit.setEnabled(not lock_key)
        form.addRow(i18n.t("Date"), self.date_edit)

        self.status_combo = QComboBox()
        for code, key in STATUS_LABELS.items():
            self.status_combo.addItem(i18n.t(key), code)
        idx = self.status_combo.findData(current_status)
        if idx >= 0:
            self.status_combo.setCurrentIndex(idx)
        form.addRow(i18n.t("Status"), self.status_combo)

        self.remarks_edit = QLineEdit(current_remarks)
        form.addRow(i18n.t("Remarks"), self.remarks_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> tuple[int | None, str, str, str]:
        return (
            self.teacher_combo.currentData(),
            self.date_edit.date().toString("yyyy-MM-dd"),
            self.status_combo.currentData(),
            self.remarks_edit.text().strip(),
        )


class _TeacherLeaveDialog(QDialog):
    def __init__(self, parent, teachers: list, *, current_teacher_id: int | None = None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Request leave"))
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.teacher_combo = QComboBox()
        for t in teachers:
            self.teacher_combo.addItem(f"{t.teacher_code} — {_teacher_name(t)}", t.teacher_id)
        if current_teacher_id is not None:
            idx = self.teacher_combo.findData(current_teacher_id)
            if idx >= 0:
                self.teacher_combo.setCurrentIndex(idx)
        form.addRow(i18n.t("Teacher"), self.teacher_combo)

        self.type_combo = QComboBox()
        for code, key in LEAVE_TYPE_LABELS.items():
            self.type_combo.addItem(i18n.t(key), code)
        form.addRow(i18n.t("Leave type"), self.type_combo)

        self.start_edit = QDateEdit(calendarPopup=True)
        self.start_edit.setDate(QDate.currentDate())
        form.addRow(i18n.t("Start date"), self.start_edit)

        self.end_edit = QDateEdit(calendarPopup=True)
        self.end_edit.setDate(QDate.currentDate())
        form.addRow(i18n.t("End date"), self.end_edit)

        self.reason_edit = QLineEdit()
        form.addRow(i18n.t("Reason"), self.reason_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> tuple[int | None, str, str, str, str]:
        return (
            self.teacher_combo.currentData(),
            self.type_combo.currentData(),
            self.start_edit.date().toString("yyyy-MM-dd"),
            self.end_edit.date().toString("yyyy-MM-dd"),
            self.reason_edit.text().strip(),
        )


class TeacherAttendanceWindow(QDialog):
    ROLL_HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Recorded", "Status", "Remarks",
    ]
    ATT_HEADERS: ClassVar[list[str]] = ["Teacher code", "Teacher", "Date", "Status", "Remarks"]
    LEAVE_HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Type", "Start date", "End date", "Status", "Reason",
        "Requested by", "Decided by",
    ]
    SUMMARY_HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Total",
        "Present", "Late", "Absent", "Approved leave", "Unapproved absence", "Attendance %",
    ]
    TAB_KEYS: ClassVar[tuple[str, ...]] = (
        "Daily roll call", "Attendance", "Leaves", "Teacher summary", "Monthly matrix",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1120, 660)
        self._roster: list[dict] = []
        self._records: list = []
        self._leaves: list = []
        self._summary_rows: list[dict] = []
        self._matrix_data: dict = {"days": [], "rows": []}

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

        # Tab 1: Daily roll call
        roll_page = QWidget()
        roll_layout = QVBoxLayout(roll_page)
        roll_bar = QHBoxLayout()
        self.roll_date_label = QLabel()
        self.roll_date = QDateEdit(calendarPopup=True)
        self.roll_date.setDate(QDate.currentDate())
        self.roll_date.setMaximumDate(QDate.currentDate())
        self.roll_date.dateChanged.connect(self._refresh_roster)
        roll_bar.addWidget(self.roll_date_label)
        roll_bar.addWidget(self.roll_date)
        self.mark_all_present_btn = QPushButton()
        self.mark_all_present_btn.clicked.connect(lambda: self._mark_all("PRESENT"))
        self.mark_all_absent_btn = QPushButton()
        self.mark_all_absent_btn.clicked.connect(lambda: self._mark_all("ABSENT"))
        self.mark_all_late_btn = QPushButton()
        self.mark_all_late_btn.clicked.connect(lambda: self._mark_all("LATE"))
        self.save_roll_btn = QPushButton()
        self.save_roll_btn.clicked.connect(self.save_roll_call)
        for btn in (self.mark_all_present_btn, self.mark_all_absent_btn, self.mark_all_late_btn, self.save_roll_btn):
            roll_bar.addWidget(btn)
        roll_bar.addStretch(1)
        roll_layout.addLayout(roll_bar)
        self.roll_table = _table(self.ROLL_HEADERS)
        roll_layout.addWidget(self.roll_table, 1)
        self.roll_status = QLabel()
        roll_layout.addWidget(self.roll_status)
        self.tabs.addTab(roll_page, "")

        # Tab 2: Attendance records
        attendance_page = QWidget()
        att_layout = QVBoxLayout(attendance_page)
        att_buttons = QHBoxLayout()
        self.att_status_label = QLabel()
        self.att_status_filter = QComboBox()
        self.att_status_filter.addItem("", None)
        for code in STATUS_LABELS:
            self.att_status_filter.addItem("", code)
        self.att_status_filter.currentIndexChanged.connect(self.refresh)
        att_buttons.addWidget(self.att_status_label)
        att_buttons.addWidget(self.att_status_filter)
        self.att_buttons: dict[str, QPushButton] = {}
        for label, handler in (
            ("Record attendance", self.record_attendance),
            ("Edit selected", self.edit_selected),
            ("Mark unapproved absence", self.mark_unapproved),
            ("Delete selected", self.delete_selected),
            ("Export CSV", self.export_records_csv),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            att_buttons.addWidget(button)
            self.att_buttons[label] = button
        att_buttons.addStretch(1)
        att_layout.addLayout(att_buttons)
        self.att_table = _table([i18n.t(h) for h in self.ATT_HEADERS])
        att_layout.addWidget(self.att_table, 1)
        self.att_summary = QLabel()
        att_layout.addWidget(self.att_summary)
        self.tabs.addTab(attendance_page, "")

        # Tab 3: Leaves
        leave_page = QWidget()
        leave_layout = QVBoxLayout(leave_page)
        leave_buttons = QHBoxLayout()
        self.leave_status_label = QLabel()
        self.leave_status_filter = QComboBox()
        self.leave_status_filter.addItem("", None)
        for st_code in svc.LEAVE_STATUSES:
            self.leave_status_filter.addItem("", st_code)
        self.leave_status_filter.currentIndexChanged.connect(self.refresh)
        leave_buttons.addWidget(self.leave_status_label)
        leave_buttons.addWidget(self.leave_status_filter)
        self.leave_buttons: dict[str, QPushButton] = {}
        for label, handler in (
            ("Request leave", self.request_leave),
            ("Approve leave", self.approve_leave),
            ("Reject leave", self.reject_leave),
            ("Cancel leave", self.cancel_leave),
            ("Export CSV", self.export_leaves_csv),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            leave_buttons.addWidget(button)
            self.leave_buttons[label] = button
        leave_buttons.addStretch(1)
        leave_layout.addLayout(leave_buttons)
        self.leave_table = _table([i18n.t(h) for h in self.LEAVE_HEADERS])
        leave_layout.addWidget(self.leave_table, 1)
        self.tabs.addTab(leave_page, "")

        # Tab 4: Teacher summary
        sum_page = QWidget()
        sum_layout = QVBoxLayout(sum_page)
        sum_bar = QHBoxLayout()
        self.export_summary_csv_btn = QPushButton()
        self.export_summary_csv_btn.clicked.connect(self.export_summary_csv)
        self.export_summary_pdf_btn = QPushButton()
        self.export_summary_pdf_btn.clicked.connect(self.export_summary_pdf)
        sum_bar.addWidget(self.export_summary_csv_btn)
        sum_bar.addWidget(self.export_summary_pdf_btn)
        sum_bar.addStretch(1)
        sum_layout.addLayout(sum_bar)
        self.summary_table = _table(self.SUMMARY_HEADERS)
        sum_layout.addWidget(self.summary_table, 1)
        self.summary_note = QLabel()
        sum_layout.addWidget(self.summary_note)
        self.tabs.addTab(sum_page, "")

        # Tab 5: Monthly matrix
        mat_page = QWidget()
        mat_layout = QVBoxLayout(mat_page)
        mat_bar = QHBoxLayout()
        self.matrix_year_label = QLabel()
        self.matrix_year = QSpinBox()
        self.matrix_year.setRange(2000, 2100)
        self.matrix_year.setValue(QDate.currentDate().year())
        self.matrix_year.valueChanged.connect(self._refresh_matrix)
        self.matrix_month_label = QLabel()
        self.matrix_month = QSpinBox()
        self.matrix_month.setRange(1, 12)
        self.matrix_month.setValue(QDate.currentDate().month())
        self.matrix_month.valueChanged.connect(self._refresh_matrix)
        self.export_matrix_btn = QPushButton()
        self.export_matrix_btn.clicked.connect(self.export_matrix_csv)
        mat_bar.addWidget(self.matrix_year_label)
        mat_bar.addWidget(self.matrix_year)
        mat_bar.addWidget(self.matrix_month_label)
        mat_bar.addWidget(self.matrix_month)
        mat_bar.addWidget(self.export_matrix_btn)
        mat_bar.addStretch(1)
        mat_layout.addLayout(mat_bar)
        self.matrix_table = QTableWidget(0, 0)
        self.matrix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        mat_layout.addWidget(self.matrix_table, 1)
        self.matrix_legend = QLabel()
        mat_layout.addWidget(self.matrix_legend)
        self.tabs.addTab(mat_page, "")

        self._load_filters()
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher attendance and leaves"))
        self.teacher_label.setText(i18n.t("Teacher"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.roll_date_label.setText(i18n.t("Roll call date"))
        self.mark_all_present_btn.setText(i18n.t("Mark all present"))
        self.mark_all_absent_btn.setText(i18n.t("Mark all absent"))
        self.mark_all_late_btn.setText(i18n.t("Mark all late"))
        self.save_roll_btn.setText(i18n.t("Save roll call"))
        self.att_status_label.setText(i18n.t("Status"))
        self.leave_status_label.setText(i18n.t("Status"))
        self.export_summary_csv_btn.setText(i18n.t("Export CSV"))
        self.export_summary_pdf_btn.setText(i18n.t("Export PDF"))
        self.matrix_year_label.setText(i18n.t("Year"))
        self.matrix_month_label.setText(i18n.t("Month"))
        self.export_matrix_btn.setText(i18n.t("Export CSV"))
        self.matrix_legend.setText(
            i18n.t("Legend: P = Present, L = Late, A = Absent, AL = Approved leave, UA = Unapproved absence")
        )
        for key, button in self.att_buttons.items():
            button.setText(i18n.t(key))
        for key, button in self.leave_buttons.items():
            button.setText(i18n.t(key))
        for idx, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(idx, i18n.t(key))
        self.roll_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ROLL_HEADERS])
        self.att_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ATT_HEADERS])
        self.leave_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.LEAVE_HEADERS])
        self.summary_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.SUMMARY_HEADERS])
        self._update_filter_texts()
        self.refresh()

    def _update_filter_texts(self):
        if self.teacher_filter.count():
            self.teacher_filter.setItemText(0, i18n.t("All teachers"))
            for index in range(1, self.teacher_filter.count()):
                data = self.teacher_filter.itemData(index)
                if data and data[1]:
                    self.teacher_filter.setItemText(index, data[1])
        if self.att_status_filter.count():
            self.att_status_filter.setItemText(0, i18n.t("All statuses"))
            for idx in range(1, self.att_status_filter.count()):
                code = self.att_status_filter.itemData(idx)
                if code:
                    self.att_status_filter.setItemText(idx, i18n.t(STATUS_LABELS.get(code, code)))
        if self.leave_status_filter.count():
            self.leave_status_filter.setItemText(0, i18n.t("All statuses"))
            for idx in range(1, self.leave_status_filter.count()):
                code = self.leave_status_filter.itemData(idx)
                if code:
                    self.leave_status_filter.setItemText(idx, i18n.t(code))

    def _load_filters(self):
        self.teacher_filter.blockSignals(True)
        self.teacher_filter.clear()
        self.teacher_filter.addItem("", (None, None))
        for teacher in svc.list_teachers(include_inactive=True):
            label = f"{teacher.teacher_code} — {_teacher_name(teacher)}"
            self.teacher_filter.addItem(label, (teacher.teacher_id, label))
        self.teacher_filter.blockSignals(False)
        self._update_filter_texts()
        self.refresh()

    def _teacher_id(self):
        data = self.teacher_filter.currentData()
        return data[0] if data else None

    def _date_range(self):
        return (
            self.start_date.date().toString("yyyy-MM-dd"),
            self.end_date.date().toString("yyyy-MM-dd"),
        )

    def refresh(self, *_):
        self._refresh_roster()
        teacher_id = self._teacher_id()
        start, end = self._date_range()
        att_status = self.att_status_filter.currentData()
        leave_status = self.leave_status_filter.currentData()
        try:
            records = svc.list_attendance(
                teacher_id=teacher_id, start_date=start, end_date=end, status=att_status
            )
            summary = svc.attendance_summary(teacher_id=teacher_id, start_date=start, end_date=end)
            leaves = svc.list_leaves(teacher_id=teacher_id, status=leave_status)
            breakdown = svc.teacher_attendance_breakdown(start_date=start, end_date=end)
        except (svc.TeacherError, SQLAlchemyError) as exc:
            self.att_summary.setText(str(exc))
            return
        teachers = {t.teacher_id: t for t in svc.list_teachers(include_inactive=True)}
        self._records = records
        self.att_table.setRowCount(len(records))
        for row_index, record in enumerate(records):
            teacher = teachers.get(record.teacher_id)
            values = [
                teacher.teacher_code if teacher else "",
                _teacher_name(teacher) if teacher else "",
                record.attendance_date,
                i18n.t(STATUS_LABELS.get(record.status, record.status)),
                record.remarks or "",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, record.attendance_id)
                self.att_table.setItem(row_index, column, cell)
        self.att_summary.setText(
            i18n.t("Total records: {total} — Present: {present}, Absent: {absent}, Late: {late}, "
                   "Approved leave: {leave}, Unapproved absence: {unapproved}").format(
                total=summary["TOTAL"], present=summary["PRESENT"], absent=summary["ABSENT"],
                late=summary["LATE"], leave=summary["APPROVED_LEAVE"],
                unapproved=summary["UNAPPROVED_ABSENCE"])
        )
        self._leaves = leaves
        self.leave_table.setRowCount(len(leaves))
        for row_index, leave in enumerate(leaves):
            teacher = teachers.get(leave.teacher_id)
            values = [
                teacher.teacher_code if teacher else "",
                _teacher_name(teacher) if teacher else "",
                i18n.t(LEAVE_TYPE_LABELS.get(leave.leave_type, leave.leave_type)),
                leave.start_date, leave.end_date, i18n.t(leave.status), leave.reason,
                leave.requested_by or "", leave.decided_by or "",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.UserRole, leave.leave_id)
                self.leave_table.setItem(row_index, column, cell)
        self._summary_rows = breakdown
        if teacher_id is not None:
            breakdown = [row for row in breakdown if row["teacher"].teacher_id == teacher_id]
            self._summary_rows = breakdown
        self.summary_table.setRowCount(len(breakdown))
        for r_idx, row in enumerate(breakdown):
            t = row["teacher"]
            vals = [
                t.teacher_code, _teacher_name(t),
                str(row["TOTAL"]), str(row["PRESENT"]), str(row["LATE"]),
                str(row["ABSENT"]), str(row["APPROVED_LEAVE"]),
                str(row["UNAPPROVED_ABSENCE"]), f"{row['RATE_PERCENT']:.1f}%",
            ]
            for c_idx, val in enumerate(vals):
                self.summary_table.setItem(r_idx, c_idx, QTableWidgetItem(val))
        self.summary_note.setText(
            i18n.t("Attendance % is calculated as (Present + Late) / Total recorded days.")
        )
        self._refresh_matrix()

    def _refresh_roster(self, *_):
        day = self.roll_date.date().toString("yyyy-MM-dd")
        try:
            roster = svc.teacher_attendance_roster_for_date(day)
        except (svc.TeacherError, SQLAlchemyError) as exc:
            self.roll_status.setText(str(exc))
            return
        self._roster = roster
        self.roll_table.setRowCount(len(roster))
        recorded_count = 0
        for row_idx, item in enumerate(roster):
            teacher = item["teacher"]
            recorded = item["attendance"] is not None
            if recorded:
                recorded_count += 1
            code_item = QTableWidgetItem(teacher.teacher_code)
            code_item.setData(Qt.UserRole, teacher.teacher_id)
            self.roll_table.setItem(row_idx, 0, code_item)
            self.roll_table.setItem(row_idx, 1, QTableWidgetItem(_teacher_name(teacher)))
            self.roll_table.setItem(
                row_idx, 2, QTableWidgetItem(i18n.t("Yes") if recorded else i18n.t("Not recorded"))
            )
            combo = QComboBox()
            for status_code, label_key in STATUS_LABELS.items():
                combo.addItem(i18n.t(label_key), status_code)
            idx = combo.findData(item["status"] or "PRESENT")
            if idx >= 0:
                combo.setCurrentIndex(idx)
            self.roll_table.setCellWidget(row_idx, 3, combo)
            self.roll_table.setCellWidget(row_idx, 4, QLineEdit(item["remarks"]))
        self.roll_status.setText(
            i18n.t("Active teachers: {total} — Already recorded: {recorded}").format(
                total=len(roster), recorded=recorded_count
            )
        )

    def _refresh_matrix(self, *_):
        try:
            data = svc.teacher_monthly_matrix(self.matrix_year.value(), self.matrix_month.value())
        except (svc.TeacherError, SQLAlchemyError) as exc:
            self.matrix_legend.setText(str(exc))
            return
        teacher_id = self._teacher_id()
        rows = data["rows"]
        if teacher_id is not None:
            rows = [r for r in rows if r["teacher"].teacher_id == teacher_id]
        data = {**data, "rows": rows}
        self._matrix_data = data
        days = data["days"]
        headers = [
            i18n.t("Teacher code"), i18n.t("Teacher"),
            *[d[-2:] for d in days],
            i18n.t("Total"), i18n.t("Attendance %"),
        ]
        self.matrix_table.setColumnCount(len(headers))
        self.matrix_table.setHorizontalHeaderLabels(headers)
        self.matrix_table.setRowCount(len(rows))
        for r_idx, item in enumerate(rows):
            t = item["teacher"]
            self.matrix_table.setItem(r_idx, 0, QTableWidgetItem(t.teacher_code))
            self.matrix_table.setItem(r_idx, 1, QTableWidgetItem(_teacher_name(t)))
            for d_idx, code in enumerate(item["codes"]):
                cell = QTableWidgetItem(code)
                cell.setTextAlignment(Qt.AlignCenter)
                color = MATRIX_COLORS.get(code)
                if color:
                    cell.setBackground(QColor(color))
                    cell.setForeground(QColor("#111111"))
                self.matrix_table.setItem(r_idx, 2 + d_idx, cell)
            self.matrix_table.setItem(r_idx, 2 + len(days), QTableWidgetItem(str(item["TOTAL"])))
            self.matrix_table.setItem(r_idx, 3 + len(days), QTableWidgetItem(f"{item['RATE_PERCENT']:.1f}%"))
        self.matrix_table.resizeColumnsToContents()

    def _mark_all(self, status_code: str):
        for row_idx in range(self.roll_table.rowCount()):
            combo = self.roll_table.cellWidget(row_idx, 3)
            if isinstance(combo, QComboBox):
                idx = combo.findData(status_code)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def save_roll_call(self):
        if not self._roster:
            QMessageBox.information(
                self, i18n.t("Daily roll call"),
                i18n.t("No teacher records exist; register one first."),
            )
            return
        entries = []
        for row_idx in range(self.roll_table.rowCount()):
            teacher_id = self.roll_table.item(row_idx, 0).data(Qt.UserRole)
            combo = self.roll_table.cellWidget(row_idx, 3)
            remark_edit = self.roll_table.cellWidget(row_idx, 4)
            entries.append({
                "teacher_id": teacher_id,
                "status": combo.currentData() if isinstance(combo, QComboBox) else "PRESENT",
                "remarks": remark_edit.text().strip() if isinstance(remark_edit, QLineEdit) else "",
            })
        day = self.roll_date.date().toString("yyyy-MM-dd")
        try:
            count = svc.record_bulk_attendance(entries, day)
            QMessageBox.information(
                self, i18n.t("Daily roll call"),
                i18n.t("Saved attendance for {count} teacher(s).").format(count=count),
            )
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def record_attendance(self):
        teachers = svc.list_teachers(include_inactive=False)
        if not teachers:
            QMessageBox.information(
                self, i18n.t("Teacher attendance"),
                i18n.t("No teacher records exist; register one first."),
            )
            return
        dialog = _TeacherAttendanceDialog(self, teachers, current_teacher_id=self._teacher_id())
        if dialog.exec():
            teacher_id, day, status, remarks = dialog.values()
            if teacher_id is None:
                return
            try:
                svc.record_attendance(teacher_id, day, status, remarks=remarks)
                self.refresh()
            except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _selected_record(self):
        row = self.att_table.currentRow()
        if row < 0 or row >= len(self._records):
            QMessageBox.information(
                self, i18n.t("Attendance"), i18n.t("Select an attendance record first.")
            )
            return None
        return self._records[row]

    def edit_selected(self):
        record = self._selected_record()
        if record is None:
            return
        teacher = svc.get_teacher(record.teacher_id)
        if teacher is None:
            return
        dialog = _TeacherAttendanceDialog(
            self, [teacher],
            current_teacher_id=record.teacher_id,
            current_date=record.attendance_date,
            current_status=record.status,
            current_remarks=record.remarks or "",
            lock_key=True,
        )
        if dialog.exec():
            _teacher_id, _day, status, remarks = dialog.values()
            reason, ok = QInputDialog.getText(
                self, i18n.t("Correction reason"), i18n.t("Reason (required):")
            )
            if not ok:
                return
            try:
                svc.correct_teacher_attendance(record.attendance_id, status, reason, remarks=remarks)
                self.refresh()
            except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def delete_selected(self):
        record = self._selected_record()
        if record is None:
            return
        question = i18n.t("Delete attendance record for {date}?").format(date=record.attendance_date)
        if QMessageBox.question(self, i18n.t("Delete selected"), question) != QMessageBox.Yes:
            return
        try:
            svc.delete_attendance(record.attendance_id)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def mark_unapproved(self):
        teachers = svc.list_teachers(include_inactive=False)
        if not teachers:
            QMessageBox.information(
                self, i18n.t("Teacher attendance"),
                i18n.t("No teacher records exist; register one first."),
            )
            return
        dialog = _TeacherAttendanceDialog(
            self, teachers,
            current_teacher_id=self._teacher_id(),
            current_status="UNAPPROVED_ABSENCE",
        )
        if dialog.exec():
            teacher_id, day, _status, remarks = dialog.values()
            if teacher_id is None:
                return
            try:
                svc.record_attendance(teacher_id, day, "UNAPPROVED_ABSENCE", remarks=remarks)
                self.refresh()
            except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def request_leave(self):
        teachers = svc.list_teachers(include_inactive=False)
        if not teachers:
            QMessageBox.information(
                self, i18n.t("Teacher attendance"),
                i18n.t("No teacher records exist; register one first."),
            )
            return
        dialog = _TeacherLeaveDialog(self, teachers, current_teacher_id=self._teacher_id())
        if dialog.exec():
            teacher_id, leave_type, start, end, reason = dialog.values()
            if teacher_id is None:
                return
            try:
                svc.request_leave(teacher_id, leave_type, start, end, reason)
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

    def export_records_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "teacher-attendance.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        teachers = {t.teacher_id: t for t in svc.list_teachers(include_inactive=True)}
        headers = [i18n.t(h) for h in self.ATT_HEADERS]
        rows = [
            [
                teachers[r.teacher_id].teacher_code if r.teacher_id in teachers else "",
                _teacher_name(teachers[r.teacher_id]) if r.teacher_id in teachers else "",
                r.attendance_date,
                i18n.t(STATUS_LABELS.get(r.status, r.status)),
                r.remarks or "",
            ]
            for r in self._records
        ]
        try:
            export_svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_leaves_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "teacher-leaves.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        teachers = {t.teacher_id: t for t in svc.list_teachers(include_inactive=True)}
        headers = [i18n.t(h) for h in self.LEAVE_HEADERS]
        rows = [
            [
                teachers[lv.teacher_id].teacher_code if lv.teacher_id in teachers else "",
                _teacher_name(teachers[lv.teacher_id]) if lv.teacher_id in teachers else "",
                i18n.t(LEAVE_TYPE_LABELS.get(lv.leave_type, lv.leave_type)),
                lv.start_date, lv.end_date, i18n.t(lv.status), lv.reason,
                lv.requested_by or "", lv.decided_by or "",
            ]
            for lv in self._leaves
        ]
        try:
            export_svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _summary_rows_for_export(self) -> tuple[list[str], list[list]]:
        headers = [i18n.t(h) for h in self.SUMMARY_HEADERS]
        rows = [
            [
                r["teacher"].teacher_code, _teacher_name(r["teacher"]),
                r["TOTAL"], r["PRESENT"], r["LATE"], r["ABSENT"],
                r["APPROVED_LEAVE"], r["UNAPPROVED_ABSENCE"], f"{r['RATE_PERCENT']:.1f}%",
            ]
            for r in self._summary_rows
        ]
        return headers, rows

    def export_summary_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "teacher-attendance-summary.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers, rows = self._summary_rows_for_export()
        try:
            export_svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_summary_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export PDF"), "teacher-attendance-summary.pdf", "PDF files (*.pdf)"
        )
        if not path:
            return
        headers, rows = self._summary_rows_for_export()
        start, end = self._date_range()
        try:
            export_svc.export_attendance_pdf(i18n.t("Teacher attendance and leaves"), f"{start} .. {end}", headers, rows, path)
            QMessageBox.information(self, i18n.t("Export PDF"), i18n.t("Exported to {path}").format(path=path))
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_matrix_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "teacher-attendance-matrix.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        days = self._matrix_data.get("days", [])
        headers = [i18n.t("Teacher code"), i18n.t("Teacher"), *days, i18n.t("Total"), i18n.t("Attendance %")]
        rows = [
            [
                r["teacher"].teacher_code, _teacher_name(r["teacher"]),
                *r["codes"], r["TOTAL"], f"{r['RATE_PERCENT']:.1f}%",
            ]
            for r in self._matrix_data.get("rows", [])
        ]
        try:
            export_svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
