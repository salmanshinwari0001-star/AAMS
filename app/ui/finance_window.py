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

from app.finance_service import FinanceError, _afn, financial_summary


class FinanceWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Center Financial Overview")
        self.resize(520, 320)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.start_date = QDateEdit(calendarPopup=True)
        self.end_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.end_date.setDate(QDate.currentDate())
        form.addRow("From", self.start_date)
        form.addRow("Through", self.end_date)
        root.addLayout(form)
        buttons = QHBoxLayout()
        refresh = QPushButton("Refresh report")
        refresh.clicked.connect(self.refresh)
        buttons.addWidget(refresh)
        root.addLayout(buttons)
        self.labels = {}
        for key, title in (
            ("fee_income_minor", "Confirmed fee payments"),
            ("refunds_minor", "Paid refunds"),
            ("other_income_minor", "Other income"),
            ("expenses_minor", "Approved expenses"),
            ("salary_recognized_minor", "Approved teacher salary"),
            ("profit_loss_minor", "Net profit / loss"),
            ("cash_bank_balance_minor", "Combined cash + bank balance"),
        ):
            label = QLabel("—")
            self.labels[key] = label
            root.addWidget(QLabel(title))
            root.addWidget(label)
        self.refresh()

    def refresh(self):
        start = self.start_date.date().toString("yyyy-MM-dd")
        end = self.end_date.date().toString("yyyy-MM-dd")
        try:
            values = financial_summary(start, end)
        except FinanceError as exc:
            QMessageBox.warning(self, "Financial report", str(exc))
            return
        for key, label in self.labels.items():
            label.setText(f"{_afn(values[key]):,.2f} AFN")
