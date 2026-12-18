"""Native PySide6 published-results and draft-result-entry screen (Phase 5)."""
from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import i18n, student_service
from app.ai import results_service

RESULT_HEADERS = ("ID", "Student", "Exam", "Date", "Subject", "Marks", "Percent", "Grade")


class ResultsWidget(QWidget):
    """View PUBLISHED results and prepare DRAFT result entries for approval."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._results: list[dict[str, Any]] = []
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.student_label = QLabel()
        self.student_combo = QComboBox()
        self._loading_students = False
        self.student_combo.currentIndexChanged.connect(self._on_student_changed)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.student_label)
        top.addWidget(self.student_combo, 1)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        self.table = QTableWidget(0, len(RESULT_HEADERS))
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        # Draft entry (DRAFT only; publishing is a separate administrator action)
        self.entry_group = QGroupBox()
        form = QFormLayout(self.entry_group)
        self.enrollment_input = QLineEdit()
        self.exam_title_input = QLineEdit()
        self.exam_date_input = QLineEdit(date.today().isoformat())
        self.subject_input = QLineEdit()
        self.total_input = QLineEdit("100")
        self.marks_input = QLineEdit()
        self.grade_input = QLineEdit()
        self.labels: dict[str, QLabel] = {}
        for key, widget in (
            ("Enrollment ID", self.enrollment_input),
            ("Exam title", self.exam_title_input),
            ("Exam date", self.exam_date_input),
            ("Subject", self.subject_input),
            ("Total marks", self.total_input),
            ("Marks obtained", self.marks_input),
            ("Grade", self.grade_input),
        ):
            lbl = QLabel()
            self.labels[key] = lbl
            form.addRow(lbl, widget)
        self.save_draft_btn = QPushButton()
        self.save_draft_btn.clicked.connect(self.save_draft)
        form.addRow("", self.save_draft_btn)
        root.addWidget(self.entry_group)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.retranslate()
        self.refresh()

    def retranslate(self) -> None:
        self.student_label.setText(i18n.t("Student"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in RESULT_HEADERS])
        self.entry_group.setTitle(i18n.t("Draft result entry"))
        for key, lbl in self.labels.items():
            lbl.setText(i18n.t(key))
        self.save_draft_btn.setText(i18n.t("Prepare result draft"))

    def _load_students(self) -> None:
        current = self.student_combo.currentData()
        self._loading_students = True
        try:
            self.student_combo.clear()
            try:
                students = student_service.search_students("", include_inactive=False)[:200]
            except Exception:  # noqa: BLE001 -- keep the widget usable if the DB is unavailable
                students = []
            for s in students:
                name = f"{s.first_name} {s.last_name or ''}".strip()
                self.student_combo.addItem(f"{s.student_code} — {name}", s.student_id)
            if current is not None:
                idx = self.student_combo.findData(current)
                if idx >= 0:
                    self.student_combo.setCurrentIndex(idx)
        finally:
            self._loading_students = False

    def _on_student_changed(self, _index: int) -> None:
        if not self._loading_students:
            self._refresh_results()

    def refresh(self) -> None:
        self._load_students()
        self._refresh_results()

    def _refresh_results(self) -> None:
        student_id = self.student_combo.currentData()
        self.table.setRowCount(0)
        self._results = []
        if student_id is None:
            self.status_label.setText("")
            return
        try:
            data = results_service.published_results_for_student(int(student_id))
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(str(exc))
            return
        self._results = data.get("results", [])
        self.table.setRowCount(len(self._results))
        for idx, r in enumerate(self._results):
            vals = [
                str(r["result_id"]), str(r.get("program") or r.get("student_code") or ""),
                str(r["exam_title"]), str(r["exam_date"]), str(r.get("subject") or ""),
                f"{r['marks_obtained']}/{r['total_marks']}", f"{r['percent']}%", str(r.get("grade") or ""),
            ]
            for col, val in enumerate(vals):
                self.table.setItem(idx, col, QTableWidgetItem(val))
        if not self._results:
            self.status_label.setText(i18n.t("No published results found."))
        else:
            self.status_label.setText("")

    def save_draft(self) -> None:
        try:
            enrollment_id = int(self.enrollment_input.text().strip())
        except ValueError:
            QMessageBox.warning(self, i18n.t("Published results"), i18n.t("Enrollment ID must be a number."))
            return
        try:
            res = results_service.create_result_draft(
                enrollment_id=enrollment_id,
                exam_title=self.exam_title_input.text().strip(),
                exam_date=self.exam_date_input.text().strip(),
                total_marks=self.total_input.text().strip(),
                marks_obtained=self.marks_input.text().strip(),
                subject=self.subject_input.text().strip() or None,
                grade=self.grade_input.text().strip() or None,
                actor="desktop_operator",
                publish=False,
            )
        except (results_service.ResultsError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Published results"), str(exc))
            return
        self.status_label.setText(
            i18n.t("Draft saved (not sent).") + f" result_id={res['result_id']} status={res['status']}"
        )
        for widget in (self.exam_title_input, self.marks_input, self.subject_input, self.grade_input):
            widget.clear()
        self.refresh()
