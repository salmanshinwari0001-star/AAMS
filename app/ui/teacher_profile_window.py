"""PySide6 teacher profile window: personal, professional, financial, academic,
attendance and history — every tab is read from the database via services."""
from typing import ClassVar

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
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
from app import payroll_service as payroll
from app import teacher_service as svc

DOCUMENT_TYPE_LABELS = {
    "NATIONAL_ID": "National ID", "EDUCATION": "Education", "CONTRACT": "Contract",
    "CERTIFICATE": "Certificate", "RESUME": "Resume", "OTHER": "Other",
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


def _fill(table: QTableWidget, rows: list[list[str]], ids: list[int] | None = None) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            if column_index == 0 and ids is not None and row_index < len(ids):
                item.setData(Qt.UserRole, ids[row_index])
            table.setItem(row_index, column_index, item)


class TeacherProfileWindow(QDialog):
    TABS: ClassVar[tuple[tuple[str, tuple[str, ...]], ...]] = (
        ("Profile", ("Field", "Value")),
        ("Commission rates", ("Commission %", "Effective from", "Effective to", "Reason", "Created by", "Created at")),
        ("Qualifications", ("Title", "Institution", "Field", "Level", "Years", "Grade", "Certificate no")),
        ("Documents", ("Title", "Type", "Original file", "Size (KB)", "Uploaded at")),
        ("Attendance", ("Date", "Status", "Remarks")),
        ("Leaves", ("Type", "Start date", "End date", "Status", "Reason", "Decided by")),
        ("Course assignments", ("Offering", "Section", "Valid from", "Valid to", "Commission %", "Source", "Status")),
        ("Schedule", ("Weekday", "Start", "End", "Offering", "Course", "Room", "Valid from", "Valid to")),
        ("Salary history", ("Period", "Gross commission (AFN)", "Adjustments (AFN)", "Net salary (AFN)", "Status")),
    )
    WEEKDAYS: ClassVar[tuple[str, ...]] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

    def __init__(self, parent=None, teacher_id: int | None = None):
        super().__init__(parent)
        self.resize(980, 640)
        self.teacher_id = teacher_id
        self._reveal_national_id = False
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.photo_label = QLabel()
        self.photo_label.setFixedSize(48, 48)
        top.addWidget(self.photo_label)
        self.teacher_label = QLabel()
        top.addWidget(self.teacher_label, 1)
        self.toggle_id_button = QPushButton()
        self.toggle_id_button.clicked.connect(self._toggle_national_id)
        top.addWidget(self.toggle_id_button)
        self.select_button = QPushButton()
        self.select_button.clicked.connect(self.choose_teacher)
        top.addWidget(self.select_button)
        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self.refresh)
        top.addWidget(self.refresh_button)
        root.addLayout(top)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.profile_labels = {}
        profile_page = QWidget()
        self.profile_form = QFormLayout(profile_page)
        self.tabs.addTab(profile_page, "")
        self.tables = []
        for _title, headers in self.TABS[1:]:
            table = _table([i18n.t(h) for h in headers])
            self.tables.append(table)
            self.tabs.addTab(table, "")
        self.rate_table, self.qual_table, self.doc_table, self.att_table, self.leave_table, \
            self.assign_table, self.schedule_table, self.salary_table = self.tables

        actions = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (
            ("Add qualification", self.add_qualification),
            ("Delete qualification", self.delete_qualification),
            ("Upload document", self.upload_document),
            ("Open document", self.open_document),
            ("Delete document", self.delete_document),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            actions.addWidget(button)
            self.action_buttons[label] = button
        actions.addStretch(1)
        root.addLayout(actions)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher profile"))
        self.select_button.setText(i18n.t("Choose teacher"))
        self.refresh_button.setText(i18n.t("Refresh"))
        self.toggle_id_button.setText(i18n.t("Hide ID") if self._reveal_national_id else i18n.t("Show ID"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.tabs.setTabText(0, i18n.t("Profile"))
        for index, (title, headers) in enumerate(self.TABS[1:], start=1):
            self.tabs.setTabText(index, i18n.t(title))
            self.tabs.widget(index).setHorizontalHeaderLabels([i18n.t(h) for h in headers])
        self.refresh()

    def _toggle_national_id(self):
        self._reveal_national_id = not self._reveal_national_id
        self.toggle_id_button.setText(i18n.t("Hide ID") if self._reveal_national_id else i18n.t("Show ID"))
        self.refresh()

    def choose_teacher(self):
        teachers = svc.list_teachers(include_inactive=True)
        if not teachers:
            QMessageBox.information(self, i18n.t("Teacher profile"), i18n.t("No teacher records exist; register one first."))
            return
        options = [f"{t.teacher_id}: {t.teacher_code} — {t.first_name} {t.last_name or ''}".strip() for t in teachers]
        value, ok = QInputDialog.getItem(self, i18n.t("Choose teacher"), i18n.t("Teacher"), options, 0, False)
        if ok and value:
            self.teacher_id = int(value.split(":", 1)[0])
            self.refresh()

    def refresh(self):
        if self.teacher_id is None:
            self.teacher_label.setText(i18n.t("Choose a teacher to view the profile."))
            for table in self.tables:
                table.setRowCount(0)
            return
        try:
            profile = svc.teacher_profile(self.teacher_id)
        except (svc.TeacherError, SQLAlchemyError) as exc:
            self.teacher_label.setText(str(exc))
            return
        teacher = profile["teacher"]
        photo = svc.teacher_photo_path(self.teacher_id)
        if photo is not None:
            pix = QPixmap(str(photo))
            if not pix.isNull():
                self.photo_label.setPixmap(pix.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                self.photo_label.clear()
        else:
            self.photo_label.clear()
        salary_rows = []
        try:
            periods = {p.period_id: f"{p.period_start} .. {p.period_end}" for p in payroll.list_periods()}
            salaries = payroll.list_salaries(teacher_id=self.teacher_id)
            for salary in salaries:
                salary_rows.append([
                    periods.get(salary.period_id, f"#{salary.period_id}"),
                    f"{salary.gross_commission_minor / 100:,.2f}",
                    f"{salary.adjustment_minor / 100:,.2f}", f"{salary.net_salary_minor / 100:,.2f}",
                    i18n.t(salary.status),
                ])
        except SQLAlchemyError:
            pass
        nid_value = (teacher.national_id or "") if self._reveal_national_id else svc.mask_national_id(teacher.national_id)
        personal = [
            ("Code", teacher.teacher_code),
            ("Name", " ".join(p for p in (teacher.first_name, teacher.last_name) if p)),
            ("Father name", teacher.father_name or ""),
            ("Gender", i18n.t(teacher.gender) if teacher.gender else ""),
            ("Date of birth", teacher.date_of_birth or ""),
            ("Phone", teacher.phone or ""),
            ("Email", teacher.email or ""),
            ("National ID", nid_value),
            ("Salary type", i18n.t((getattr(teacher, "salary_type", None) or "COMMISSION").title())),
            ("Province", teacher.province or ""),
            ("District", teacher.district or ""),
            ("Address", teacher.address or ""),
            ("Specialty", teacher.specialty or ""),
            ("Education level", teacher.education_level or ""),
            ("Employment type", i18n.t(teacher.employment_type) if teacher.employment_type else ""),
            ("Joining date", teacher.joining_date),
            ("Status", i18n.t(teacher.status)),
            ("Emergency contact", teacher.emergency_contact_name or ""),
            ("Emergency phone", teacher.emergency_contact_phone or ""),
            ("Notes", teacher.notes or ""),
            ("Current commission %", svc.percent_text(profile["current_commission_bps"]) if profile["current_commission_bps"] is not None else ""),
            ("Qualifications count", str(len(profile["qualifications"]))),
            ("Documents count", str(len(profile["documents"]))),
            ("Attendance records", str(len(profile["attendance"]))),
            ("Leave requests", str(len(profile["leaves"]))),
        ]
        self.teacher_label.setText(f"{teacher.teacher_code} — {teacher.first_name} {teacher.last_name or ''}".strip())
        while self.profile_form.rowCount():
            self.profile_form.removeRow(0)
        for key, value in personal:
            self.profile_form.addRow(i18n.t(key), QLabel(str(value) if value is not None else ""))
        _fill(self.rate_table, [
            [svc.percent_text(r.commission_basis_points), r.effective_from, r.effective_to or "",
             r.reason or "", r.created_by, r.created_at[:19]]
            for r in profile["commission_rates"]
        ])
        _fill(self.qual_table, [
            [q.title, q.institution or "", q.field_of_study or "", q.level or "",
             f"{q.start_year or ''}–{q.end_year or ''}".strip("–"), q.grade or "", q.certificate_no or ""]
            for q in profile["qualifications"]
        ], [q.qualification_id for q in profile["qualifications"]])
        _fill(self.doc_table, [
            [d.title, i18n.t(DOCUMENT_TYPE_LABELS.get(d.document_type, d.document_type)),
             d.original_name or "", f"{(d.size_bytes or 0) / 1024:.1f}", d.uploaded_at[:19]]
            for d in profile["documents"]
        ], [d.document_id for d in profile["documents"]])
        _fill(self.att_table, [
            [a.attendance_date, a.status, a.remarks or ""] for a in profile["attendance"]
        ])
        _fill(self.leave_table, [
            [i18n.t(LEAVE_TYPE_LABELS.get(l.leave_type, l.leave_type)), l.start_date, l.end_date,
             i18n.t(l.status), l.reason, l.decided_by or ""]
            for l in profile["leaves"]
        ])
        _fill(self.assign_table, [
            [item["offering"].class_code, item["offering"].section_name or item["offering"].batch_name or "",
             item["assignment"].valid_from, item["assignment"].valid_to or "",
             svc.percent_text(item["effective_bps"]) if item["effective_bps"] is not None else "",
             i18n.t("Default") if item["uses_default_rate"] else i18n.t("Override"),
             item["assignment"].status]
            for item in profile["assignments"]
        ])
        try:
            schedule_entries = svc.teacher_schedule(self.teacher_id)
        except (svc.TeacherError, SQLAlchemyError):
            schedule_entries = []
        _fill(self.schedule_table, [
            [i18n.t(self.WEEKDAYS[e["weekday"]]) if 0 <= e["weekday"] < 7 else str(e["weekday"]),
             e["start_time"], e["end_time"], e["class_code"],
             f"{e['course_code']} — {e['course_name']}", e["room_name"],
             e["valid_from"], e["valid_to"]]
            for e in schedule_entries
        ])
        _fill(self.salary_table, salary_rows)

    def _require_teacher(self):
        if self.teacher_id is None:
            QMessageBox.information(self, i18n.t("Teacher profile"), i18n.t("Choose a teacher first."))
            return False
        return True

    def add_qualification(self):
        if not self._require_teacher():
            return
        title, ok = QInputDialog.getText(self, i18n.t("Add qualification"), i18n.t("Title"))
        if not ok or not title.strip():
            return
        institution, _ = QInputDialog.getText(self, i18n.t("Add qualification"), i18n.t("Institution"))
        level, _ = QInputDialog.getText(self, i18n.t("Add qualification"), i18n.t("Level"))
        years, _ = QInputDialog.getText(self, i18n.t("Add qualification"), i18n.t("Years (e.g. 2018-2022)"))
        start_year = end_year = None
        if years.strip():
            parts = years.replace("–", "-").split("-")
            try:
                start_year = int(parts[0]) if parts[0].strip() else None
                end_year = int(parts[1]) if len(parts) > 1 and parts[1].strip() else None
            except ValueError:
                QMessageBox.warning(self, i18n.t("Check the form"), i18n.t("Years must look like 2018-2022."))
                return
        try:
            svc.add_qualification(self.teacher_id, title, institution=institution, level=level,
                                  start_year=start_year, end_year=end_year)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot save"), str(exc))

    def delete_qualification(self):
        if not self._require_teacher():
            return
        row = self.qual_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Qualifications"), i18n.t("Select a row first."))
            return
        qualification_id = self.qual_table.item(row, 0).data(Qt.UserRole)
        if QMessageBox.question(self, i18n.t("Delete qualification"), i18n.t("Delete this qualification?")) != QMessageBox.Yes:
            return
        try:
            svc.delete_qualification(qualification_id)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def upload_document(self):
        if not self._require_teacher():
            return
        path, _ = QFileDialog.getOpenFileName(self, i18n.t("Choose document"), "")
        if not path:
            return
        types = list(DOCUMENT_TYPE_LABELS)
        labels = [i18n.t(DOCUMENT_TYPE_LABELS[t]) for t in types]
        choice, ok = QInputDialog.getItem(self, i18n.t("Upload document"), i18n.t("Document type"), labels, 0, False)
        if not ok:
            return
        document_type = types[labels.index(choice)]
        title, ok = QInputDialog.getText(self, i18n.t("Upload document"), i18n.t("Title"))
        if not ok or not title.strip():
            return
        try:
            svc.add_document(self.teacher_id, path, document_type, title)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot save"), str(exc))

    def open_document(self):
        if not self._require_teacher():
            return
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Documents"), i18n.t("Select a row first."))
            return
        document_id = self.doc_table.item(row, 0).data(Qt.UserRole)
        try:
            path = svc.document_path(document_id)
        except (svc.TeacherError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, i18n.t("Documents"), str(path))

    def delete_document(self):
        if not self._require_teacher():
            return
        row = self.doc_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Documents"), i18n.t("Select a row first."))
            return
        document_id = self.doc_table.item(row, 0).data(Qt.UserRole)
        if QMessageBox.question(self, i18n.t("Delete document"), i18n.t("Delete this document?")) != QMessageBox.Yes:
            return
        try:
            svc.delete_document(document_id)
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
