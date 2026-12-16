"""PySide6 student attendance window: daily roll call, history and summaries."""
from __future__ import annotations

from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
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

from app import i18n
from app import student_attendance_service as svc

STATUS_LABELS = {
    "PRESENT": "Present",
    "ABSENT": "Absent",
    "LATE": "Late",
    "APPROVED_LEAVE": "Approved leave",
    "UNAPPROVED_ABSENCE": "Unapproved absence",
}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _student_name(student) -> str:
    return " ".join(part for part in (student.first_name, student.last_name or "") if part)


def _enrollment_label(program, offering) -> str:
    if offering is not None:
        return f"{program.program_name} / {offering.class_code}"
    return program.program_name


class _StudentAttendanceDialog(QDialog):
    """Form dialog for recording or editing a single student attendance row."""

    def __init__(self, parent, enrollments: list[dict], *, current_enrollment_id: int | None = None,
                 current_date: str | None = None, current_status: str = "PRESENT",
                 current_remarks: str = "", lock_key: bool = False):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Record student attendance"))
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.enrollment_combo = QComboBox()
        for entry in enrollments:
            st = entry["student"]
            enr = entry["enrollment"]
            label = f"{st.student_code} — {_student_name(st)} ({_enrollment_label(entry['program'], entry['offering'])})"
            self.enrollment_combo.addItem(label, enr.enrollment_id)
        if current_enrollment_id is not None:
            idx = self.enrollment_combo.findData(current_enrollment_id)
            if idx >= 0:
                self.enrollment_combo.setCurrentIndex(idx)
        self.enrollment_combo.setEnabled(not lock_key)
        form.addRow(i18n.t("Enrollment"), self.enrollment_combo)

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
            self.enrollment_combo.currentData(),
            self.date_edit.date().toString("yyyy-MM-dd"),
            self.status_combo.currentData(),
            self.remarks_edit.text().strip(),
        )


class StudentAttendanceWindow(QDialog):
    """Student attendance management: daily roll call, records and summaries."""

    ROLL_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering", "Recorded", "Status", "Remarks",
    ]
    RECORD_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering", "Date", "Status", "Remarks",
    ]
    SUMMARY_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering", "Total",
        "Present", "Late", "Absent", "Approved leave", "Unapproved absence", "Attendance %",
    ]
    TAB_KEYS: ClassVar[tuple[str, ...]] = (
        "Daily roll call", "Attendance records", "Student summary",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1080, 650)
        self._roster_entries: list[dict] = []
        self._records: list[dict] = []
        self._summary_rows: list[dict] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()

        self.program_label = QLabel()
        self.program_filter = QComboBox()
        self.program_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.program_label)
        top.addWidget(self.program_filter, 1)

        self.offering_label = QLabel()
        self.offering_filter = QComboBox()
        self.offering_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.offering_label)
        top.addWidget(self.offering_filter, 1)

        self.start_label = QLabel()
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.start_date.dateChanged.connect(self.refresh)
        top.addWidget(self.start_label)
        top.addWidget(self.start_date)

        self.end_label = QLabel()
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(QDate.currentDate())
        self.end_date.dateChanged.connect(self.refresh)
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
        self.mark_all_button = QPushButton()
        self.mark_all_button.clicked.connect(self.mark_all_present)
        roll_bar.addWidget(self.mark_all_button)
        self.save_roll_button = QPushButton()
        self.save_roll_button.clicked.connect(self.save_roll_call)
        roll_bar.addWidget(self.save_roll_button)
        roll_bar.addStretch(1)
        roll_layout.addLayout(roll_bar)
        self.roll_table = _table(self.ROLL_HEADERS)
        roll_layout.addWidget(self.roll_table, 1)
        self.roll_status = QLabel()
        roll_layout.addWidget(self.roll_status)
        self.tabs.addTab(roll_page, "")

        # Tab 2: Records
        rec_page = QWidget()
        rec_layout = QVBoxLayout(rec_page)
        rec_bar = QHBoxLayout()
        self.status_filter_label = QLabel()
        self.status_filter = QComboBox()
        self.status_filter.addItem("", None)
        for code in STATUS_LABELS:
            self.status_filter.addItem("", code)
        self.status_filter.currentIndexChanged.connect(self._refresh_records)
        rec_bar.addWidget(self.status_filter_label)
        rec_bar.addWidget(self.status_filter)

        self.rec_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("Record attendance", self.record_single),
            ("Edit selected", self.edit_selected),
            ("Delete selected", self.delete_selected),
            ("Export CSV", self.export_records_csv),
            ("Refresh", self.refresh),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            rec_bar.addWidget(btn)
            self.rec_buttons[key] = btn
        rec_bar.addStretch(1)
        rec_layout.addLayout(rec_bar)
        self.record_table = _table(self.RECORD_HEADERS)
        rec_layout.addWidget(self.record_table, 1)
        self.record_summary = QLabel()
        rec_layout.addWidget(self.record_summary)
        self.tabs.addTab(rec_page, "")

        # Tab 3: Student summary
        sum_page = QWidget()
        sum_layout = QVBoxLayout(sum_page)
        sum_bar = QHBoxLayout()
        self.export_summary_button = QPushButton()
        self.export_summary_button.clicked.connect(self.export_summary_csv)
        sum_bar.addWidget(self.export_summary_button)
        sum_bar.addStretch(1)
        sum_layout.addLayout(sum_bar)
        self.summary_table = _table(self.SUMMARY_HEADERS)
        sum_layout.addWidget(self.summary_table, 1)
        self.summary_note = QLabel()
        sum_layout.addWidget(self.summary_note)
        self.tabs.addTab(sum_page, "")

        self._load_filters()
        self.retranslate()

    def _load_filters(self):
        catalog = svc.list_programs_and_offerings()
        current_program = self._selected_id(self.program_filter)
        current_offering = self._selected_id(self.offering_filter)

        self.program_filter.blockSignals(True)
        self.program_filter.clear()
        self.program_filter.addItem("", (None, None))
        for program in catalog["programs"]:
            self.program_filter.addItem(program.program_name, (program.program_id, program.program_name))
        self._restore_filter(self.program_filter, current_program)
        self.program_filter.blockSignals(False)

        self.offering_filter.blockSignals(True)
        self.offering_filter.clear()
        self.offering_filter.addItem("", (None, None))
        for offering in catalog["offerings"]:
            label = f"{offering.class_code} — {offering.section_name or ''}".strip(" —")
            self.offering_filter.addItem(label, (offering.class_id, label))
        self._restore_filter(self.offering_filter, current_offering)
        self.offering_filter.blockSignals(False)
        self._update_filter_texts()

    @staticmethod
    def _restore_filter(combo: QComboBox, target_id: int | None):
        if target_id is None:
            return
        for idx in range(combo.count()):
            data = combo.itemData(idx)
            if data and data[0] == target_id:
                combo.setCurrentIndex(idx)
                return

    @staticmethod
    def _selected_id(combo: QComboBox) -> int | None:
        data = combo.currentData()
        return data[0] if data else None

    def _update_filter_texts(self):
        if self.program_filter.count():
            self.program_filter.setItemText(0, i18n.t("All programs"))
            for idx in range(1, self.program_filter.count()):
                data = self.program_filter.itemData(idx)
                if data and data[1]:
                    self.program_filter.setItemText(idx, data[1])
        if self.offering_filter.count():
            self.offering_filter.setItemText(0, i18n.t("All offerings"))
            for idx in range(1, self.offering_filter.count()):
                data = self.offering_filter.itemData(idx)
                if data and data[1]:
                    self.offering_filter.setItemText(idx, data[1])
        if self.status_filter.count():
            self.status_filter.setItemText(0, i18n.t("All statuses"))
            for idx in range(1, self.status_filter.count()):
                code = self.status_filter.itemData(idx)
                if code:
                    self.status_filter.setItemText(idx, i18n.t(STATUS_LABELS.get(code, code)))

    def retranslate(self):
        self.setWindowTitle(i18n.t("Student attendance"))
        self.program_label.setText(i18n.t("Program"))
        self.offering_label.setText(i18n.t("Offering"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.roll_date_label.setText(i18n.t("Roll call date"))
        self.mark_all_button.setText(i18n.t("Mark all present"))
        self.save_roll_button.setText(i18n.t("Save roll call"))
        self.status_filter_label.setText(i18n.t("Status"))
        self.export_summary_button.setText(i18n.t("Export CSV"))
        for key, button in self.rec_buttons.items():
            button.setText(i18n.t(key))
        for idx, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(idx, i18n.t(key))
        self.roll_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ROLL_HEADERS])
        self.record_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.RECORD_HEADERS])
        self.summary_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.SUMMARY_HEADERS])
        self._update_filter_texts()
        self.refresh()

    def _date_range(self) -> tuple[str, str]:
        return (
            self.start_date.date().toString("yyyy-MM-dd"),
            self.end_date.date().toString("yyyy-MM-dd"),
        )

    def refresh(self, *_):
        self._refresh_roster()
        self._refresh_records()
        self._refresh_summary()

    def _refresh_roster(self, *_):
        day = self.roll_date.date().toString("yyyy-MM-dd")
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        try:
            roster = svc.attendance_roster_for_date(day, offering_id=offering_id, program_id=program_id)
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.roll_status.setText(str(exc))
            return
        self._roster_entries = roster
        self.roll_table.setRowCount(len(roster))
        recorded_count = 0
        for row_idx, item in enumerate(roster):
            student = item["student"]
            enr = item["enrollment"]
            recorded = item["attendance"] is not None
            if recorded:
                recorded_count += 1
            code_item = QTableWidgetItem(student.student_code)
            code_item.setData(Qt.UserRole, enr.enrollment_id)
            self.roll_table.setItem(row_idx, 0, code_item)
            self.roll_table.setItem(row_idx, 1, QTableWidgetItem(_student_name(student)))
            self.roll_table.setItem(
                row_idx, 2, QTableWidgetItem(_enrollment_label(item["program"], item["offering"]))
            )
            self.roll_table.setItem(
                row_idx, 3, QTableWidgetItem(i18n.t("Yes") if recorded else i18n.t("Not recorded"))
            )
            combo = QComboBox()
            for status_code, label_key in STATUS_LABELS.items():
                combo.addItem(i18n.t(label_key), status_code)
            target = item["status"] or "PRESENT"
            combo_idx = combo.findData(target)
            if combo_idx >= 0:
                combo.setCurrentIndex(combo_idx)
            self.roll_table.setCellWidget(row_idx, 4, combo)
            remark_edit = QLineEdit(item["remarks"])
            self.roll_table.setCellWidget(row_idx, 5, remark_edit)
        self.roll_status.setText(
            i18n.t("Enrolled students: {total} — Already recorded: {recorded}").format(
                total=len(roster), recorded=recorded_count
            )
        )

    def _refresh_records(self, *_):
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        start, end = self._date_range()
        status = self.status_filter.currentData()
        try:
            records = svc.list_student_attendance(
                offering_id=offering_id, program_id=program_id,
                start_date=start, end_date=end, status=status,
            )
            summary = svc.student_attendance_summary(
                offering_id=offering_id, program_id=program_id,
                start_date=start, end_date=end,
            )
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.record_summary.setText(str(exc))
            return
        self._records = records
        self.record_table.setRowCount(len(records))
        for row_idx, item in enumerate(records):
            att = item["attendance"]
            student = item["student"]
            code_item = QTableWidgetItem(student.student_code)
            code_item.setData(Qt.UserRole, att.attendance_id)
            self.record_table.setItem(row_idx, 0, code_item)
            self.record_table.setItem(row_idx, 1, QTableWidgetItem(_student_name(student)))
            self.record_table.setItem(
                row_idx, 2, QTableWidgetItem(_enrollment_label(item["program"], item["offering"]))
            )
            self.record_table.setItem(row_idx, 3, QTableWidgetItem(att.attendance_date))
            self.record_table.setItem(
                row_idx, 4, QTableWidgetItem(i18n.t(STATUS_LABELS.get(att.status, att.status)))
            )
            self.record_table.setItem(row_idx, 5, QTableWidgetItem(att.remarks or ""))
        self.record_summary.setText(
            i18n.t(
                "Total records: {total} — Present: {present}, Absent: {absent}, Late: {late}, "
                "Approved leave: {leave}, Unapproved absence: {unapproved} — Rate: {rate}%"
            ).format(
                total=summary["TOTAL"],
                present=summary["PRESENT"],
                absent=summary["ABSENT"],
                late=summary["LATE"],
                leave=summary["APPROVED_LEAVE"],
                unapproved=summary["UNAPPROVED_ABSENCE"],
                rate=summary["RATE_PERCENT"],
            )
        )

    def _refresh_summary(self, *_):
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        start, end = self._date_range()
        try:
            rows = svc.student_attendance_breakdown(
                offering_id=offering_id, program_id=program_id,
                start_date=start, end_date=end,
            )
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.summary_note.setText(str(exc))
            return
        self._summary_rows = rows
        self.summary_table.setRowCount(len(rows))
        for row_idx, item in enumerate(rows):
            student = item["student"]
            values = [
                student.student_code,
                _student_name(student),
                _enrollment_label(item["program"], item["offering"]),
                str(item["TOTAL"]),
                str(item["PRESENT"]),
                str(item["LATE"]),
                str(item["ABSENT"]),
                str(item["APPROVED_LEAVE"]),
                str(item["UNAPPROVED_ABSENCE"]),
                f"{item['RATE_PERCENT']:.1f}%",
            ]
            for col, value in enumerate(values):
                self.summary_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.summary_note.setText(
            i18n.t("Attendance % is calculated as (Present + Late) / Total recorded days.")
        )

    def mark_all_present(self):
        for row_idx in range(self.roll_table.rowCount()):
            combo = self.roll_table.cellWidget(row_idx, 4)
            if isinstance(combo, QComboBox):
                idx = combo.findData("PRESENT")
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def save_roll_call(self):
        if not self._roster_entries:
            QMessageBox.information(
                self, i18n.t("Daily roll call"),
                i18n.t("No active student enrollments match the selected date and filters."),
            )
            return
        entries = []
        for row_idx in range(self.roll_table.rowCount()):
            enrollment_id = self.roll_table.item(row_idx, 0).data(Qt.UserRole)
            combo = self.roll_table.cellWidget(row_idx, 4)
            remark_edit = self.roll_table.cellWidget(row_idx, 5)
            entries.append({
                "enrollment_id": enrollment_id,
                "status": combo.currentData() if isinstance(combo, QComboBox) else "PRESENT",
                "remarks": remark_edit.text().strip() if isinstance(remark_edit, QLineEdit) else "",
            })
        day = self.roll_date.date().toString("yyyy-MM-dd")
        try:
            count = svc.record_bulk_attendance(entries, day)
            QMessageBox.information(
                self, i18n.t("Daily roll call"),
                i18n.t("Saved attendance for {count} student(s).").format(count=count),
            )
            self.refresh()
        except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def record_single(self):
        enrollments = svc.list_enrollments(
            offering_id=self._selected_id(self.offering_filter),
            program_id=self._selected_id(self.program_filter),
        )
        if not enrollments:
            QMessageBox.information(
                self, i18n.t("Student attendance"),
                i18n.t("No active student enrollments exist; enroll a student first."),
            )
            return
        dialog = _StudentAttendanceDialog(self, enrollments)
        if dialog.exec():
            enrollment_id, day, status, remarks = dialog.values()
            if enrollment_id is None:
                return
            try:
                svc.record_student_attendance(enrollment_id, day, status, remarks=remarks)
                self.refresh()
            except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _selected_record(self) -> dict | None:
        row = self.record_table.currentRow()
        if row < 0 or row >= len(self._records):
            QMessageBox.information(
                self, i18n.t("Attendance records"),
                i18n.t("Select an attendance record first."),
            )
            return None
        return self._records[row]

    def edit_selected(self):
        item = self._selected_record()
        if item is None:
            return
        att = item["attendance"]
        dialog = _StudentAttendanceDialog(
            self, [item],
            current_enrollment_id=att.enrollment_id,
            current_date=att.attendance_date,
            current_status=att.status,
            current_remarks=att.remarks or "",
            lock_key=True,
        )
        if dialog.exec():
            enrollment_id, day, status, remarks = dialog.values()
            try:
                svc.record_student_attendance(enrollment_id, day, status, remarks=remarks)
                self.refresh()
            except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def delete_selected(self):
        item = self._selected_record()
        if item is None:
            return
        att = item["attendance"]
        question = i18n.t("Delete attendance record for {date}?").format(date=att.attendance_date)
        if QMessageBox.question(self, i18n.t("Delete selected"), question) != QMessageBox.Yes:
            return
        try:
            svc.delete_student_attendance(att.attendance_id)
            self.refresh()
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_records_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-attendance.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers = [i18n.t(h) for h in self.RECORD_HEADERS]
        rows = [
            [
                item["student"].student_code,
                _student_name(item["student"]),
                _enrollment_label(item["program"], item["offering"]),
                item["attendance"].attendance_date,
                i18n.t(STATUS_LABELS.get(item["attendance"].status, item["attendance"].status)),
                item["attendance"].remarks or "",
            ]
            for item in self._records
        ]
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(
                self, i18n.t("Export CSV"),
                i18n.t("Exported to {path}").format(path=path),
            )
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_summary_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-attendance-summary.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers = [i18n.t(h) for h in self.SUMMARY_HEADERS]
        rows = [
            [
                item["student"].student_code,
                _student_name(item["student"]),
                _enrollment_label(item["program"], item["offering"]),
                item["TOTAL"],
                item["PRESENT"],
                item["LATE"],
                item["ABSENT"],
                item["APPROVED_LEAVE"],
                item["UNAPPROVED_ABSENCE"],
                f"{item['RATE_PERCENT']:.1f}%",
            ]
            for item in self._summary_rows
        ]
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(
                self, i18n.t("Export CSV"),
                i18n.t("Exported to {path}").format(path=path),
            )
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
