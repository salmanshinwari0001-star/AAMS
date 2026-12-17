"""Exam management, marks entry, verification, publication (with confirmation) and adjustment history."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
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
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import exam_service, i18n
from app.academic_models import ClassOffering
from app.database import SessionLocal
from app.models import Enrollment, Student
from app.ui import theme


class ExamWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("Exams and grading"))
        self.resize(1120, 680)
        self._build()
        theme.apply_window_theme(self)
        self._reload_combos()
        self.refresh_exams()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        # Tab 1: Exams
        ex_tab = QWidget()
        el = QVBoxLayout(ex_tab)
        form = QFormLayout()
        self.offering_combo = QComboBox()
        self.title_edit = QLineEdit()
        self.type_combo = QComboBox()
        self.type_combo.addItems(list(exam_service.EXAM_TYPES))
        self.date_edit = QLineEdit(date.today().isoformat())
        self.max_edit = QLineEdit("100")
        self.pass_edit = QLineEdit("50")
        self.scale_combo = QComboBox()
        self.create_exam_btn = QPushButton(i18n.t("Create exam"))
        self.create_exam_btn.clicked.connect(self._create_exam)
        bar = QHBoxLayout()
        for w in (self.offering_combo, self.title_edit, self.type_combo, self.date_edit, self.max_edit, self.pass_edit, self.scale_combo, self.create_exam_btn):
            bar.addWidget(w)
        form.addRow(i18n.t("New exam"), bar)
        el.addLayout(form)

        self.exam_table = QTableWidget(0, 8)
        self.exam_table.setHorizontalHeaderLabels([i18n.t(x) for x in ("ID", "Title", "Type", "Offering", "Date", "Max/Pass", "Scale", "Status")])
        self.exam_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.exam_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.exam_table.itemSelectionChanged.connect(self.refresh_results)
        el.addWidget(self.exam_table, 1)

        ex_actions = QHBoxLayout()
        self.reg_btn = QPushButton(i18n.t("Auto-register enrolled students"))
        self.reg_btn.clicked.connect(self._auto_register)
        self.refresh_btn = QPushButton(i18n.t("Refresh"))
        self.refresh_btn.clicked.connect(self.refresh_exams)
        ex_actions.addWidget(self.reg_btn)
        ex_actions.addWidget(self.refresh_btn)
        ex_actions.addStretch()
        el.addLayout(ex_actions)
        self.tabs.addTab(ex_tab, i18n.t("Exams"))

        # Tab 2: Marks entry, verify, publish & adjust
        res_tab = QWidget()
        rl = QVBoxLayout(res_tab)
        entry_bar = QHBoxLayout()
        self.enrollment_combo = QComboBox()
        self.marks_edit = QLineEdit()
        self.marks_edit.setPlaceholderText(i18n.t("Obtained marks"))
        self.att_combo = QComboBox()
        self.att_combo.addItems(list(exam_service.RESULT_ATTENDANCE_STATUSES))
        self.save_mark_btn = QPushButton(i18n.t("Save mark"))
        self.save_mark_btn.clicked.connect(self._save_mark)
        for w in (self.enrollment_combo, self.att_combo, self.marks_edit, self.save_mark_btn):
            entry_bar.addWidget(w)
        rl.addLayout(entry_bar)

        self.result_table = QTableWidget(0, 8)
        self.result_table.setHorizontalHeaderLabels([i18n.t(x) for x in ("ID", "Student code", "Student", "Marks", "Pct", "Grade", "Outcome", "Status")])
        self.result_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.result_table.setEditTriggers(QTableWidget.NoEditTriggers)
        rl.addWidget(self.result_table, 1)
        self.empty_results = QLabel(i18n.t("Select an exam to view or enter marks."))
        self.empty_results.setAlignment(Qt.AlignCenter)
        rl.addWidget(self.empty_results)

        r_actions = QHBoxLayout()
        self.verify_btn = QPushButton(i18n.t("Verify all results"))
        self.verify_btn.clicked.connect(self._verify_all)
        self.publish_btn = QPushButton(i18n.t("Publish exam results"))
        self.publish_btn.clicked.connect(self._publish)
        self.adjust_btn = QPushButton(i18n.t("Adjust selected mark"))
        self.adjust_btn.clicked.connect(self._adjust)
        for b in (self.verify_btn, self.publish_btn, self.adjust_btn):
            r_actions.addWidget(b)
        r_actions.addStretch()
        rl.addLayout(r_actions)
        self.tabs.addTab(res_tab, i18n.t("Marks and review"))

        # Tab 3: Adjustment history
        hist_tab = QWidget()
        hl = QVBoxLayout(hist_tab)
        self.adj_table = QTableWidget(0, 7)
        self.adj_table.setHorizontalHeaderLabels([i18n.t(x) for x in ("ID", "Result ID", "Old marks", "New marks", "Reason", "By", "At")])
        self.adj_table.setEditTriggers(QTableWidget.NoEditTriggers)
        hl.addWidget(self.adj_table, 1)
        self.tabs.addTab(hist_tab, i18n.t("Adjustment history"))

    def _reload_combos(self) -> None:
        exam_service.ensure_default_grading_scale()
        self.offering_combo.clear()
        self.scale_combo.clear()
        with SessionLocal() as db:
            for off in db.scalars(select(ClassOffering).where(ClassOffering.is_active == 1).order_by(ClassOffering.class_code)):
                self.offering_combo.addItem(off.class_code, off.class_id)
        for item in exam_service.list_grading_scales():
            sc = item["scale"]
            self.scale_combo.addItem(sc.name, sc.scale_id)

    def _selected_exam_id(self) -> int | None:
        row = self.exam_table.currentRow()
        if row < 0:
            return None
        return int(self.exam_table.item(row, 0).text())

    def _create_exam(self) -> None:
        try:
            exam_service.create_exam(
                self.offering_combo.currentData(),
                self.title_edit.text(),
                self.type_combo.currentText(),
                self.date_edit.text(),
                self.max_edit.text(),
                self.pass_edit.text(),
                grading_scale_id=self.scale_combo.currentData(),
            )
        except (exam_service.ExamError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Exams and grading"), str(exc))
            return
        self.title_edit.clear()
        self.refresh_exams()

    def _auto_register(self) -> None:
        ex_id = self._selected_exam_id()
        if ex_id is None:
            QMessageBox.information(self, i18n.t("Exams and grading"), i18n.t("Select an exam first."))
            return
        added = exam_service.auto_register_offering_candidates(ex_id)
        QMessageBox.information(self, i18n.t("Exams and grading"), f"{i18n.t('Registered candidates')}: {added}")

    def refresh_exams(self) -> None:
        rows = exam_service.list_exams()
        self.exam_table.setRowCount(len(rows))
        for r, item in enumerate(rows):
            ex = item["exam"]
            vals = (ex.exam_id, ex.title, ex.exam_type, item["offering_code"], ex.exam_date, f"{ex.max_marks}/{ex.passing_marks}", item["scale_name"], ex.status)
            for c, val in enumerate(vals):
                self.exam_table.setItem(r, c, QTableWidgetItem(str(val)))
        self.exam_table.resizeColumnsToContents()
        self.refresh_results()

    def refresh_results(self) -> None:
        ex_id = self._selected_exam_id()
        self.enrollment_combo.clear()
        if ex_id is None:
            self.result_table.setRowCount(0)
            self.empty_results.setVisible(True)
            self.adj_table.setRowCount(0)
            return
        with SessionLocal() as db:
            from app.exam_models import Exam

            ex = db.get(Exam, ex_id)
            if ex:
                for enr, st in db.execute(
                    select(Enrollment, Student).join(Student, Student.student_id == Enrollment.student_id)
                    .where(Enrollment.class_id == ex.offering_id, Enrollment.enrollment_status == "Active")
                    .order_by(Student.student_code)
                ):
                    self.enrollment_combo.addItem(f"{st.student_code} — {st.first_name} {st.last_name or ''}".strip(), enr.enrollment_id)
        rows = exam_service.list_exam_results(ex_id)
        self.result_table.setRowCount(len(rows))
        self.empty_results.setVisible(not rows)
        for r, item in enumerate(rows):
            res = item["result"]
            outcome = "PASS" if res.passed == 1 else ("FAIL" if res.passed == 0 else "PENDING")
            vals = (res.result_id, item["student_code"], item["student_name"], res.obtained_marks if res.obtained_marks is not None else res.attendance_status, f"{res.percentage}%" if res.percentage is not None else "", res.grade or "", outcome, res.status)
            for c, val in enumerate(vals):
                self.result_table.setItem(r, c, QTableWidgetItem(str(val)))
        adjs = exam_service.list_result_adjustments(exam_id=ex_id)
        self.adj_table.setRowCount(len(adjs))
        for r, a in enumerate(adjs):
            for c, val in enumerate((a.adjustment_id, a.result_id, a.old_marks, a.new_marks, a.reason, a.adjusted_by, a.adjusted_at)):
                self.adj_table.setItem(r, c, QTableWidgetItem("" if val is None else str(val)))

    def _save_mark(self) -> None:
        ex_id = self._selected_exam_id()
        enr_id = self.enrollment_combo.currentData()
        if ex_id is None or not enr_id:
            QMessageBox.warning(self, i18n.t("Exams and grading"), i18n.t("Select an exam and student."))
            return
        try:
            exam_service.enter_exam_result(
                ex_id,
                enr_id,
                self.marks_edit.text().strip() or None,
                attendance_status=self.att_combo.currentText(),
            )
        except (exam_service.ExamError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Exams and grading"), str(exc))
            return
        self.marks_edit.clear()
        self.refresh_results()

    def _verify_all(self) -> None:
        ex_id = self._selected_exam_id()
        if ex_id is None:
            return
        try:
            n = exam_service.verify_all_exam_results(ex_id)
            QMessageBox.information(self, i18n.t("Exams and grading"), f"{i18n.t('Verified results')}: {n}")
        except (exam_service.ExamError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Exams and grading"), str(exc))
        self.refresh_exams()

    def _publish(self) -> None:
        ex_id = self._selected_exam_id()
        if ex_id is None:
            return
        reply = QMessageBox.question(
            self,
            i18n.t("Publish exam results"),
            i18n.t("Confirm publishing verified exam results? Published results require documented adjustments to change."),
        )
        if reply != QMessageBox.Yes:
            return
        try:
            n = exam_service.publish_exam_results(ex_id)
            QMessageBox.information(self, i18n.t("Exams and grading"), f"{i18n.t('Published results')}: {n}")
        except (exam_service.ExamError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Exams and grading"), str(exc))
        self.refresh_exams()

    def _adjust(self) -> None:
        row = self.result_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Exams and grading"), i18n.t("Select a result row first."))
            return
        res_id = int(self.result_table.item(row, 0).text())
        new_marks, ok = QInputDialog.getText(self, i18n.t("Adjust selected mark"), i18n.t("New marks:"))
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Adjust selected mark"), i18n.t("Reason (required):"))
        if not ok:
            return
        try:
            exam_service.adjust_exam_result(res_id, new_marks, reason)
        except (exam_service.ExamError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Exams and grading"), str(exc))
            return
        self.refresh_results()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Exams and grading"))
        self.tabs.setTabText(0, i18n.t("Exams"))
        self.tabs.setTabText(1, i18n.t("Marks and review"))
        self.tabs.setTabText(2, i18n.t("Adjustment history"))
        self.create_exam_btn.setText(i18n.t("Create exam"))
        self.reg_btn.setText(i18n.t("Auto-register enrolled students"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.save_mark_btn.setText(i18n.t("Save mark"))
        self.verify_btn.setText(i18n.t("Verify all results"))
        self.publish_btn.setText(i18n.t("Publish exam results"))
        self.adjust_btn.setText(i18n.t("Adjust selected mark"))
