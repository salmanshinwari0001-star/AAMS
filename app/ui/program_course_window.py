"""PySide6 catalog/offering UI; writes go through course_service."""
from typing import ClassVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import course_service as svc
from app import i18n
from app.database import SessionLocal
from app.fee_models import FeePlan

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DURATION_UNITS = ["None", "DAY", "WEEK", "MONTH"]


class ProgramCourseWindow(QDialog):
    TABS: ClassVar[tuple[tuple[str, tuple[str, ...], tuple[tuple[str, str], ...]], ...]] = (
        (
            "Programs",
            ("Code", "Program", "Category", "Status"),
            (("Add", "add_program"), ("Deactivate", "deactivate_program")),
        ),
        (
            "Courses",
            ("Code", "Course", "Program", "Duration", "Status"),
            (("Add", "add_course"), ("Add level", "add_level")),
        ),
        (
            "Offerings",
            ("Code", "Section", "Course", "Dates", "Capacity", "Status"),
            (
                ("Add", "add_offering"), ("Schedule", "add_schedule"),
                ("Assign teacher", "assign_teacher"), ("Set fee plan", "set_fee_plan"),
                ("New shift", "add_shift"), ("New term", "add_term"), ("New room", "add_room"),
            ),
        ),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(950, 600)
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.tab_buttons = []
        self.program_table = self._tab(0)
        self.course_table = self._tab(1)
        self.offering_table = self._tab(2)
        self.retranslate()

    def _tab(self, index):
        title, headers, actions = self.TABS[index]
        page = QWidget()
        layout = QVBoxLayout(page)
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels([i18n.t(h) for h in headers])
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        bar = QHBoxLayout()
        buttons = []
        for label, handler in actions:
            button = QPushButton(i18n.t(label))
            button.clicked.connect(getattr(self, handler))
            bar.addWidget(button)
            buttons.append((label, button))
        layout.addLayout(bar)
        self.tabs.addTab(page, i18n.t(title))
        self.tab_buttons.append((title, headers, buttons))
        return table

    def retranslate(self):
        self.setWindowTitle(i18n.t("Programs, Courses and Offerings"))
        for index, (title, headers, buttons) in enumerate(self.tab_buttons):
            self.tabs.setTabText(index, i18n.t(title))
            for label, button in buttons:
                button.setText(i18n.t(label))
        for table, (_, headers, _) in zip(
            (self.program_table, self.course_table, self.offering_table), self.tab_buttons, strict=True
        ):
            table.setHorizontalHeaderLabels([i18n.t(h) for h in headers])
        self.refresh()

    @staticmethod
    def _set(table, row, col, value, identifier=None):
        item = QTableWidgetItem(str(value or ""))
        if identifier is not None:
            item.setData(Qt.UserRole, identifier)
        table.setItem(row, col, item)

    @staticmethod
    def _id(table):
        row = table.currentRow()
        item = table.item(row, 0) if row >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def _choose(self, title, rows, label):
        options = [f"{identifier}: {name}" for identifier, name in rows]
        if not options:
            raise svc.CourseManagementError(
                i18n.t("No {label} records exist; create one first.").format(label=i18n.t(label))
            )
        value, ok = QInputDialog.getItem(
            self, i18n.t(title), i18n.t("Choose {label}").format(label=i18n.t(label)),
            options, 0, False,
        )
        return int(value.split(":", 1)[0]) if ok and value else None

    def _run(self, fn):
        try:
            fn()
            self.refresh()
        except (svc.CourseManagementError, ValueError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def refresh(self):
        programs = svc.list_programs(True)
        categories = {x.category_id: x.name for x in svc.list_categories()}
        self.program_table.setRowCount(len(programs))
        for i, p in enumerate(programs):
            self._set(self.program_table, i, 0, p.program_code or f"legacy-{p.program_id}", p.program_id)
            self._set(self.program_table, i, 1, p.program_name)
            self._set(self.program_table, i, 2, categories.get(p.category_id, ""))
            self._set(self.program_table, i, 3, i18n.t("Active") if p.is_active else i18n.t("Inactive"))
        courses = svc.list_courses(include_inactive=True)
        names = {p.program_id: p.program_name for p in programs}
        self.course_table.setRowCount(len(courses))
        for i, c in enumerate(courses):
            self._set(self.course_table, i, 0, c.course_code, c.course_id)
            self._set(self.course_table, i, 1, c.course_name)
            self._set(self.course_table, i, 2, names.get(c.program_id, ""))
            self._set(self.course_table, i, 3, f"{c.duration_value} {i18n.t(c.duration_unit)}" if c.duration_value else "")
            self._set(self.course_table, i, 4, i18n.t("Active") if c.is_active else i18n.t("Inactive"))
        offerings = svc.list_offerings(True)
        cn = {c.course_id: c.course_name for c in courses}
        self.offering_table.setRowCount(len(offerings))
        for i, o in enumerate(offerings):
            self._set(self.offering_table, i, 0, o.class_code, o.class_id)
            self._set(self.offering_table, i, 1, o.section_name or o.batch_name)
            self._set(self.offering_table, i, 2, cn.get(o.course_id, ""))
            self._set(self.offering_table, i, 3, f"{o.start_date or ''} – {o.end_date or ''}")
            self._set(self.offering_table, i, 4, o.capacity or i18n.t("Unlimited"))
            self._set(self.offering_table, i, 5, i18n.t("Active") if o.is_active else i18n.t("Inactive"))

    def add_program(self):
        def action():
            code, ok = QInputDialog.getText(self, i18n.t("Program"), i18n.t("Code"))
            if not ok:
                return
            name, ok = QInputDialog.getText(self, i18n.t("Program"), i18n.t("Name"))
            if not ok:
                return
            cats = svc.list_categories()
            cat = self._choose(
                "Program category", [(x.category_id, x.name) for x in cats], "Category"
            ) if cats else None
            svc.create_program(code, name, cat)
        self._run(action)

    def deactivate_program(self):
        identifier = self._id(self.program_table)
        if identifier is None:
            return QMessageBox.information(
                self, i18n.t("Program"), i18n.t("Select a Program first.")
            )
        self._run(lambda: svc.deactivate_program(identifier))

    def add_course(self):
        def action():
            pid = self._choose(
                "Course", [(p.program_id, p.program_name) for p in svc.list_programs()], "Program"
            )
            if pid is None:
                return
            code, ok = QInputDialog.getText(self, i18n.t("Course"), i18n.t("Code"))
            if not ok:
                return
            name, ok = QInputDialog.getText(self, i18n.t("Course"), i18n.t("Name"))
            if not ok:
                return
            unit, ok = QInputDialog.getItem(
                self, i18n.t("Duration"), i18n.t("Unit"), [i18n.t(u) for u in DURATION_UNITS], 0, False
            )
            if not ok:
                return
            duration = None
            if unit != i18n.t("None"):
                duration, ok = QInputDialog.getInt(self, i18n.t("Duration"), i18n.t("Number"), 1, 1, 10000)
            if ok:
                unit_code = None if unit == i18n.t("None") else DURATION_UNITS[[i18n.t(u) for u in DURATION_UNITS].index(unit)]
                svc.create_course(pid, code, name, duration, unit_code)
        self._run(action)

    def add_level(self):
        cid = self._id(self.course_table)
        if cid is None:
            return QMessageBox.information(self, i18n.t("Course"), i18n.t("Select a Course first."))

        def action():
            name, ok = QInputDialog.getText(self, i18n.t("Level"), i18n.t("Name"))
            if not ok:
                return
            seq, ok = QInputDialog.getInt(self, i18n.t("Level"), i18n.t("Order"), 1, 1, 1000)
            if ok:
                svc.create_level(cid, name, seq)
        self._run(action)

    def add_shift(self):
        name, ok = QInputDialog.getText(self, i18n.t("Shift"), i18n.t("Label (e.g. Morning)"))
        if ok:
            self._run(lambda: svc.create_shift(name))

    def add_term(self):
        def action():
            name, ok = QInputDialog.getText(self, i18n.t("Term"), i18n.t("Name"))
            if not ok:
                return
            start, ok = QInputDialog.getText(self, i18n.t("Term"), i18n.t("Start YYYY-MM-DD"))
            if not ok:
                return
            end, ok = QInputDialog.getText(self, i18n.t("Term"), i18n.t("End YYYY-MM-DD"))
            if ok:
                svc.create_term(name, start, end)
        self._run(action)

    def add_room(self):
        def action():
            code, ok = QInputDialog.getText(self, i18n.t("Room"), i18n.t("Code"))
            if not ok:
                return
            name, ok = QInputDialog.getText(self, i18n.t("Room"), i18n.t("Name"))
            if not ok:
                return
            cap, ok = QInputDialog.getInt(
                self, i18n.t("Room"), i18n.t("Capacity (0 unspecified)"), 0, 0, 10000
            )
            if ok:
                svc.create_classroom(code, name, cap or None)
        self._run(action)

    def add_offering(self):
        def action():
            cid = self._choose(
                "Offering", [(c.course_id, c.course_name) for c in svc.list_courses()], "Course"
            )
            if cid is None:
                return
            level = self._choose(
                "Offering", [(x.level_id, x.level_name) for x in svc.list_levels(cid)], "Level"
            )
            if level is None:
                return
            shift = self._choose(
                "Offering", [(x.shift_id, x.shift_name) for x in svc.list_shifts()], "Shift"
            )
            if shift is None:
                return
            term = self._choose(
                "Offering", [(x.term_id, x.term_name) for x in svc.list_terms()], "Term"
            )
            if term is None:
                return
            code, ok = QInputDialog.getText(self, i18n.t("Offering"), i18n.t("Code"))
            if not ok:
                return
            section, ok = QInputDialog.getText(
                self, i18n.t("Offering"), i18n.t("Section/batch name")
            )
            if not ok:
                return
            start, ok = QInputDialog.getText(self, i18n.t("Offering"), i18n.t("Start YYYY-MM-DD"))
            if not ok:
                return
            end, ok = QInputDialog.getText(self, i18n.t("Offering"), i18n.t("End YYYY-MM-DD"))
            if not ok:
                return
            cap, ok = QInputDialog.getInt(
                self, i18n.t("Offering"), i18n.t("Capacity (0 unlimited)"), 0, 0, 10000
            )
            if ok:
                svc.create_offering(cid, level, shift, term, code, section, section, start, end, cap or None)
        self._run(action)

    def add_schedule(self):
        oid = self._id(self.offering_table)
        if oid is None:
            return QMessageBox.information(self, i18n.t("Offering"), i18n.t("Select an Offering first."))

        def action():
            labels = [i18n.t(day) for day in WEEKDAYS]
            day, ok = QInputDialog.getItem(
                self, i18n.t("Schedule"), i18n.t("Weekday"), labels, 0, False
            )
            if not ok:
                return
            start, ok = QInputDialog.getText(self, i18n.t("Schedule"), i18n.t("Start HH:MM"))
            if not ok:
                return
            end, ok = QInputDialog.getText(self, i18n.t("Schedule"), i18n.t("End HH:MM"))
            if not ok:
                return
            vf, ok = QInputDialog.getText(self, i18n.t("Schedule"), i18n.t("Valid from YYYY-MM-DD"))
            if not ok:
                return
            vt, ok = QInputDialog.getText(
                self, i18n.t("Schedule"), i18n.t("Valid to YYYY-MM-DD (optional)")
            )
            if not ok:
                return
            rooms = svc.list_classrooms()
            rid = self._choose(
                "Schedule Room", [(r.room_id, r.room_name) for r in rooms], "Room"
            ) if rooms else None
            svc.add_schedule(oid, labels.index(day), start, end, vf, vt or None, rid)
        self._run(action)

    def assign_teacher(self):
        oid = self._id(self.offering_table)
        if oid is None:
            return QMessageBox.information(self, i18n.t("Offering"), i18n.t("Select an Offering first."))

        def action():
            tid = self._choose(
                "Teacher",
                [(t.teacher_id, f"{t.teacher_code} — {t.first_name} {t.specialty or ''}")
                 for t in svc.list_teachers()],
                "Teacher",
            )
            if tid is None:
                return
            start, ok = QInputDialog.getText(self, i18n.t("Assignment"), i18n.t("Start YYYY-MM-DD"))
            if not ok:
                return
            end, ok = QInputDialog.getText(
                self, i18n.t("Assignment"), i18n.t("End YYYY-MM-DD (optional)")
            )
            if ok:
                svc.assign_teacher(oid, tid, start, end or None)
        self._run(action)

    def set_fee_plan(self):
        oid = self._id(self.offering_table)
        if oid is None:
            return QMessageBox.information(self, i18n.t("Offering"), i18n.t("Select an Offering first."))

        def action():
            with SessionLocal() as db:
                plans = db.scalars(
                    select(FeePlan).where(FeePlan.is_active.is_(True)).order_by(FeePlan.name)
                ).all()
                rows = [(p.id, f"{p.name} ({p.currency_code})") for p in plans]
            pid = self._choose("Fee plan", rows, "Fee plan")
            if pid is None:
                return
            start, ok = QInputDialog.getText(
                self, i18n.t("Fee version"), i18n.t("Effective first day YYYY-MM-DD")
            )
            if ok:
                svc.assign_offering_fee_plan(oid, pid, start, "Administrator")
        self._run(action)
