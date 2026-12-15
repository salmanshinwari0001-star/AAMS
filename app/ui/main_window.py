"""PySide6 student register with opt-in optional fields and photo avatars."""
import sqlite3
import sys
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app.backup_service import BackupError, create_backup, restore_backup
from app.database import initialize_database
from app.photo_service import (
    PhotoError,
    clear_current_photo,
    current_photo_path,
    current_photo_paths,
    set_current_photo,
)
from app.student_service import (
    ValidationError,
    deactivate_student,
    save_student,
    search_students,
)
from app.ui.fee_window import FeeWindow
from app.ui.finance_window import FinanceWindow
from app.ui.monthly_close_window import MonthlyCloseWindow
from app.ui.program_course_window import ProgramCourseWindow
from app.ui.relations_window import RelationsWindow


class StudentForm(QDialog):
    """Only collect optional fields the user explicitly enabled."""
    TEXT_FIELDS: ClassVar[list[tuple[str, str, bool]]] = [
        ("first_name", "First name", True),
        ("last_name", "Last name", False),
        ("father_name", "Father name", True),
        ("grandfather_name", "Grandfather name", False),
        ("phone", "Phone", False),
        ("email", "Email", False),
        ("province", "Province", False),
        ("district", "District", False),
        ("address", "Address", False),
        ("notes", "Notes", False),
    ]

    def __init__(self, parent=None, record=None):
        super().__init__(parent)
        self.setWindowTitle("Student details")
        self.setMinimumWidth(460)
        self.fields = {}
        self.optional_checks = {}
        self.photo_source = None
        self.existing_photo = None

        form = QFormLayout(self)
        for key, label, required in self.TEXT_FIELDS:
            widget = QLineEdit()
            self.fields[key] = widget
            if required:
                form.addRow(label, widget)
            else:
                self._add_optional(form, key, label, widget)

        self.dob = QDateEdit()
        self.dob.setCalendarPopup(True)
        self.dob.setSpecialValueText("Not set")
        self.dob.setMinimumDate(QDate(1900, 1, 1))
        self.dob.setMaximumDate(QDate.currentDate())
        self.dob.setDate(self.dob.minimumDate())
        self._add_optional(form, "date_of_birth", "Date of birth", self.dob)

        self.gender = QComboBox()
        self.gender.addItems(["", "Male", "Female", "Other"])
        self._add_optional(form, "gender", "Gender", self.gender)

        self.admission = QDateEdit()
        self.admission.setCalendarPopup(True)
        self.admission.setDate(QDate.currentDate())
        form.addRow("Admission date (required)", self.admission)

        self.photo_check = QCheckBox("Add a profile photo")
        self.photo_button = QPushButton("Choose photo…")
        self.photo_button.setEnabled(False)
        self.photo_check.toggled.connect(self.photo_button.setEnabled)
        self.photo_check.toggled.connect(self._photo_toggled)
        self.photo_button.clicked.connect(self.choose_photo)
        self.photo_preview = QLabel()
        self.photo_preview.setFixedSize(48, 48)
        self.photo_preview.setAlignment(Qt.AlignCenter)
        self.photo_row = QHBoxLayout()
        self.photo_row.addWidget(self.photo_preview)
        self.photo_row.addWidget(self.photo_button)
        form.addRow(self.photo_check, self.photo_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self._set_placeholder()
        if record:
            for key, widget in self.fields.items():
                value = getattr(record, key) or ""
                widget.setText(value)
                if key in self.optional_checks:
                    self.optional_checks[key].setChecked(bool(value))
            if record.date_of_birth:
                value = QDate.fromString(record.date_of_birth, "yyyy-MM-dd")
                if value.isValid():
                    self.dob.setDate(value)
                    self.optional_checks["date_of_birth"].setChecked(True)
            if record.gender:
                self.gender.setCurrentText(record.gender)
                self.optional_checks["gender"].setChecked(True)
            value = QDate.fromString(record.admission_date, "yyyy-MM-dd")
            if value.isValid():
                self.admission.setDate(value)
            self.existing_photo = current_photo_path(record.student_id)
            if self.existing_photo:
                self.photo_check.setChecked(True)
                self._show_photo(str(self.existing_photo))

    def _add_optional(self, form, key, label, widget):
        check = QCheckBox(f"Enter {label.lower()}")
        widget.setEnabled(False)
        check.toggled.connect(widget.setEnabled)
        self.optional_checks[key] = check
        form.addRow(check, widget)

    def _set_placeholder(self):
        pixmap = QPixmap(48, 48)
        pixmap.fill(QColor("#edf1f5"))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#9aa8b7"))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(17, 7, 14, 14)
        painter.drawEllipse(9, 25, 30, 22)
        painter.end()
        self.photo_preview.setPixmap(pixmap)

    def _photo_toggled(self, enabled):
        if not enabled:
            self.photo_source = None
            self._set_placeholder()
        elif self.photo_source is None and self.existing_photo:
            self._show_photo(str(self.existing_photo))

    def choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose student photo", "", "Images (*.jpg *.jpeg *.png *.webp)"
        )
        if path:
            self.photo_source = path
            self.photo_check.setChecked(True)
            self._show_photo(path)

    def _show_photo(self, path):
        pixmap = QPixmap(path)
        if not pixmap.isNull():
            self.photo_preview.setPixmap(
                pixmap.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )

    def values(self):
        result = {}
        for key, widget in self.fields.items():
            if key in self.optional_checks and not self.optional_checks[key].isChecked():
                result[key] = None
                continue
            value = widget.text().strip()
            if key in self.optional_checks and not value:
                raise ValueError(f"{key.replace('_', ' ').title()} was selected; enter a value or untick it.")
            result[key] = value

        if self.optional_checks["date_of_birth"].isChecked():
            if self.dob.date() == self.dob.minimumDate():
                raise ValueError("Date of birth was selected; choose a date or untick it.")
            result["date_of_birth"] = self.dob.date().toString("yyyy-MM-dd")
        else:
            result["date_of_birth"] = None

        if self.optional_checks["gender"].isChecked():
            if not self.gender.currentText():
                raise ValueError("Gender was selected; choose a value or untick it.")
            result["gender"] = self.gender.currentText()
        else:
            result["gender"] = None

        result["admission_date"] = self.admission.date().toString("yyyy-MM-dd")
        if self.photo_check.isChecked() and not (self.photo_source or self.existing_photo):
            raise ValueError("Photo was selected; choose an image or untick it.")
        return result

    def _accept_if_valid(self):
        try:
            self.values()
        except ValueError as exc:
            QMessageBox.warning(self, "Check the form", str(exc))
            return
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Adeeb Management System — Students")
        self.resize(1100, 660)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search code, name, father name, phone…")
        self.search.textChanged.connect(self.refresh)
        bar.addWidget(self.search)
        self.inactive = QCheckBox("Include inactive")
        self.inactive.setChecked(True)
        self.inactive.stateChanged.connect(self.refresh)
        bar.addWidget(self.inactive)
        actions = [
            ("Add student", self.add_student), ("Edit selected", self.edit_student),
            ("Deactivate", self.deactivate), ("Guardians / courses", self.open_relations),
            ("Fee management", self.open_fees), ("Programs / Courses", self.open_program_courses),
            ("Center Financial Overview", self.open_finance),
            ("Monthly closing", self.open_monthly_close),
            ("Backup / restore", self.backup_restore),
        ]
        for label, handler in actions:
            button = QPushButton(label)
            button.clicked.connect(handler)
            bar.addWidget(button)
        layout.addLayout(bar)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Photo", "Code", "Name", "Father name", "Phone", "Admission date", "Status"]
        )
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 150)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.refresh()

    def refresh(self, *_):
        self.rows = search_students(self.search.text(), self.inactive.isChecked())
        photo_paths = current_photo_paths([student.student_id for student in self.rows])
        self.table.setRowCount(len(self.rows))
        for row_index, student in enumerate(self.rows):
            self.table.setRowHeight(row_index, 48)
            photo_item = QTableWidgetItem()
            photo_item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            photo_path = photo_paths.get(student.student_id)
            if photo_path:
                icon_pixmap = QPixmap(str(photo_path)).scaled(
                    42, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                photo_item.setIcon(QIcon(icon_pixmap))
            else:
                photo_item.setIcon(QIcon(self._avatar_pixmap()))
            self.table.setItem(row_index, 0, photo_item)
            values = [
                student.student_code,
                " ".join(part for part in (student.first_name, student.last_name) if part),
                student.father_name,
                student.phone or "",
                student.admission_date,
                student.status,
            ]
            for column, value in enumerate(values, start=1):
                self.table.setItem(row_index, column, QTableWidgetItem(value))

    @staticmethod
    def _avatar_pixmap():
        pixmap = QPixmap(48, 48)
        pixmap.fill(QColor("#edf1f5"))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#9aa8b7"))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(17, 7, 14, 14)
        painter.drawEllipse(9, 25, 30, 22)
        painter.end()
        return pixmap

    def selected(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select student", "Choose a student first.")
            return None
        return self.rows[row]

    def add_student(self):
        dialog = StudentForm(self)
        if dialog.exec():
            self._active_form = dialog
            self.commit(dialog.values())

    def edit_student(self):
        student = self.selected()
        if student is None:
            return
        dialog = StudentForm(self, student)
        if dialog.exec():
            self._active_form = dialog
            self.commit(dialog.values(), student.student_id)

    def commit(self, data, student_id=None):
        try:
            saved_id, _ = save_student(data, student_id)
            if self._active_form.photo_source:
                set_current_photo(saved_id, self._active_form.photo_source)
            elif (not self._active_form.photo_check.isChecked()
                  and self._active_form.existing_photo is not None
                  and student_id is not None):
                clear_current_photo(saved_id)
            self.refresh()
        except (ValidationError, PhotoError, SQLAlchemyError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))

    def deactivate(self):
        student = self.selected()
        if student is None:
            return
        if QMessageBox.question(self, "Deactivate", f"Mark {student.student_code} inactive?") == QMessageBox.Yes:
            try:
                deactivate_student(student.student_id)
                self.refresh()
            except ValidationError as exc:
                QMessageBox.warning(self, "Cannot deactivate", str(exc))

    def backup_restore(self):
        action, ok = QInputDialog.getItem(
            self, "Backup / restore", "Choose action", ["Create backup", "Restore backup"], 0, False
        )
        if not ok:
            return
        if action == "Create backup":
            path, _ = QFileDialog.getSaveFileName(
                self, "Save AMS backup", "ams-backup.zip", "ZIP archive (*.zip)"
            )
            if not path:
                return
            try:
                create_backup(path)
                QMessageBox.information(self, "Backup complete", f"Saved backup to {path}")
            except (BackupError, OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Backup failed", str(exc))
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Choose AMS backup", "", "ZIP archive (*.zip)")
            if not path:
                return
            question = "This replaces the local database and photo/audio files. Continue?"
            if QMessageBox.question(self, "Restore backup", question) != QMessageBox.Yes:
                return
            try:
                restore_backup(path)
                QMessageBox.information(self, "Restore complete", "Restart AMS to use the restored data.")
            except (BackupError, OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Restore failed", str(exc))

    def open_relations(self):
        self.relations_window = RelationsWindow(self)
        self.relations_window.show()

    def open_fees(self):
        self.fee_window = FeeWindow(self)
        self.fee_window.show()

    def open_finance(self):
        self.finance_window = FinanceWindow(self)
        self.finance_window.show()

    def open_monthly_close(self):
        self.monthly_close_window = MonthlyCloseWindow(self)
        self.monthly_close_window.show()

    def open_program_courses(self):
        self.program_course_window = ProgramCourseWindow(self)
        self.program_course_window.show()


def run():
    initialize_database()
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
