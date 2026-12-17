"""PySide6 teacher registration window: list, register, edit, activate/deactivate."""
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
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
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from sqlalchemy.exc import SQLAlchemyError

from app import i18n
from app import teacher_service as svc

EMPLOYMENT_TYPES = {"FULL_TIME": "Full time", "PART_TIME": "Part time",
                    "CONTRACT": "Contract", "VOLUNTEER": "Volunteer"}
SALARY_TYPES = {"COMMISSION": "Commission", "FIXED": "Fixed", "HYBRID": "Hybrid"}
GENDERS = ("Male", "Female", "Other")


class TeacherForm(QDialog):
    """Registration / edit form for one teacher (writes go through teacher_service)."""

    def __init__(self, parent=None, record=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Teacher details"))
        self.setMinimumWidth(480)
        self.record = record
        form = QFormLayout(self)

        self.first_name = QLineEdit()
        self.last_name = QLineEdit()
        self.father_name = QLineEdit()
        self.phone = QLineEdit()
        self.email = QLineEdit()
        self.specialty = QLineEdit()
        self.national_id = QLineEdit()
        self.province = QLineEdit()
        self.district = QLineEdit()
        self.education_level = QLineEdit()
        self.emergency_name = QLineEdit()
        self.emergency_phone = QLineEdit()
        self.address = QPlainTextEdit()
        self.address.setFixedHeight(56)
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(56)

        self.gender = QComboBox()
        self.gender.addItem("", "")
        for value in GENDERS:
            self.gender.addItem(i18n.t(value), value)
        self.employment_type = QComboBox()
        self.employment_type.addItem("", "")
        for value, label in EMPLOYMENT_TYPES.items():
            self.employment_type.addItem(i18n.t(label), value)
        self.salary_type = QComboBox()
        for value, label in SALARY_TYPES.items():
            self.salary_type.addItem(i18n.t(label), value)
        self.photo_source: str | None = None
        self.clear_photo_requested = False
        self.photo_preview = QLabel()
        self.photo_preview.setFixedSize(48, 48)
        self.photo_btn = QPushButton(i18n.t("Choose photo"))
        self.photo_btn.clicked.connect(self._choose_photo)
        self.photo_clear_btn = QPushButton(i18n.t("Clear photo"))
        self.photo_clear_btn.clicked.connect(self._clear_photo)
        photo_row = QHBoxLayout()
        photo_row.addWidget(self.photo_preview)
        photo_row.addWidget(self.photo_btn)
        photo_row.addWidget(self.photo_clear_btn)
        photo_row.addStretch(1)

        self.joining = QDateEdit(calendarPopup=True)
        self.joining.setDate(QDate.currentDate())
        self.dob = QDateEdit(calendarPopup=True)
        self.dob.setSpecialValueText(i18n.t("Not set"))
        self.dob.setMinimumDate(QDate(1900, 1, 1))
        self.dob.setMaximumDate(QDate.currentDate())
        self.dob.setDate(self.dob.minimumDate())
        self.commission = QLineEdit()
        self.commission.setPlaceholderText("0 – 100")

        self.labels = {}
        for key, widget in (
            ("First name", self.first_name), ("Last name", self.last_name),
            ("Father name", self.father_name), ("Phone", self.phone), ("Email", self.email),
            ("Specialty", self.specialty), ("National ID", self.national_id),
            ("Province", self.province), ("District", self.district),
            ("Education level", self.education_level), ("Gender", self.gender),
            ("Employment type", self.employment_type), ("Salary type", self.salary_type),
            ("Joining date", self.joining),
            ("Date of birth", self.dob), ("Emergency contact", self.emergency_name),
            ("Emergency phone", self.emergency_phone), ("Address", self.address),
            ("Notes", self.notes), ("Commission %", self.commission),
        ):
            label = QLabel()
            self.labels[key] = label
            form.addRow(label, widget)
        photo_label = QLabel(i18n.t("Photo"))
        self.labels["Photo"] = photo_label
        form.addRow(photo_label, photo_row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._accept_if_valid)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.retranslate()
        if record is not None:
            self._load(record)

    def _load(self, record):
        self.first_name.setText(record.first_name or "")
        self.last_name.setText(record.last_name or "")
        self.father_name.setText(record.father_name or "")
        self.phone.setText(record.phone or "")
        self.email.setText(record.email or "")
        self.specialty.setText(record.specialty or "")
        self.national_id.setText(record.national_id or "")
        self.province.setText(record.province or "")
        self.district.setText(record.district or "")
        self.education_level.setText(record.education_level or "")
        self.emergency_name.setText(record.emergency_contact_name or "")
        self.emergency_phone.setText(record.emergency_contact_phone or "")
        self.address.setPlainText(record.address or "")
        self.notes.setPlainText(record.notes or "")
        if record.gender:
            index = self.gender.findData(record.gender)
            if index >= 0:
                self.gender.setCurrentIndex(index)
        if record.employment_type:
            index = self.employment_type.findData(record.employment_type)
            if index >= 0:
                self.employment_type.setCurrentIndex(index)
        salary_type = getattr(record, "salary_type", None) or "COMMISSION"
        s_idx = self.salary_type.findData(salary_type)
        if s_idx >= 0:
            self.salary_type.setCurrentIndex(s_idx)
        photo = svc.teacher_photo_path(record.teacher_id)
        if photo is not None:
            pix = QPixmap(str(photo))
            if not pix.isNull():
                self.photo_preview.setPixmap(pix.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        joining = QDate.fromString(record.joining_date or "", "yyyy-MM-dd")
        if joining.isValid():
            self.joining.setDate(joining)
        dob = QDate.fromString(record.date_of_birth or "", "yyyy-MM-dd")
        if dob.isValid():
            self.dob.setDate(dob)
        if record.commission_basis_points is not None:
            self.commission.setText(svc.percent_text(record.commission_basis_points))

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher details"))
        for key, label in self.labels.items():
            label.setText(i18n.t(key))
        self.commission.setPlaceholderText(i18n.t("0 – 100"))
        self.buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))

    def _choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("Choose photo"), "", "Images (*.jpg *.jpeg *.png *.webp)"
        )
        if path:
            self.photo_source = path
            self.clear_photo_requested = False
            pix = QPixmap(path)
            if not pix.isNull():
                self.photo_preview.setPixmap(pix.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _clear_photo(self):
        self.photo_source = None
        self.clear_photo_requested = True
        self.photo_preview.clear()

    def values(self) -> dict:
        data = {
            "first_name": self.first_name.text().strip(),
            "last_name": self.last_name.text().strip() or None,
            "father_name": self.father_name.text().strip() or None,
            "phone": self.phone.text().strip() or None,
            "email": self.email.text().strip() or None,
            "specialty": self.specialty.text().strip() or None,
            "national_id": self.national_id.text().strip() or None,
            "province": self.province.text().strip() or None,
            "district": self.district.text().strip() or None,
            "education_level": self.education_level.text().strip() or None,
            "emergency_contact_name": self.emergency_name.text().strip() or None,
            "emergency_contact_phone": self.emergency_phone.text().strip() or None,
            "address": self.address.toPlainText().strip() or None,
            "notes": self.notes.toPlainText().strip() or None,
            "gender": self.gender.currentData() or None,
            "employment_type": self.employment_type.currentData() or None,
            "salary_type": self.salary_type.currentData() or "COMMISSION",
            "joining_date": self.joining.date().toString("yyyy-MM-dd"),
        }
        if self.dob.date() != self.dob.minimumDate():
            data["date_of_birth"] = self.dob.date().toString("yyyy-MM-dd")
        else:
            data["date_of_birth"] = None
        commission_text = self.commission.text().strip()
        if commission_text:
            data["commission_percent"] = commission_text
        return data

    def _accept_if_valid(self):
        try:
            data = self.values()
            for value in data.values():
                if isinstance(value, str) and len(value) > 4000:
                    raise ValueError(i18n.t("A field is too long."))
        except ValueError as exc:
            QMessageBox.warning(self, i18n.t("Check the form"), str(exc))
            return
        self.accept()


class TeacherRegistrationWindow(QDialog):
    HEADERS: ClassVar[list[str]] = [
        "Code", "Name", "Father name", "Phone", "Specialty", "Joining date",
        "Commission %", "Status",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(940, 560)
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.textChanged.connect(self.refresh)
        bar.addWidget(self.search, 1)
        self.active_only = QCheckBox(i18n.t("Active only"))
        self.active_only.stateChanged.connect(self.refresh)
        bar.addWidget(self.active_only)
        root.addLayout(bar)
        buttons = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (("Add teacher", self.add_teacher),
                               ("Edit selected", self.edit_teacher),
                               ("Activate", self.activate_teacher),
                               ("Deactivate", self.deactivate_teacher)):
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
        root.addWidget(self.table)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher registration"))
        self.search.setPlaceholderText(i18n.t("Search code, name, father name, phone…"))
        self.active_only.setText(i18n.t("Active only"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self.refresh()

    def refresh(self, *_):
        active_only = self.active_only.isChecked()
        teachers = svc.list_teachers(include_inactive=not active_only, query=self.search.text() or None)
        self.table.setRowCount(len(teachers))
        for row, teacher in enumerate(teachers):
            name = " ".join(part for part in (teacher.first_name, teacher.last_name) if part)
            rate = teacher.commission_basis_points
            values = [
                teacher.teacher_code, name, teacher.father_name or "", teacher.phone or "",
                teacher.specialty or "", teacher.joining_date,
                svc.percent_text(rate) if rate is not None else "",
                i18n.t(teacher.status),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, teacher.teacher_id)
                self.table.setItem(row, column, item)

    def _selected_teacher(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Teacher registration"), i18n.t("Choose a teacher first."))
            return None
        teacher_id = self.table.item(row, 0).data(Qt.UserRole)
        return svc.get_teacher(teacher_id)

    def add_teacher(self):
        dialog = TeacherForm(self)
        if dialog.exec():
            try:
                teacher_id, code = svc.create_teacher(dialog.values())
                if dialog.photo_source:
                    svc.set_teacher_photo(teacher_id, dialog.photo_source)
                QMessageBox.information(
                    self, i18n.t("Teacher registration"),
                    i18n.t("Teacher {code} registered.").format(code=code),
                )
                self.refresh()
                self._last_teacher_id = teacher_id
            except (svc.TeacherError, SQLAlchemyError, ValueError, OSError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot save"), str(exc))

    def edit_teacher(self):
        teacher = self._selected_teacher()
        if teacher is None:
            return
        dialog = TeacherForm(self, teacher)
        if dialog.exec():
            try:
                svc.update_teacher(teacher.teacher_id, dialog.values())
                if dialog.photo_source:
                    svc.set_teacher_photo(teacher.teacher_id, dialog.photo_source)
                elif dialog.clear_photo_requested:
                    svc.clear_teacher_photo(teacher.teacher_id)
                self.refresh()
            except (svc.TeacherError, SQLAlchemyError, ValueError, OSError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot save"), str(exc))

    def activate_teacher(self):
        teacher = self._selected_teacher()
        if teacher is None:
            return
        try:
            svc.set_teacher_status(teacher.teacher_id, "Active")
            self.refresh()
        except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def deactivate_teacher(self):
        teacher = self._selected_teacher()
        if teacher is None:
            return
        question = i18n.t("Mark {code} inactive?").format(code=teacher.teacher_code)
        if QMessageBox.question(self, i18n.t("Deactivate"), question) == QMessageBox.Yes:
            try:
                svc.set_teacher_status(teacher.teacher_id, "Inactive")
                self.refresh()
            except (svc.TeacherError, SQLAlchemyError, ValueError) as exc:
                QMessageBox.warning(self, i18n.t("Cannot deactivate"), str(exc))
