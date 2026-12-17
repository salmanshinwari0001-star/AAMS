"""PySide6 teacher reports window: 15 reports with formula display, CSV, PDF and print export."""
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from sqlalchemy.exc import SQLAlchemyError

from app import i18n
from app import payroll_service as payroll
from app import teacher_reports as reports
from app import teacher_service as svc

REPORT_CODES = [code for code, _ in reports.REPORT_DEFINITIONS]


class TeacherReportsWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1040, 640)
        self.current_report = None
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.report_label = QLabel()
        top.addWidget(self.report_label)
        self.report_combo = QComboBox()
        for code, _title in reports.REPORT_DEFINITIONS:
            self.report_combo.addItem("", code)
        self.report_combo.currentIndexChanged.connect(self.update_params)
        top.addWidget(self.report_combo, 1)
        self.period_label = QLabel()
        top.addWidget(self.period_label)
        self.period_combo = QComboBox()
        top.addWidget(self.period_combo, 1)
        self.teacher_label = QLabel()
        top.addWidget(self.teacher_label)
        self.teacher_combo = QComboBox()
        top.addWidget(self.teacher_combo, 1)
        root.addLayout(top)

        buttons = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (
            ("Run report", self.run_report),
            ("Export CSV", self.export_csv),
            ("Export PDF", self.export_pdf),
            ("Print", self.print_report),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            buttons.addWidget(button)
            self.action_buttons[label] = button
        buttons.addStretch(1)
        root.addLayout(buttons)

        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        root.addWidget(self.status_label)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher reports"))
        self.report_label.setText(i18n.t("Report"))
        self.period_label.setText(i18n.t("Period"))
        self.teacher_label.setText(i18n.t("Teacher"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self._load_params()
        self.update_params()

    def _load_params(self):
        self.period_combo.blockSignals(True)
        self.teacher_combo.blockSignals(True)
        self.period_combo.clear()
        self.period_combo.addItem(i18n.t("All"), None)
        for period in payroll.list_periods():
            self.period_combo.addItem(f"{period.period_start} .. {period.period_end}", period.period_id)
        self.teacher_combo.clear()
        self.teacher_combo.addItem(i18n.t("All"), None)
        for teacher in svc.list_teachers(include_inactive=True):
            label = f"{teacher.teacher_code} — {teacher.first_name} {teacher.last_name or ''}".strip()
            self.teacher_combo.addItem(label, teacher.teacher_id)
        self.period_combo.blockSignals(False)
        self.teacher_combo.blockSignals(False)
        self.report_combo.blockSignals(True)
        for index, (code, title) in enumerate(reports.REPORT_DEFINITIONS):
            self.report_combo.setItemText(index, i18n.t(title))
        self.report_combo.blockSignals(False)

    def update_params(self, *_):
        code = self.report_combo.currentData()
        needs_period = code in (
            "MONTHLY_COMMISSION", "PAYROLL_SUMMARY", "SALARY_REGISTER",
            "SALARY_PAYMENTS", "OUTSTANDING_SALARIES", "SALARY_ADJUSTMENTS",
        )
        needs_teacher = code in ("TEACHER_PROFILE",)
        self.period_combo.setEnabled(needs_period)
        self.teacher_combo.setEnabled(needs_teacher or code in (
            "TEACHER_ASSIGNMENTS", "COMMISSION_RATES", "TEACHER_ATTENDANCE",
            "TEACHER_LEAVES", "MONTHLY_COMMISSION", "SALARY_REGISTER",
            "SALARY_PAYMENTS", "OUTSTANDING_SALARIES", "SALARY_ADJUSTMENTS",
            "TEACHER_WORKLOAD", "QUALIFICATIONS_DOCUMENTS",
        ))

    def run_report(self):
        code = self.report_combo.currentData()
        params = {}
        if code == "TEACHER_PROFILE":
            teacher_id = self.teacher_combo.currentData()
            if teacher_id is None:
                QMessageBox.information(self, i18n.t("Teacher reports"), i18n.t("Choose a teacher first."))
                return
            params["teacher_id"] = teacher_id
        elif code == "MONTHLY_COMMISSION":
            period_id = self.period_combo.currentData()
            if period_id is None:
                QMessageBox.information(self, i18n.t("Teacher reports"), i18n.t("Choose a financial period first."))
                return
            params["period_id"] = period_id
            if self.teacher_combo.currentData() is not None:
                params["teacher_id"] = self.teacher_combo.currentData()
        else:
            if self.period_combo.currentData() is not None and code in ("PAYROLL_SUMMARY", "SALARY_REGISTER",
                                                                        "SALARY_PAYMENTS", "OUTSTANDING_SALARIES",
                                                                        "SALARY_ADJUSTMENTS"):
                params["period_id"] = self.period_combo.currentData()
            if self.teacher_combo.currentData() is not None and code != "PAYROLL_SUMMARY":
                params["teacher_id"] = self.teacher_combo.currentData()
        try:
            report = reports.build_report(code, **params)
        except (reports.ReportError, SQLAlchemyError, svc.TeacherError, payroll.PayrollError) as exc:
            QMessageBox.warning(self, i18n.t("Teacher reports"), str(exc))
            return
        self.current_report = report
        self.table.clear()
        self.table.setColumnCount(len(report["headers"]))
        self.table.setHorizontalHeaderLabels(report["headers"])
        rows = list(report["rows"])
        if report.get("totals"):
            rows.append(report["totals"])
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                self.table.setItem(row_index, column_index, QTableWidgetItem(str(value)))
        status_text = i18n.t("{title}: {count} rows").format(
            title=i18n.t(report["title"]), count=len(report["rows"])
        )
        if report.get("formula"):
            status_text = f"{status_text} — {report['formula']}"
        self.status_label.setText(status_text)

    def export_csv(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export CSV"), "teacher-report.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            reports.export_csv(self.current_report, path)
            QMessageBox.information(self, i18n.t("Teacher reports"), i18n.t("Saved to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Teacher reports"), str(exc))

    def export_pdf(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.t("Export PDF"), "teacher-report.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            reports.export_pdf(self.current_report, path)
            QMessageBox.information(self, i18n.t("Teacher reports"), i18n.t("Saved to {path}").format(path=path))
        except (OSError, RuntimeError, ImportError) as exc:
            QMessageBox.warning(self, i18n.t("Teacher reports"), str(exc))

    def print_report(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        try:
            reports.print_report(self.current_report, self)
        except (RuntimeError, ImportError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Teacher reports"), str(exc))
