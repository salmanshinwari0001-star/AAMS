"""PySide6 financial reports window: 13 traceable reports with formula line, dual dates and exports."""
from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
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

from app import finance_reports as reports
from app import finance_service as fin
from app import i18n


class FinanceReportsWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1080, 660)
        self.current_report = None
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.report_label = QLabel()
        top.addWidget(self.report_label)
        self.report_combo = QComboBox()
        for code, _title in reports.REPORT_DEFINITIONS:
            self.report_combo.addItem("", code)
        self.report_combo.currentIndexChanged.connect(self._update_params)
        top.addWidget(self.report_combo, 1)

        self.start_label = QLabel()
        top.addWidget(self.start_label)
        self.start_date = QDateEdit(calendarPopup=True)
        today = QDate.currentDate()
        self.start_date.setDate(today.addDays(1 - today.day()))
        top.addWidget(self.start_date)

        self.end_label = QLabel()
        top.addWidget(self.end_label)
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(today)
        top.addWidget(self.end_date)

        self.account_label = QLabel()
        top.addWidget(self.account_label)
        self.account_combo = QComboBox()
        top.addWidget(self.account_combo)
        root.addLayout(top)

        bar = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (
            ("Run report", self.run_report),
            ("Export CSV", self.export_csv),
            ("Export PDF", self.export_pdf),
            ("Print", self.print_report),
        ):
            btn = QPushButton(i18n.t(label))
            btn.clicked.connect(handler)
            bar.addWidget(btn)
            self.action_buttons[label] = btn
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Financial reports"))
        self.report_label.setText(i18n.t("Report"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.account_label.setText(i18n.t("Account"))
        for key, btn in self.action_buttons.items():
            btn.setText(i18n.t(key))
        self.report_combo.blockSignals(True)
        for idx, (_code, title) in enumerate(reports.REPORT_DEFINITIONS):
            self.report_combo.setItemText(idx, i18n.t(title))
        self.report_combo.blockSignals(False)
        self._load_accounts()
        self._update_params()

    def _load_accounts(self):
        self.account_combo.clear()
        self.account_combo.addItem(i18n.t("All"), None)
        try:
            for item in fin.list_financial_accounts(include_inactive=True):
                acct = item["account"]
                self.account_combo.addItem(f"{acct.account_name} ({acct.account_type})", acct.account_id)
        except SQLAlchemyError:
            pass

    def _update_params(self, *_):
        code = self.report_combo.currentData()
        needs_range = code in (
            "MONTHLY_COLLECTION", "DISCOUNTS_WAIVERS", "REFUNDS", "EXPENSES",
            "CASH_ACCOUNT_STATEMENT", "BANK_ACCOUNT_STATEMENT",
            "INCOME_EXPENSE_SUMMARY", "FINANCIAL_AUDIT_REPORT",
        )
        needs_day = code == "DAILY_COLLECTION"
        needs_acct = code in ("CASH_ACCOUNT_STATEMENT", "BANK_ACCOUNT_STATEMENT")
        self.start_date.setEnabled(needs_range or needs_day)
        self.end_date.setEnabled(needs_range)
        self.account_combo.setEnabled(needs_acct)

    def run_report(self):
        code = self.report_combo.currentData()
        start_iso = self.start_date.date().toString("yyyy-MM-dd")
        end_iso = self.end_date.date().toString("yyyy-MM-dd")
        kwargs = {}
        if code == "DAILY_COLLECTION":
            kwargs["target_date"] = start_iso
        elif code in ("MONTHLY_COLLECTION", "DISCOUNTS_WAIVERS", "REFUNDS", "EXPENSES",
                      "INCOME_EXPENSE_SUMMARY", "FINANCIAL_AUDIT_REPORT"):
            kwargs["start_date"] = start_iso
            kwargs["end_date"] = end_iso
        elif code in ("CASH_ACCOUNT_STATEMENT", "BANK_ACCOUNT_STATEMENT"):
            kwargs["start_date"] = start_iso
            kwargs["end_date"] = end_iso
            if self.account_combo.currentData() is not None:
                kwargs["account_id"] = self.account_combo.currentData()
        try:
            report = reports.build_report(code, **kwargs)
        except (reports.FinanceReportError, fin.FinanceError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Financial reports"), str(exc))
            return
        self.current_report = report
        self.table.clear()
        self.table.setColumnCount(len(report["headers"]))
        self.table.setHorizontalHeaderLabels(report["headers"])
        rows = list(report["rows"])
        if report.get("totals"):
            rows.append(report["totals"])
        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row):
                self.table.setItem(r_idx, c_idx, QTableWidgetItem(str(val)))
        status = i18n.t("{title}: {count} rows").format(
            title=i18n.t(report["title"]), count=len(report["rows"])
        )
        if report.get("formula"):
            status = f"{status} — {report['formula']}"
        self.status_label.setText(status)

    def export_csv(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export CSV"), "financial-report.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            reports.export_csv(self.current_report, path)
            QMessageBox.information(self, i18n.t("Financial reports"), i18n.t("Saved to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Financial reports"), str(exc))

    def export_pdf(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export PDF"), "financial-report.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            reports.export_pdf(self.current_report, path)
            QMessageBox.information(self, i18n.t("Financial reports"), i18n.t("Saved to {path}").format(path=path))
        except (OSError, RuntimeError, ImportError) as exc:
            QMessageBox.warning(self, i18n.t("Financial reports"), str(exc))

    def print_report(self):
        if self.current_report is None:
            self.run_report()
            if self.current_report is None:
                return
        try:
            reports.print_report(self.current_report, self)
        except (RuntimeError, ImportError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Financial reports"), str(exc))
