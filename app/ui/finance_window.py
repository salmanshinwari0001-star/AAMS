"""Read-only Center Financial Overview for daily/monthly/custom date ranges."""
from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app import calendar_utils, i18n
from app.finance_service import FinanceError, _afn, financial_summary
from app.ui.finance_reports_window import FinanceReportsWindow
from app.ui.finance_transactions_window import FinanceTransactionsWindow

FIELD_KEYS = (
    ("total_charges_minor", "Total charges billed (memo)"),
    ("total_discounts_minor", "Total discounts / waivers (memo)"),
    ("cash_collected_minor", "Cash fee payments collected"),
    ("bank_collected_minor", "Bank fee payments collected"),
    ("other_method_collected_minor", "Mobile / other fee payments"),
    ("unallocated_credit_minor", "Unallocated student credits"),
    ("fee_income_minor", "Confirmed fee payments"),
    ("refunds_minor", "Paid refunds"),
    ("other_income_minor", "Other income"),
    ("expenses_minor", "Approved expenses"),
    ("salary_recognized_minor", "Approved teacher salary"),
    ("salary_paid_minor", "Teacher salary paid"),
    ("net_cash_movement_minor", "Net cash movement (excl. transfers)"),
    ("cash_bank_balance_minor", "Combined cash + bank balance"),
    ("profit_loss_minor", "Net profit / loss"),
)


class FinanceWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(680, 520)
        root = QVBoxLayout(self)
        self.form = QFormLayout()
        self.start_date = QDateEdit(calendarPopup=True)
        self.end_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.end_date.setDate(QDate.currentDate())
        self.start_label = QLabel()
        self.end_label = QLabel()
        self.form.addRow(self.start_label, self.start_date)
        self.form.addRow(self.end_label, self.end_date)
        root.addLayout(self.form)
        self.dual_date_label = QLabel()
        root.addWidget(self.dual_date_label)
        buttons = QHBoxLayout()
        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self.refresh)
        buttons.addWidget(self.refresh_button)
        self.transactions_button = QPushButton()
        self.transactions_button.clicked.connect(self.open_transactions)
        buttons.addWidget(self.transactions_button)
        self.reports_button = QPushButton()
        self.reports_button.clicked.connect(self.open_reports)
        buttons.addWidget(self.reports_button)
        root.addLayout(buttons)

        grid = QGridLayout()
        self.labels = {}
        self.title_labels = {}
        for row_idx, (key, _title) in enumerate(FIELD_KEYS):
            title_label = QLabel()
            self.title_labels[key] = title_label
            label = QLabel("—")
            self.labels[key] = label
            grid.addWidget(title_label, row_idx, 0)
            grid.addWidget(label, row_idx, 1)
        root.addLayout(grid)
        self.policy_label = QLabel()
        self.policy_label.setWordWrap(True)
        root.addWidget(self.policy_label)
        self.retranslate()

    def open_transactions(self):
        self.transactions_window = FinanceTransactionsWindow(self)
        self.transactions_window.show()

    def open_reports(self):
        self.reports_window = FinanceReportsWindow(self)
        self.reports_window.show()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Center Financial Overview"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.refresh_button.setText(i18n.t("Refresh report"))
        self.transactions_button.setText(i18n.t("Manage transactions…"))
        self.reports_button.setText(i18n.t("Financial reports"))
        for key, title in FIELD_KEYS:
            self.title_labels[key].setText(i18n.t(title))
        self.policy_label.setText(
            i18n.t("P&L = Fee income + Other income - Refunds - Approved expenses - Approved teacher salary. Cash balance is not profit.")
        )
        if hasattr(self, "transactions_window") and self.transactions_window is not None:
            self.transactions_window.retranslate()
        if hasattr(self, "reports_window") and self.reports_window is not None:
            self.reports_window.retranslate()
        self.refresh()

    def refresh(self):
        start = self.start_date.date().toString("yyyy-MM-dd")
        end = self.end_date.date().toString("yyyy-MM-dd")
        self.dual_date_label.setText(
            f"{calendar_utils.format_dual_date(start)}  →  {calendar_utils.format_dual_date(end)}"
        )
        try:
            values = financial_summary(start, end)
        except FinanceError as exc:
            QMessageBox.warning(self, i18n.t("Financial report"), str(exc))
            return
        for key, label in self.labels.items():
            label.setText(f"{_afn(values[key]):,.2f} AFN")
