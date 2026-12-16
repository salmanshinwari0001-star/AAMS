"""Read-only Center Financial Overview for daily/monthly/custom date ranges."""
from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app import i18n
from app.finance_service import FinanceError, _afn, financial_summary
from app.ui.finance_transactions_window import FinanceTransactionsWindow

FIELD_KEYS = (
    ("fee_income_minor", "Confirmed fee payments"),
    ("refunds_minor", "Paid refunds"),
    ("other_income_minor", "Other income"),
    ("expenses_minor", "Approved expenses"),
    ("salary_recognized_minor", "Approved teacher salary"),
    ("profit_loss_minor", "Net profit / loss"),
    ("cash_bank_balance_minor", "Combined cash + bank balance"),
)


class FinanceWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(520, 320)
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
        buttons = QHBoxLayout()
        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self.refresh)
        buttons.addWidget(self.refresh_button)
        self.transactions_button = QPushButton()
        self.transactions_button.clicked.connect(self.open_transactions)
        buttons.addWidget(self.transactions_button)
        root.addLayout(buttons)
        self.labels = {}
        self.title_labels = {}
        for key, title in FIELD_KEYS:
            title_label = QLabel()
            self.title_labels[key] = title_label
            label = QLabel("—")
            self.labels[key] = label
            root.addWidget(title_label)
            root.addWidget(label)
        self.retranslate()

    def open_transactions(self):
        self.transactions_window = FinanceTransactionsWindow(self)
        self.transactions_window.show()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Center Financial Overview"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.refresh_button.setText(i18n.t("Refresh report"))
        self.transactions_button.setText(i18n.t("Manage transactions…"))
        for key, title in FIELD_KEYS:
            self.title_labels[key].setText(i18n.t(title))
        if hasattr(self, "transactions_window") and self.transactions_window is not None:
            self.transactions_window.retranslate()
        self.refresh()

    def refresh(self):
        start = self.start_date.date().toString("yyyy-MM-dd")
        end = self.end_date.date().toString("yyyy-MM-dd")
        try:
            values = financial_summary(start, end)
        except FinanceError as exc:
            QMessageBox.warning(self, i18n.t("Financial report"), str(exc))
            return
        for key, label in self.labels.items():
            label.setText(f"{_afn(values[key]):,.2f} AFN")
