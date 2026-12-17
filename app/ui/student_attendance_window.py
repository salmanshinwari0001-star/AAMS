"""PySide6 student attendance window: roll call, records, summary, matrix, leaves and alerts."""
from __future__ import annotations

from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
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

from app import attendance_policy_service as policy_svc
from app import i18n
from app import student_attendance_service as svc

STATUS_LABELS = {
    "PRESENT": "Present",
    "ABSENT": "Absent",
    "LATE": "Late",
    "EXCUSED": "Excused",
    "APPROVED_LEAVE": "Approved leave",
    "UNAPPROVED_ABSENCE": "Unapproved absence",
}
LEAVE_TYPE_LABELS = {
    "ANNUAL": "Annual",
    "SICK": "Sick",
    "EMERGENCY": "Emergency",
    "UNPAID": "Unpaid",
    "OTHER": "Other",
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


class _StudentLeaveDialog(QDialog):
    """Form dialog for submitting a student leave request."""

    def __init__(self, parent, enrollments: list[dict]):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Request leave"))
        self.setMinimumWidth(440)
        form = QFormLayout(self)

        self.enrollment_combo = QComboBox()
        for entry in enrollments:
            st = entry["student"]
            enr = entry["enrollment"]
            label = f"{st.student_code} — {_student_name(st)} ({_enrollment_label(entry['program'], entry['offering'])})"
            self.enrollment_combo.addItem(label, enr.enrollment_id)
        form.addRow(i18n.t("Enrollment"), self.enrollment_combo)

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
            self.enrollment_combo.currentData(),
            self.type_combo.currentData(),
            self.start_edit.date().toString("yyyy-MM-dd"),
            self.end_edit.date().toString("yyyy-MM-dd"),
            self.reason_edit.text().strip(),
        )


class StudentAttendanceWindow(QDialog):
    """Complete student attendance management across 6 tabs."""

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
    LEAVE_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering", "Type",
        "Start date", "End date", "Status", "Reason", "Requested by", "Decided by",
    ]
    ALERT_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering", "Total",
        "Attendance %", "Unapproved absence", "Alert",
    ]
    FINE_HEADERS: ClassVar[list[str]] = [
        "Student code", "Student", "Program / Offering",
        "Unapproved absence", "Late", "Currency", "Estimated fine",
    ]
    TAB_KEYS: ClassVar[tuple[str, ...]] = (
        "Daily roll call",
        "Attendance records",
        "Student summary",
        "Monthly matrix",
        "Student leaves",
        "Alerts and fines preview",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1180, 700)
        self._roster_entries: list[dict] = []
        self._records: list[dict] = []
        self._summary_rows: list[dict] = []
        self._matrix_data: dict = {"days": [], "rows": []}
        self._leaves: list[dict] = []
        self._alerts: list[dict] = []
        self._fine_preview: dict = {"rows": [], "totals_by_currency": {}, "unmatched_days": 0}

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

        self.student_search = QLineEdit()
        self.student_search.textChanged.connect(self.refresh)
        top.addWidget(self.student_search, 1)

        self.include_inactive = QCheckBox()
        self.include_inactive.stateChanged.connect(self.refresh)
        top.addWidget(self.include_inactive)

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
        self.mark_all_absent_button = QPushButton()
        self.mark_all_absent_button.clicked.connect(lambda: self._mark_all_status("ABSENT"))
        roll_bar.addWidget(self.mark_all_absent_button)
        self.mark_all_late_button = QPushButton()
        self.mark_all_late_button.clicked.connect(lambda: self._mark_all_status("LATE"))
        roll_bar.addWidget(self.mark_all_late_button)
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
        self.export_summary_pdf_button = QPushButton()
        self.export_summary_pdf_button.clicked.connect(self.export_summary_pdf)
        sum_bar.addWidget(self.export_summary_button)
        sum_bar.addWidget(self.export_summary_pdf_button)
        sum_bar.addStretch(1)
        sum_layout.addLayout(sum_bar)
        self.summary_table = _table(self.SUMMARY_HEADERS)
        sum_layout.addWidget(self.summary_table, 1)
        self.summary_note = QLabel()
        sum_layout.addWidget(self.summary_note)
        self.tabs.addTab(sum_page, "")

        # Tab 4: Monthly matrix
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
        self.export_matrix_button = QPushButton()
        self.export_matrix_button.clicked.connect(self.export_matrix_csv)
        mat_bar.addWidget(self.matrix_year_label)
        mat_bar.addWidget(self.matrix_year)
        mat_bar.addWidget(self.matrix_month_label)
        mat_bar.addWidget(self.matrix_month)
        mat_bar.addWidget(self.export_matrix_button)
        mat_bar.addStretch(1)
        mat_layout.addLayout(mat_bar)
        self.matrix_table = QTableWidget(0, 0)
        self.matrix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        mat_layout.addWidget(self.matrix_table, 1)
        self.matrix_legend = QLabel()
        mat_layout.addWidget(self.matrix_legend)
        self.tabs.addTab(mat_page, "")

        # Tab 5: Student leaves
        leave_page = QWidget()
        leave_layout = QVBoxLayout(leave_page)
        leave_bar = QHBoxLayout()
        self.leave_status_label = QLabel()
        self.leave_status_filter = QComboBox()
        self.leave_status_filter.addItem("", None)
        for st_code in svc.LEAVE_STATUSES:
            self.leave_status_filter.addItem("", st_code)
        self.leave_status_filter.currentIndexChanged.connect(self._refresh_leaves)
        leave_bar.addWidget(self.leave_status_label)
        leave_bar.addWidget(self.leave_status_filter)
        self.leave_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("Request leave", self.request_leave),
            ("Approve leave", self.approve_leave),
            ("Reject leave", self.reject_leave),
            ("Cancel leave", self.cancel_leave),
            ("Export CSV", self.export_leaves_csv),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            leave_bar.addWidget(btn)
            self.leave_buttons[key] = btn
        leave_bar.addStretch(1)
        leave_layout.addLayout(leave_bar)
        self.leave_table = _table(self.LEAVE_HEADERS)
        leave_layout.addWidget(self.leave_table, 1)
        self.leave_note = QLabel()
        leave_layout.addWidget(self.leave_note)
        self.tabs.addTab(leave_page, "")

        # Tab 6: Alerts & policy fine preview (strictly read-only)
        alert_page = QWidget()
        alert_layout = QVBoxLayout(alert_page)
        alert_bar = QHBoxLayout()
        self.threshold_label = QLabel()
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.0, 100.0)
        self.threshold_spin.setDecimals(1)
        self.threshold_spin.setValue(75.0)
        self.threshold_spin.setSuffix("%")
        self.threshold_spin.valueChanged.connect(self._refresh_alerts_and_fines)
        self.min_unapproved_label = QLabel()
        self.min_unapproved_spin = QSpinBox()
        self.min_unapproved_spin.setRange(0, 365)
        self.min_unapproved_spin.setValue(3)
        self.min_unapproved_spin.valueChanged.connect(self._refresh_alerts_and_fines)
        self.export_alerts_button = QPushButton()
        self.export_alerts_button.clicked.connect(self.export_alerts_csv)
        alert_bar.addWidget(self.threshold_label)
        alert_bar.addWidget(self.threshold_spin)
        alert_bar.addWidget(self.min_unapproved_label)
        alert_bar.addWidget(self.min_unapproved_spin)
        alert_bar.addWidget(self.export_alerts_button)
        alert_bar.addStretch(1)
        alert_layout.addLayout(alert_bar)

        self.alerts_heading = QLabel()
        alert_layout.addWidget(self.alerts_heading)
        self.alerts_table = _table(self.ALERT_HEADERS)
        alert_layout.addWidget(self.alerts_table, 1)

        self.fines_heading = QLabel()
        alert_layout.addWidget(self.fines_heading)
        self.fines_table = _table(self.FINE_HEADERS)
        alert_layout.addWidget(self.fines_table, 1)
        self.fines_note = QLabel()
        self.fines_note.setWordWrap(True)
        alert_layout.addWidget(self.fines_note)
        self.tabs.addTab(alert_page, "")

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
        if self.leave_status_filter.count():
            self.leave_status_filter.setItemText(0, i18n.t("All statuses"))
            for idx in range(1, self.leave_status_filter.count()):
                code = self.leave_status_filter.itemData(idx)
                if code:
                    self.leave_status_filter.setItemText(idx, i18n.t(code))

    def retranslate(self):
        self.setWindowTitle(i18n.t("Student attendance"))
        self.program_label.setText(i18n.t("Program"))
        self.offering_label.setText(i18n.t("Offering"))
        self.student_search.setPlaceholderText(i18n.t("Search code, name, father name…"))
        self.include_inactive.setText(i18n.t("Include inactive"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.roll_date_label.setText(i18n.t("Roll call date"))
        self.mark_all_button.setText(i18n.t("Mark all present"))
        self.mark_all_absent_button.setText(i18n.t("Mark all absent"))
        self.mark_all_late_button.setText(i18n.t("Mark all late"))
        self.save_roll_button.setText(i18n.t("Save roll call"))
        self.status_filter_label.setText(i18n.t("Status"))
        self.export_summary_button.setText(i18n.t("Export CSV"))
        self.export_summary_pdf_button.setText(i18n.t("Export PDF"))
        self.matrix_year_label.setText(i18n.t("Year"))
        self.matrix_month_label.setText(i18n.t("Month"))
        self.export_matrix_button.setText(i18n.t("Export CSV"))
        self.matrix_legend.setText(
            i18n.t("Legend: P = Present, L = Late, A = Absent, AL = Approved leave, UA = Unapproved absence")
        )
        self.leave_status_label.setText(i18n.t("Status"))
        self.leave_note.setText(
            i18n.t("Approving a leave marks uncovered enrollment days as Approved leave automatically.")
        )
        self.threshold_label.setText(i18n.t("Low attendance threshold"))
        self.min_unapproved_label.setText(i18n.t("Min unapproved absences"))
        self.export_alerts_button.setText(i18n.t("Export CSV"))
        self.alerts_heading.setText(i18n.t("Low attendance alerts"))
        self.fines_heading.setText(i18n.t("Policy fine preview (read-only)"))
        for key, button in self.rec_buttons.items():
            button.setText(i18n.t(key))
        for key, button in self.leave_buttons.items():
            button.setText(i18n.t(key))
        for idx, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(idx, i18n.t(key))
        self.roll_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ROLL_HEADERS])
        self.record_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.RECORD_HEADERS])
        self.summary_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.SUMMARY_HEADERS])
        self.leave_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.LEAVE_HEADERS])
        self.alerts_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ALERT_HEADERS])
        self.fines_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.FINE_HEADERS])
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
        self._refresh_matrix()
        self._refresh_leaves()
        self._refresh_alerts_and_fines()

    def _refresh_roster(self, *_):
        day = self.roll_date.date().toString("yyyy-MM-dd")
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        try:
            roster = svc.attendance_roster_for_date(day, offering_id=offering_id, program_id=program_id)
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.roll_status.setText(str(exc))
            return
        query = self.student_search.text().strip().lower()
        if query:
            roster = [
                item for item in roster
                if query in item["student"].student_code.lower()
                or query in _student_name(item["student"]).lower()
            ]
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
        query = self.student_search.text().strip() or None
        inc_inactive = self.include_inactive.isChecked()
        try:
            records = svc.list_student_attendance(
                offering_id=offering_id, program_id=program_id,
                start_date=start, end_date=end, status=status,
                query=query, include_inactive=inc_inactive,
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
        query = self.student_search.text().strip() or None
        inc_inactive = self.include_inactive.isChecked()
        try:
            rows = svc.student_attendance_breakdown(
                offering_id=offering_id, program_id=program_id,
                start_date=start, end_date=end,
                query=query, include_inactive=inc_inactive,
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

    def _refresh_matrix(self, *_):
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        query = self.student_search.text().strip() or None
        try:
            data = svc.student_monthly_matrix(
                self.matrix_year.value(),
                self.matrix_month.value(),
                offering_id=offering_id,
                program_id=program_id,
                query=query,
                include_inactive=self.include_inactive.isChecked(),
            )
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.matrix_legend.setText(str(exc))
            return
        self._matrix_data = data
        days = data["days"]
        headers = [
            i18n.t("Student code"),
            i18n.t("Student"),
            *[d[-2:] for d in days],
            i18n.t("Total"),
            i18n.t("Attendance %"),
        ]
        self.matrix_table.setColumnCount(len(headers))
        self.matrix_table.setHorizontalHeaderLabels(headers)
        rows = data["rows"]
        self.matrix_table.setRowCount(len(rows))
        for r_idx, item in enumerate(rows):
            st = item["student"]
            self.matrix_table.setItem(r_idx, 0, QTableWidgetItem(st.student_code))
            self.matrix_table.setItem(r_idx, 1, QTableWidgetItem(_student_name(st)))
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

    def _refresh_leaves(self, *_):
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        status = self.leave_status_filter.currentData()
        try:
            leaves = svc.list_student_leaves(
                program_id=program_id, offering_id=offering_id, status=status
            )
        except (svc.StudentAttendanceError, SQLAlchemyError) as exc:
            self.leave_note.setText(str(exc))
            return
        query = self.student_search.text().strip().lower()
        if query:
            leaves = [
                item for item in leaves
                if query in item["student"].student_code.lower()
                or query in _student_name(item["student"]).lower()
            ]
        self._leaves = leaves
        self.leave_table.setRowCount(len(leaves))
        for r_idx, item in enumerate(leaves):
            leave = item["leave"]
            student = item["student"]
            values = [
                student.student_code,
                _student_name(student),
                _enrollment_label(item["program"], item["offering"]),
                i18n.t(LEAVE_TYPE_LABELS.get(leave.leave_type, leave.leave_type)),
                leave.start_date,
                leave.end_date,
                i18n.t(leave.status),
                leave.reason,
                leave.requested_by or "",
                leave.decided_by or "",
            ]
            for c_idx, val in enumerate(values):
                cell = QTableWidgetItem(str(val))
                if c_idx == 0:
                    cell.setData(Qt.UserRole, leave.leave_id)
                self.leave_table.setItem(r_idx, c_idx, cell)

    def _refresh_alerts_and_fines(self, *_):
        offering_id = self._selected_id(self.offering_filter)
        program_id = self._selected_id(self.program_filter)
        start, end = self._date_range()
        try:
            alerts = svc.low_attendance_alerts(
                threshold_percent=self.threshold_spin.value(),
                min_unapproved=self.min_unapproved_spin.value(),
                offering_id=offering_id,
                program_id=program_id,
                start_date=start,
                end_date=end,
            )
            fines = policy_svc.calculate_student_fines_preview(
                start_date=start,
                end_date=end,
                program_id=program_id,
                offering_id=offering_id,
            )
        except (svc.StudentAttendanceError, policy_svc.AttendancePolicyError, SQLAlchemyError) as exc:
            self.fines_note.setText(str(exc))
            return
        self._alerts = alerts
        self.alerts_table.setRowCount(len(alerts))
        for r_idx, item in enumerate(alerts):
            student = item["student"]
            reason_text = ", ".join(
                i18n.t("Low rate") if r == "LOW_RATE" else i18n.t("Unapproved limit")
                for r in item["alert_reasons"]
            )
            vals = [
                student.student_code,
                _student_name(student),
                _enrollment_label(item["program"], item["offering"]),
                str(item["TOTAL"]),
                f"{item['RATE_PERCENT']:.1f}%",
                str(item["UNAPPROVED_ABSENCE"]),
                reason_text,
            ]
            for c_idx, val in enumerate(vals):
                self.alerts_table.setItem(r_idx, c_idx, QTableWidgetItem(val))

        self._fine_preview = fines
        self.fines_table.setRowCount(len(fines["rows"]))
        for r_idx, item in enumerate(fines["rows"]):
            vals = [
                item["code"],
                item["name"],
                item["context"],
                str(item["unapproved_absences"]),
                str(item["late_days"]),
                item["currency_code"],
                policy_svc.major_text(item["total_fine_minor"]),
            ]
            for c_idx, val in enumerate(vals):
                self.fines_table.setItem(r_idx, c_idx, QTableWidgetItem(val))
        totals = ", ".join(
            f"{policy_svc.major_text(amt)} {cur}"
            for cur, amt in sorted(fines["totals_by_currency"].items())
        ) or "0.00"
        self.fines_note.setText(
            i18n.t(
                "Read-only preview (never posts fee charges automatically). Total: {totals} — Unmatched days: {unmatched}"
            ).format(totals=totals, unmatched=fines["unmatched_days"])
        )

    def _mark_all_status(self, status_code: str):
        for row_idx in range(self.roll_table.rowCount()):
            combo = self.roll_table.cellWidget(row_idx, 4)
            if isinstance(combo, QComboBox):
                idx = combo.findData(status_code)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def mark_all_present(self):
        self._mark_all_status("PRESENT")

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
            _enrollment_id, _day, status, remarks = dialog.values()
            reason, ok = QInputDialog.getText(
                self, i18n.t("Correction reason"), i18n.t("Reason (required):")
            )
            if not ok:
                return
            try:
                svc.correct_student_attendance(att.attendance_id, status, reason, remarks=remarks)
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

    def _selected_leave_id(self) -> int | None:
        row = self.leave_table.currentRow()
        if row < 0 or row >= len(self._leaves):
            QMessageBox.information(self, i18n.t("Student leaves"), i18n.t("Select a leave request first."))
            return None
        return int(self._leaves[row]["leave"].leave_id)

    def request_leave(self):
        enrollments = svc.list_enrollments(
            offering_id=self._selected_id(self.offering_filter),
            program_id=self._selected_id(self.program_filter),
        )
        if not enrollments:
            QMessageBox.information(
                self, i18n.t("Student leaves"),
                i18n.t("No active student enrollments exist; enroll a student first."),
            )
            return
        dialog = _StudentLeaveDialog(self, enrollments)
        if dialog.exec():
            enrollment_id, leave_type, start, end, reason = dialog.values()
            if enrollment_id is None:
                return
            try:
                svc.request_student_leave(enrollment_id, leave_type, start, end, reason)
                self.refresh()
            except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def approve_leave(self):
        leave_id = self._selected_leave_id()
        if leave_id is None:
            return
        by, ok = QInputDialog.getText(self, i18n.t("Approve leave"), i18n.t("Approved by"))
        if not ok or not by.strip():
            return
        note, _ = QInputDialog.getText(self, i18n.t("Approve leave"), i18n.t("Reason"))
        try:
            filled = svc.decide_student_leave(leave_id, "APPROVED", by.strip(), note)
            QMessageBox.information(
                self, i18n.t("Approve leave"),
                i18n.t("Leave approved. Filled {count} attendance day(s).").format(count=filled),
            )
            self.refresh()
        except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def reject_leave(self):
        leave_id = self._selected_leave_id()
        if leave_id is None:
            return
        by, ok = QInputDialog.getText(self, i18n.t("Reject leave"), i18n.t("Approved by"))
        if not ok or not by.strip():
            return
        note, _ = QInputDialog.getText(self, i18n.t("Reject leave"), i18n.t("Reason"))
        try:
            svc.decide_student_leave(leave_id, "REJECTED", by.strip(), note)
            self.refresh()
        except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def cancel_leave(self):
        leave_id = self._selected_leave_id()
        if leave_id is None:
            return
        try:
            svc.cancel_student_leave(leave_id)
            self.refresh()
        except (svc.StudentAttendanceError, SQLAlchemyError, ValueError) as exc:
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
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _summary_export_rows(self) -> tuple[list[str], list[list]]:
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
        return headers, rows

    def export_summary_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-attendance-summary.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers, rows = self._summary_export_rows()
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_summary_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export PDF"), "student-attendance-summary.pdf", "PDF files (*.pdf)"
        )
        if not path:
            return
        headers, rows = self._summary_export_rows()
        start, end = self._date_range()
        try:
            svc.export_attendance_pdf(i18n.t("Student attendance"), f"{start} .. {end}", headers, rows, path)
            QMessageBox.information(self, i18n.t("Export PDF"), i18n.t("Exported to {path}").format(path=path))
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_matrix_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-attendance-matrix.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        days = self._matrix_data.get("days", [])
        headers = [i18n.t("Student code"), i18n.t("Student"), *days, i18n.t("Total"), i18n.t("Attendance %")]
        rows = [
            [
                item["student"].student_code,
                _student_name(item["student"]),
                *item["codes"],
                item["TOTAL"],
                f"{item['RATE_PERCENT']:.1f}%",
            ]
            for item in self._matrix_data.get("rows", [])
        ]
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_leaves_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-leaves.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers = [i18n.t(h) for h in self.LEAVE_HEADERS]
        rows = [
            [
                item["student"].student_code,
                _student_name(item["student"]),
                _enrollment_label(item["program"], item["offering"]),
                i18n.t(LEAVE_TYPE_LABELS.get(item["leave"].leave_type, item["leave"].leave_type)),
                item["leave"].start_date,
                item["leave"].end_date,
                i18n.t(item["leave"].status),
                item["leave"].reason,
                item["leave"].requested_by or "",
                item["leave"].decided_by or "",
            ]
            for item in self._leaves
        ]
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_alerts_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "student-attendance-alerts.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        headers = [i18n.t(h) for h in self.ALERT_HEADERS]
        rows = [
            [
                item["student"].student_code,
                _student_name(item["student"]),
                _enrollment_label(item["program"], item["offering"]),
                item["TOTAL"],
                f"{item['RATE_PERCENT']:.1f}%",
                item["UNAPPROVED_ABSENCE"],
                ", ".join(item["alert_reasons"]),
            ]
            for item in self._alerts
        ]
        try:
            svc.export_attendance_csv(headers, rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
