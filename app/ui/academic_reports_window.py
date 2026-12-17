"""Academic Reports Center: all 11 reports with CSV, Excel (.xlsx) and PDF exports."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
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
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import academic_reports, i18n
from app.database import SessionLocal
from app.models import Student
from app.ui import theme


class AcademicReportsWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("Academic reports"))
        self.resize(1120, 660)
        self._current_report: dict | None = None
        self._build()
        theme.apply_window_theme(self)
        self._load_students()
        self.run_report()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.report_combo = QComboBox()
        for code, title in academic_reports.ACADEMIC_REPORT_DEFINITIONS:
            self.report_combo.addItem(i18n.t(title), code)
        self.report_combo.currentIndexChanged.connect(self.run_report)
        self.start_edit = QLineEdit(date.today().replace(day=1).isoformat())
        self.end_edit = QLineEdit(date.today().isoformat())
        self.student_combo = QComboBox()
        self.student_combo.addItem(i18n.t("All / none"), None)
        self.run_btn = QPushButton(i18n.t("Run report"))
        self.run_btn.clicked.connect(self.run_report)
        for w in (self.report_combo, self.start_edit, self.end_edit, self.student_combo, self.run_btn):
            controls.addWidget(w)
        root.addLayout(controls)

        self.subtitle_lbl = QLabel("")
        root.addWidget(self.subtitle_lbl)

        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table, 1)

        self.empty_lbl = QLabel(i18n.t("No rows returned for this report."))
        self.empty_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty_lbl)

        exports = QHBoxLayout()
        self.csv_btn = QPushButton(i18n.t("Export CSV"))
        self.csv_btn.clicked.connect(lambda: self._export("csv"))
        self.xlsx_btn = QPushButton(i18n.t("Export Excel"))
        self.xlsx_btn.clicked.connect(lambda: self._export("xlsx"))
        self.pdf_btn = QPushButton(i18n.t("Export PDF"))
        self.pdf_btn.clicked.connect(lambda: self._export("pdf"))
        for b in (self.csv_btn, self.xlsx_btn, self.pdf_btn):
            exports.addWidget(b)
        exports.addStretch()
        root.addLayout(exports)

    def _load_students(self) -> None:
        with SessionLocal() as db:
            for st in db.scalars(select(Student).order_by(Student.student_code)):
                self.student_combo.addItem(f"{st.student_code} — {st.first_name} {st.last_name or ''}".strip(), st.student_id)

    def run_report(self) -> None:
        code = self.report_combo.currentData()
        kwargs: dict = {}
        if code in ("STUDENT_ATTENDANCE_REPORT", "TEACHER_ATTENDANCE_REPORT", "MONTHLY_ATTENDANCE_SUMMARY"):
            kwargs["start_date"] = self.start_edit.text().strip()
            kwargs["end_date"] = self.end_edit.text().strip()
        if code in ("STUDENT_TRANSCRIPT", "STUDENT_ACADEMIC_HISTORY"):
            kwargs["student_id"] = self.student_combo.currentData()
        try:
            rep = academic_reports.build_report(code, **kwargs)
        except (academic_reports.AcademicReportError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Academic reports"), str(exc))
            return
        self._current_report = rep
        self.subtitle_lbl.setText(f"{i18n.t(rep['title'])} — {rep['subtitle']}")
        headers = rep["headers"]
        rows = rep["rows"]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in headers])
        self.table.setRowCount(len(rows))
        self.empty_lbl.setVisible(not rows)
        for r, row_vals in enumerate(rows):
            for c, val in enumerate(row_vals):
                self.table.setItem(r, c, QTableWidgetItem(str(val)))
        self.table.resizeColumnsToContents()

    def _export(self, fmt: str) -> None:
        if not self._current_report:
            return
        ext_map = {"csv": "CSV (*.csv)", "xlsx": "Excel (*.xlsx)", "pdf": "PDF (*.pdf)"}
        default_name = f"{self.report_combo.currentData().lower()}.{fmt}"
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Academic reports"), default_name, ext_map[fmt])
        if not path:
            return
        try:
            if fmt == "csv":
                academic_reports.export_csv(self._current_report, path)
            elif fmt == "xlsx":
                academic_reports.export_xlsx(self._current_report, path)
            else:
                academic_reports.export_pdf(self._current_report, path)
            QMessageBox.information(self, i18n.t("Academic reports"), f"{i18n.t('Saved')}: {path}")
        except (academic_reports.AcademicReportError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Academic reports"), str(exc))

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Academic reports"))
        self.run_btn.setText(i18n.t("Run report"))
        self.csv_btn.setText(i18n.t("Export CSV"))
        self.xlsx_btn.setText(i18n.t("Export Excel"))
        self.pdf_btn.setText(i18n.t("Export PDF"))
        self.empty_lbl.setText(i18n.t("No rows returned for this report."))
