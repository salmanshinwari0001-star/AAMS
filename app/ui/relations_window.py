"""Student guardian and course enrollment dialog."""
from typing import ClassVar

from PySide6.QtWidgets import (
    QDialog,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import course_service, i18n
from app.database import SessionLocal
from app.models import Program, Student
from app.student_relations import (
    StudentRelationError,
    create_guardian,
    create_program,
    enroll_student,
    link_guardian,
    list_student_relationships,
)


class RelationsWindow(QDialog):
    ACTION_KEYS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("Select student", "choose_student"),
        ("Add and link guardian", "add_guardian"),
        ("Create program", "add_program"),
        ("Enroll in Offering", "enroll_in_offering"),
        ("Legacy enroll by Program", "enroll"),
        ("View relationships", "view"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(480, 300)
        layout = QVBoxLayout(self)
        self.student_label = QLabel()
        layout.addWidget(self.student_label)
        self.action_buttons = {}
        for title, handler in self.ACTION_KEYS:
            button = QPushButton(i18n.t(title))
            button.clicked.connect(getattr(self, handler))
            layout.addWidget(button)
            self.action_buttons[title] = button
        self.student_id = None
        self._selected_text = None
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Guardians and courses"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        if self._selected_text:
            self.student_label.setText(self._selected_text)
        else:
            self.student_label.setText(i18n.t("Select a student to manage relationships"))

    def choose_student(self):
        with SessionLocal() as db:
            students = db.scalars(select(Student).order_by(Student.student_code)).all()
        item, ok = QInputDialog.getItem(
            self, i18n.t("Student"), i18n.t("Choose student"),
            [f"{s.student_id}: {s.student_code} — {s.first_name} {s.father_name}" for s in students],
            0, False,
        )
        if ok and item:
            self.student_id = int(item.split(":")[0])
            self._selected_text = item
            self.student_label.setText(item)

    def add_guardian(self):
        if not self.student_id:
            return QMessageBox.information(
                self, i18n.t("Choose student"), i18n.t("Select the student first.")
            )
        name, ok = QInputDialog.getText(self, i18n.t("Guardian"), i18n.t("Full name"))
        if not ok:
            return
        phone, ok = QInputDialog.getText(self, i18n.t("Guardian"), i18n.t("Primary phone"))
        if not ok:
            return
        relation, ok = QInputDialog.getText(
            self, i18n.t("Guardian"), i18n.t("Relationship (Father/Mother/Uncle…)")
        )
        if not ok:
            return
        primary = QMessageBox.question(
            self, i18n.t("Primary guardian?"), i18n.t("Set as primary guardian?")
        ) == QMessageBox.Yes
        try:
            gid = create_guardian(name, phone)
            link_guardian(self.student_id, gid, relation, primary)
            QMessageBox.information(self, i18n.t("Saved"), i18n.t("Guardian linked."))
        except (StudentRelationError, SQLAlchemyError, ValueError) as e:
            QMessageBox.warning(self, i18n.t("Could not save"), str(e))

    def add_program(self):
        name, ok = QInputDialog.getText(self, i18n.t("Program"), i18n.t("Program name"))
        if not ok:
            return
        plan, _ = QInputDialog.getText(self, i18n.t("Program"), i18n.t("Plan/level (optional)"))
        try:
            create_program(name, plan)
            QMessageBox.information(self, i18n.t("Saved"), i18n.t("Program created."))
        except (StudentRelationError, SQLAlchemyError, ValueError) as e:
            QMessageBox.warning(self, i18n.t("Could not save"), str(e))

    def enroll(self):
        if not self.student_id:
            return QMessageBox.information(
                self, i18n.t("Choose student"), i18n.t("Select the student first.")
            )
        with SessionLocal() as db:
            programs = db.scalars(select(Program).where(Program.is_active == 1)).all()
        item, ok = QInputDialog.getItem(
            self, i18n.t("Enrollment"), i18n.t("Choose program"),
            [f"{p.program_id}: {p.program_name} — {p.plan_name or ''}" for p in programs], 0, False,
        )
        if not ok or not item:
            return
        start, ok = QInputDialog.getText(self, i18n.t("Enrollment"), i18n.t("Start date YYYY-MM-DD"))
        if not ok:
            return
        end, ok = QInputDialog.getText(
            self, i18n.t("Enrollment"), i18n.t("End date YYYY-MM-DD (optional)")
        )
        if not ok:
            return
        try:
            enroll_student(self.student_id, int(item.split(":")[0]), start, end or None)
            QMessageBox.information(self, i18n.t("Saved"), i18n.t("Student enrolled."))
        except (StudentRelationError, SQLAlchemyError, ValueError) as e:
            QMessageBox.warning(self, i18n.t("Could not save"), str(e))

    def enroll_in_offering(self):
        if not self.student_id:
            return QMessageBox.information(
                self, i18n.t("Choose student"), i18n.t("Select the student first.")
            )
        try:
            offerings = course_service.list_offerings()
            values = [
                f"{o.class_id}: {o.class_code} — {o.section_name or o.batch_name or ''}"
                for o in offerings
            ]
            if not values:
                return QMessageBox.information(
                    self, i18n.t("No Offerings"),
                    i18n.t("Create an active Offering and set its fee plan first."),
                )
            item, ok = QInputDialog.getItem(
                self, i18n.t("Enrollment"), i18n.t("Choose active Offering"), values, 0, False
            )
            if not ok or not item:
                return
            start, ok = QInputDialog.getText(self, i18n.t("Enrollment"), i18n.t("Start date YYYY-MM-DD"))
            if not ok:
                return
            enrollment_id = course_service.enroll_student_in_offering(
                self.student_id, int(item.split(":", 1)[0]), start
            )
            QMessageBox.information(
                self, i18n.t("Enrollment saved"),
                i18n.t("Enrollment {id} saved. It is now available for teacher assignment; "
                        "no teacher was assigned automatically.").format(id=enrollment_id),
            )
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot enroll"), str(exc))

    def view(self):
        if not self.student_id:
            return QMessageBox.information(
                self, i18n.t("Choose student"), i18n.t("Select the student first.")
            )
        data = list_student_relationships(self.student_id)
        guardians = [
            f"{i18n.t('Guardian')}: {g.full_name} · {g.phone_primary} · {link.relationship or ''}"
            f" {'(' + i18n.t('primary') + ')' if link.is_primary else ''}"
            for g, link in data["guardians"]
        ]
        courses = [
            f"{i18n.t('Program')}: {p.program_name} · {p.plan_name or ''} · {en.enrollment_status} · {en.start_date}"
            for en, p in data["enrollments"]
        ]
        QMessageBox.information(
            self, i18n.t("Student relationships"),
            "\n".join(guardians + courses) or i18n.t("No relationships recorded."),
        )
