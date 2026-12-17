"""PySide6 student register with opt-in optional fields, photo avatars,
three-language interface (Pashto / Dari / English) and light/dark themes."""
import sys
from typing import ClassVar

from PySide6.QtCore import QDate, QEvent, Qt, QTimer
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

from app import administrator_service as admins
from app import i18n
from app import theme as app_theme
from app.backup_service import recover_incomplete_restore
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
from app.ui.academic_dashboard_window import AcademicDashboardWindow
from app.ui.academic_reports_window import AcademicReportsWindow
from app.ui.ai.ai_main_window import AIMainWindow
from app.ui.attendance_policy_window import AttendancePolicyWindow
from app.ui.certificate_window import CertificateWindow
from app.ui.enrollment_window import EnrollmentWindow
from app.ui.exam_window import ExamWindow
from app.ui.fee_window import FeeWindow
from app.ui.finance_transactions_window import FinanceTransactionsWindow
from app.ui.finance_window import FinanceWindow
from app.ui.monthly_close_window import MonthlyCloseWindow
from app.ui.program_course_window import ProgramCourseWindow
from app.ui.qr_card_window import QrCardWindow
from app.ui.relations_window import RelationsWindow
from app.ui.security_dialogs import (
    AuditLogWindow,
    BackupManagerWindow,
    LoginDialog,
    SecuritySettingsWindow,
)
from app.ui.student_attendance_window import StudentAttendanceWindow
from app.ui.teacher_assignment_window import TeacherAssignmentWindow
from app.ui.teacher_attendance_window import TeacherAttendanceWindow
from app.ui.teacher_profile_window import TeacherProfileWindow
from app.ui.teacher_registration_window import TeacherRegistrationWindow
from app.ui.teacher_reports_window import TeacherReportsWindow
from app.ui.teacher_salary_window import TeacherSalaryWindow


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
    GENDER_VALUES = ("Male", "Female", "Other")

    def __init__(self, parent=None, record=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Student details"))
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
                form.addRow(i18n.t(label), widget)
            else:
                self._add_optional(form, key, label, widget)

        self.dob = QDateEdit()
        self.dob.setCalendarPopup(True)
        self.dob.setSpecialValueText(i18n.t("Not set"))
        self.dob.setMinimumDate(QDate(1900, 1, 1))
        self.dob.setMaximumDate(QDate.currentDate())
        self.dob.setDate(self.dob.minimumDate())
        self._add_optional(form, "date_of_birth", "Date of birth", self.dob)

        self.gender = QComboBox()
        self.gender.addItem("", "")
        for value in self.GENDER_VALUES:
            self.gender.addItem(i18n.t(value), value)
        self._add_optional(form, "gender", "Gender", self.gender)

        self.admission = QDateEdit()
        self.admission.setCalendarPopup(True)
        self.admission.setDate(QDate.currentDate())
        form.addRow(i18n.t("Admission date (required)"), self.admission)

        self.photo_check = QCheckBox(i18n.t("Add a profile photo"))
        self.photo_button = QPushButton(i18n.t("Choose photo…"))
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
        self.button_box = buttons
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._set_button_texts()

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
                index = self.gender.findData(record.gender)
                if index >= 0:
                    self.gender.setCurrentIndex(index)
                self.optional_checks["gender"].setChecked(True)
            value = QDate.fromString(record.admission_date, "yyyy-MM-dd")
            if value.isValid():
                self.admission.setDate(value)
            self.existing_photo = current_photo_path(record.student_id)
            if self.existing_photo:
                self.photo_check.setChecked(True)
                self._show_photo(str(self.existing_photo))

    def _set_button_texts(self):
        self.button_box.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        self.button_box.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))

    def _add_optional(self, form, key, label, widget):
        check = QCheckBox(i18n.t("Enter {field}").format(field=i18n.t(label).lower()))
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
            self, i18n.t("Choose student photo"), "", "Images (*.jpg *.jpeg *.png *.webp)"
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
                raise ValueError(
                    i18n.t("{field} was selected; enter a value or untick it.").format(
                        field=key.replace("_", " ").title()
                    )
                )
            result[key] = value

        if self.optional_checks["date_of_birth"].isChecked():
            if self.dob.date() == self.dob.minimumDate():
                raise ValueError(i18n.t("Date of birth was selected; choose a date or untick it."))
            result["date_of_birth"] = self.dob.date().toString("yyyy-MM-dd")
        else:
            result["date_of_birth"] = None

        if self.optional_checks["gender"].isChecked():
            if not self.gender.currentData():
                raise ValueError(i18n.t("Gender was selected; choose a value or untick it."))
            result["gender"] = self.gender.currentData()
        else:
            result["gender"] = None

        result["admission_date"] = self.admission.date().toString("yyyy-MM-dd")
        if self.photo_check.isChecked() and not (self.photo_source or self.existing_photo):
            raise ValueError(i18n.t("Photo was selected; choose an image or untick it."))
        return result

    def _accept_if_valid(self):
        try:
            self.values()
        except ValueError as exc:
            QMessageBox.warning(self, i18n.t("Check the form"), str(exc))
            return
        self.accept()


class MainWindow(QMainWindow):
    ACTION_KEYS: ClassVar[list[tuple[str, str]]] = [
        ("Add student", "add_student"),
        ("Edit selected", "edit_student"),
        ("Deactivate", "deactivate"),
        ("Academic dashboard", "open_academic_dashboard"),
        ("Guardians / courses", "open_relations"),
        ("Enrollment management", "open_enrollments"),
        ("Student attendance", "open_student_attendance"),
        ("Attendance policies", "open_attendance_policies"),
        ("Exams and grading", "open_exams"),
        ("Certificate management", "open_certificates"),
        ("QR student card", "open_qr_cards"),
        ("Academic reports", "open_academic_reports"),
        ("Fee management", "open_fees"),
        ("Programs / Courses", "open_program_courses"),
        ("Center Financial Overview", "open_finance"),
        ("Financial transactions", "open_finance_transactions"),
        ("Monthly closing", "open_monthly_close"),
        ("Teachers", "open_teachers"),
        ("Teacher profile", "open_teacher_profile"),
        ("Teacher assignments", "open_teacher_assignments"),
        ("Teacher attendance", "open_teacher_attendance"),
        ("Teacher salary", "open_teacher_salary"),
        ("Teacher reports", "open_teacher_reports"),
        ("AI Assistant", "open_ai_assistant"),
        ("Backup / restore", "backup_restore"),
        ("Audit log", "open_audit_log"),
        ("Security settings", "open_security_settings"),
    ]
    TABLE_HEADER_KEYS: ClassVar[list[str]] = [
        "Photo", "Code", "Name", "Father name", "Phone", "Admission date", "Status",
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle(i18n.t("Adeeb Management System — Students"))
        self.resize(1100, 660)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(i18n.t("Search code, name, father name, phone…"))
        self.search.textChanged.connect(self.refresh)
        bar.addWidget(self.search, 1)
        self.inactive = QCheckBox(i18n.t("Include inactive"))
        self.inactive.setChecked(True)
        self.inactive.stateChanged.connect(self.refresh)
        bar.addWidget(self.inactive)
        layout.addLayout(bar)

        actions_row1 = QHBoxLayout()
        actions_row2 = QHBoxLayout()
        actions_row3 = QHBoxLayout()
        self.action_buttons = {}
        rows = (actions_row1, actions_row2, actions_row3)
        for index, (key, handler_name) in enumerate(self.ACTION_KEYS):
            button = QPushButton(i18n.t(key))
            button.clicked.connect(getattr(self, handler_name))
            rows[min(index // 9, 2)].addWidget(button)
            self.action_buttons[key] = button
        for r in rows:
            r.addStretch(1)
            layout.addLayout(r)

        settings_bar = QHBoxLayout()
        self.language_button = QPushButton()
        self.language_button.setToolTip(i18n.t("Click to switch language: English / Pashto / Dari"))
        self.language_button.clicked.connect(self.cycle_language)
        settings_bar.addWidget(self.language_button)
        self.theme_button = QPushButton()
        self.theme_button.setToolTip(i18n.t("Click to switch between light and dark theme"))
        self.theme_button.clicked.connect(self.toggle_theme)
        settings_bar.addWidget(self.theme_button)
        self.lock_button = QPushButton()
        self.lock_button.clicked.connect(self.lock_application)
        settings_bar.addWidget(self.lock_button)
        settings_bar.addStretch(1)
        layout.addLayout(settings_bar)

        self._lock_dialog_open = False
        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(15_000)
        self._idle_timer.timeout.connect(self._check_idle_session)
        self._idle_timer.start()

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in self.TABLE_HEADER_KEYS])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 150)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.retranslate()

    @staticmethod
    def _select_combo_data(combo, value):
        combo.blockSignals(True)
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def cycle_language(self):
        """Switch the interface language button: English -> Pashto -> Dari -> English."""
        self.switch_language(i18n.next_language())

    def switch_language(self, code):
        """Switch the whole application language live and repaint open windows."""
        i18n.set_language(code)
        i18n.save_language(code)
        i18n.apply_language(QApplication.instance())
        self.retranslate()
        for attr in ("relations_window", "student_attendance_window", "attendance_policy_window",
                     "fee_window",
                     "academic_dashboard_window", "enrollment_window",
                     "exam_window", "certificate_window",
                     "qr_card_window", "academic_reports_window",
                     "finance_window", "finance_transactions_window",
                     "program_course_window", "monthly_close_window",
                     "teacher_registration_window", "teacher_profile_window",
                     "teacher_assignment_window", "teacher_attendance_window",
                     "teacher_salary_window", "teacher_reports_window",
                     "ai_main_window", "backup_manager_window",
                     "audit_log_window", "security_settings_window"):
            window = getattr(self, attr, None)
            if window is not None and hasattr(window, "retranslate"):
                window.retranslate()

    def toggle_theme(self):
        """Switch between the light and dark themes and save the choice."""
        code = app_theme.next_theme()
        app_theme.set_theme(code)
        app_theme.save_theme(code)
        app_theme.apply_theme(QApplication.instance(), code)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Adeeb Management System — Students"))
        self.search.setPlaceholderText(i18n.t("Search code, name, father name, phone…"))
        self.inactive.setText(i18n.t("Include inactive"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.language_button.setText(
            f"{i18n.t('Language')}: {i18n.language_name()}"
        )
        self.language_button.setToolTip(i18n.t("Click to switch language: English / Pashto / Dari"))
        self.theme_button.setText(
            f"{i18n.t('Theme')}: {i18n.t(app_theme.theme_name())}"
        )
        self.theme_button.setToolTip(i18n.t("Click to switch between light and dark theme"))
        self.lock_button.setText(i18n.t("Lock / sign out"))
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in self.TABLE_HEADER_KEYS])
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
                i18n.t(student.status),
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
            QMessageBox.information(self, i18n.t("Select student"), i18n.t("Choose a student first."))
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
            QMessageBox.warning(self, i18n.t("Cannot save"), str(exc))

    def deactivate(self):
        student = self.selected()
        if student is None:
            return
        question = i18n.t("Mark {code} inactive?").format(code=student.student_code)
        if QMessageBox.question(self, i18n.t("Deactivate"), question) == QMessageBox.Yes:
            try:
                deactivate_student(student.student_id)
                self.refresh()
            except ValidationError as exc:
                QMessageBox.warning(self, i18n.t("Cannot deactivate"), str(exc))

    def backup_restore(self):
        self.backup_manager_window = BackupManagerWindow(self)
        self.backup_manager_window.show()

    def open_audit_log(self):
        self.audit_log_window = AuditLogWindow(self)
        self.audit_log_window.show()

    def open_security_settings(self):
        self.security_settings_window = SecuritySettingsWindow(self, on_lock=self.lock_application)
        self.security_settings_window.show()

    def lock_application(self):
        admins.lock_session(reason="manual_lock")
        self._prompt_relogin()

    def _check_idle_session(self):
        if admins.is_session_enforcement_enabled() and not admins.is_authenticated():
            self._prompt_relogin()

    def _prompt_relogin(self):
        if self._lock_dialog_open:
            return
        self._lock_dialog_open = True
        self.setEnabled(False)
        try:
            dialog = LoginDialog(self, setup_mode=not admins.has_administrator())
            if not dialog.exec():
                admins.logout()
                QApplication.quit()
                return
            self.setEnabled(True)
        finally:
            self._lock_dialog_open = False

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress):
            admins.touch_session()
        return super().eventFilter(obj, event)

    def open_relations(self):
        self.relations_window = RelationsWindow(self)
        self.relations_window.show()

    def open_academic_dashboard(self):
        self.academic_dashboard_window = AcademicDashboardWindow(
            self,
            openers={
                "Enrollment management": self.open_enrollments,
                "Student attendance": self.open_student_attendance,
                "Exams and grading": self.open_exams,
                "Certificate management": self.open_certificates,
                "QR student card": self.open_qr_cards,
                "Academic reports": self.open_academic_reports,
            },
        )
        self.academic_dashboard_window.show()

    def open_enrollments(self):
        self.enrollment_window = EnrollmentWindow(self)
        self.enrollment_window.show()

    def open_exams(self):
        self.exam_window = ExamWindow(self)
        self.exam_window.show()

    def open_certificates(self):
        self.certificate_window = CertificateWindow(self)
        self.certificate_window.show()

    def open_qr_cards(self):
        self.qr_card_window = QrCardWindow(self)
        self.qr_card_window.show()

    def open_academic_reports(self):
        self.academic_reports_window = AcademicReportsWindow(self)
        self.academic_reports_window.show()

    def open_student_attendance(self):
        self.student_attendance_window = StudentAttendanceWindow(self)
        self.student_attendance_window.show()

    def open_attendance_policies(self):
        self.attendance_policy_window = AttendancePolicyWindow(self)
        self.attendance_policy_window.show()

    def open_fees(self):
        self.fee_window = FeeWindow(self)
        self.fee_window.show()

    def open_finance(self):
        self.finance_window = FinanceWindow(self)
        self.finance_window.show()

    def open_finance_transactions(self):
        self.finance_transactions_window = FinanceTransactionsWindow(self)
        self.finance_transactions_window.show()

    def open_monthly_close(self):
        self.monthly_close_window = MonthlyCloseWindow(self)
        self.monthly_close_window.show()

    def open_program_courses(self):
        self.program_course_window = ProgramCourseWindow(self)
        self.program_course_window.show()

    def open_teachers(self):
        self.teacher_registration_window = TeacherRegistrationWindow(self)
        self.teacher_registration_window.show()

    def open_teacher_profile(self):
        self.teacher_profile_window = TeacherProfileWindow(self)
        self.teacher_profile_window.show()

    def open_teacher_assignments(self):
        self.teacher_assignment_window = TeacherAssignmentWindow(self)
        self.teacher_assignment_window.show()

    def open_teacher_attendance(self):
        self.teacher_attendance_window = TeacherAttendanceWindow(self)
        self.teacher_attendance_window.show()

    def open_teacher_salary(self):
        self.teacher_salary_window = TeacherSalaryWindow(self)
        self.teacher_salary_window.show()

    def open_teacher_reports(self):
        self.teacher_reports_window = TeacherReportsWindow(self)
        self.teacher_reports_window.show()

    def open_ai_assistant(self):
        self.ai_main_window = AIMainWindow(self)
        self.ai_main_window.show()


def run():
    initialize_database()
    app = QApplication(sys.argv)
    i18n.set_language(i18n.load_language())
    i18n.apply_language(app)
    app_theme.apply_theme(app, app_theme.load_theme())
    recovery = recover_incomplete_restore()
    if recovery.get("recovered"):
        QMessageBox.warning(
            None,
            i18n.t("Restore recovery"),
            i18n.t("An interrupted restore was detected and rolled back safely."),
        )
    admins.set_session_enforcement(True)
    login = LoginDialog(setup_mode=not admins.has_administrator())
    if not login.exec():
        sys.exit(0)
    window = MainWindow()
    app.installEventFilter(window)
    window.show()
    exit_code = app.exec()
    admins.logout()
    sys.exit(exit_code)
