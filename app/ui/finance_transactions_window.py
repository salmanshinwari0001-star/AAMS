"""PySide6 full financial transactions window: expenses, other income, accounts,
transfers, cash movements, fee receipt reconciliation and refunds."""
from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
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
from sqlalchemy.exc import SQLAlchemyError

from app import finance_service as fin
from app import i18n

EXPENSE_STATUS_LABELS = {"DRAFT": "Draft", "APPROVED": "Approved", "VOID": "Void"}
INCOME_STATUS_LABELS = {"PENDING": "Pending", "CONFIRMED": "Confirmed", "VOID": "Void"}
REFUND_STATUS_LABELS = {
    "PENDING": "Pending", "APPROVED": "Approved", "REJECTED": "Rejected",
    "PAID": "Paid", "VOID": "Void",
}
ACCOUNT_TYPE_LABELS = {"CASH": "Cash", "BANK": "Bank"}
PAYMENT_METHOD_LABELS = {"CASH": "Cash", "BANK": "Bank", "MOBILE": "Mobile", "OTHER": "Other"}
MOVEMENT_SOURCE_LABELS = {
    "PAYMENT": "Fee payment",
    "OTHER_INCOME": "Other income",
    "EXPENSE": "Expense",
    "SALARY": "Salary",
    "REFUND": "Refund",
    "TRANSFER": "Transfer",
}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _fmt_afn(puls: int) -> str:
    return f"{fin._afn(puls):,.2f}"


def _now_iso_timestamp() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _make_buttons(dialog: QDialog, form: QFormLayout) -> None:
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
    buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)


class _ExpenseDialog(QDialog):
    def __init__(self, parent, categories, courses):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("New expense"))
        self.setMinimumWidth(440)
        form = QFormLayout(self)

        self.category_combo = QComboBox()
        for cat in categories:
            self.category_combo.addItem(f"{cat.code} — {cat.name}", cat.category_id)
        form.addRow(i18n.t("Category"), self.category_combo)

        self.date_edit = QDateEdit(calendarPopup=True)
        self.date_edit.setDate(QDate.currentDate())
        form.addRow(i18n.t("Date"), self.date_edit)

        self.amount_edit = QLineEdit()
        form.addRow(i18n.t("Amount (AFN)"), self.amount_edit)

        self.description_edit = QLineEdit()
        form.addRow(i18n.t("Description"), self.description_edit)

        self.recipient_edit = QLineEdit()
        form.addRow(i18n.t("Recipient"), self.recipient_edit)

        self.course_combo = QComboBox()
        self.course_combo.addItem(i18n.t("None"), None)
        for course in courses:
            self.course_combo.addItem(f"{course.course_code} — {course.course_name}", course.course_id)
        form.addRow(i18n.t("Course (optional)"), self.course_combo)

        self.status_combo = QComboBox()
        self.status_combo.addItem(i18n.t("Approved"), "APPROVED")
        self.status_combo.addItem(i18n.t("Draft"), "DRAFT")
        form.addRow(i18n.t("Status"), self.status_combo)
        _make_buttons(self, form)

    def values(self):
        return {
            "category_id": self.category_combo.currentData(),
            "incurred_on": self.date_edit.date().toString("yyyy-MM-dd"),
            "amount": self.amount_edit.text().strip(),
            "description": self.description_edit.text().strip(),
            "recipient_name": self.recipient_edit.text().strip() or None,
            "course_id": self.course_combo.currentData(),
            "status": self.status_combo.currentData(),
        }


class _ExpenseCategoriesDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Expense categories"))
        self.resize(520, 380)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        add_btn = QPushButton(i18n.t("Add category"))
        add_btn.clicked.connect(self.add_category)
        bar.addWidget(add_btn)
        toggle_btn = QPushButton(i18n.t("Toggle active"))
        toggle_btn.clicked.connect(self.toggle_active)
        bar.addWidget(toggle_btn)
        bar.addStretch(1)
        layout.addLayout(bar)
        self.table = _table([i18n.t("Code"), i18n.t("Name"), i18n.t("Status")])
        layout.addWidget(self.table, 1)
        close_btn = QPushButton(i18n.t("Close"))
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)
        self._rows = []
        self.refresh()

    def refresh(self):
        self._rows = fin.list_expense_categories(include_inactive=True)
        self.table.setRowCount(len(self._rows))
        for idx, cat in enumerate(self._rows):
            code_item = QTableWidgetItem(cat.code)
            code_item.setData(Qt.UserRole, cat.category_id)
            self.table.setItem(idx, 0, code_item)
            self.table.setItem(idx, 1, QTableWidgetItem(cat.name))
            self.table.setItem(idx, 2, QTableWidgetItem(i18n.t("Active" if cat.is_active else "Inactive")))

    def add_category(self):
        code, ok = QInputDialog.getText(self, i18n.t("Add category"), i18n.t("Code"))
        if not ok or not code.strip():
            return
        name, ok = QInputDialog.getText(self, i18n.t("Add category"), i18n.t("Name"))
        if not ok or not name.strip():
            return
        try:
            fin.create_expense_category(code, name)
            self.refresh()
        except (fin.FinanceError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def toggle_active(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._rows):
            return
        cat = self._rows[row]
        try:
            fin.set_expense_category_active(cat.category_id, not bool(cat.is_active))
            self.refresh()
        except (fin.FinanceError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))


class _OtherIncomeDialog(QDialog):
    def __init__(self, parent, accounts):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Record other income"))
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.category_edit = QLineEdit()
        form.addRow(i18n.t("Category"), self.category_edit)

        self.amount_edit = QLineEdit()
        form.addRow(i18n.t("Amount (AFN)"), self.amount_edit)

        self.account_combo = QComboBox()
        for entry in accounts:
            acc = entry["account"]
            self.account_combo.addItem(
                f"{acc.account_name} ({i18n.t(ACCOUNT_TYPE_LABELS[acc.account_type])}) — {_fmt_afn(entry['balance_minor'])} AFN",
                acc.account_id,
            )
        form.addRow(i18n.t("Account"), self.account_combo)

        self.timestamp_edit = QLineEdit(_now_iso_timestamp())
        form.addRow(i18n.t("Date / time (ISO)"), self.timestamp_edit)

        self.description_edit = QLineEdit()
        form.addRow(i18n.t("Description"), self.description_edit)
        _make_buttons(self, form)

    def values(self):
        return {
            "category": self.category_edit.text().strip(),
            "amount": self.amount_edit.text().strip(),
            "account_id": self.account_combo.currentData(),
            "received_at": self.timestamp_edit.text().strip(),
            "description": self.description_edit.text().strip() or None,
        }


class _AccountDialog(QDialog):
    def __init__(self, parent, account=None, lock_opening: bool = False):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Edit account" if account else "New account"))
        self.setMinimumWidth(400)
        form = QFormLayout(self)

        self.name_edit = QLineEdit(account.account_name if account else "")
        form.addRow(i18n.t("Account name"), self.name_edit)

        self.type_combo = QComboBox()
        for code, key in ACCOUNT_TYPE_LABELS.items():
            self.type_combo.addItem(i18n.t(key), code)
        if account:
            idx = self.type_combo.findData(account.account_type)
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
        self.type_combo.setEnabled(not lock_opening)
        form.addRow(i18n.t("Account type"), self.type_combo)

        opening_text = str(fin._afn(account.opening_balance_minor)) if account else "0.00"
        self.opening_edit = QLineEdit(opening_text)
        self.opening_edit.setEnabled(not lock_opening)
        form.addRow(i18n.t("Opening balance (AFN)"), self.opening_edit)

        self.date_edit = QDateEdit(calendarPopup=True)
        parsed = QDate.fromString(account.opening_date, "yyyy-MM-dd") if account else QDate()
        self.date_edit.setDate(parsed if parsed.isValid() else QDate.currentDate())
        self.date_edit.setEnabled(not lock_opening)
        form.addRow(i18n.t("Opening date"), self.date_edit)

        self.active_check = QCheckBox(i18n.t("Active"))
        self.active_check.setChecked(bool(account.is_active) if account else True)
        if account is not None:
            form.addRow(i18n.t("Status"), self.active_check)
        if lock_opening:
            note = QLabel(i18n.t("Opening values are locked because a financial period has been closed."))
            note.setWordWrap(True)
            form.addRow(note)
        _make_buttons(self, form)

    def values(self):
        return {
            "account_name": self.name_edit.text().strip(),
            "account_type": self.type_combo.currentData(),
            "opening_balance": self.opening_edit.text().strip(),
            "opening_date": self.date_edit.date().toString("yyyy-MM-dd"),
            "is_active": self.active_check.isChecked(),
        }


class _TransferDialog(QDialog):
    def __init__(self, parent, accounts):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Transfer between accounts"))
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.from_combo = QComboBox()
        self.to_combo = QComboBox()
        for entry in accounts:
            acc = entry["account"]
            label = f"{acc.account_name} — {_fmt_afn(entry['balance_minor'])} AFN"
            self.from_combo.addItem(label, acc.account_id)
            self.to_combo.addItem(label, acc.account_id)
        if self.to_combo.count() > 1:
            self.to_combo.setCurrentIndex(1)
        form.addRow(i18n.t("From account"), self.from_combo)
        form.addRow(i18n.t("To account"), self.to_combo)

        self.amount_edit = QLineEdit()
        form.addRow(i18n.t("Amount (AFN)"), self.amount_edit)

        self.timestamp_edit = QLineEdit(_now_iso_timestamp())
        form.addRow(i18n.t("Date / time (ISO)"), self.timestamp_edit)
        _make_buttons(self, form)

    def values(self):
        return {
            "from_account_id": self.from_combo.currentData(),
            "to_account_id": self.to_combo.currentData(),
            "amount": self.amount_edit.text().strip(),
            "occurred_at": self.timestamp_edit.text().strip(),
        }


class _PayExpenseDialog(QDialog):
    def __init__(self, parent, accounts, remaining_minor: int):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Pay expense"))
        self.setMinimumWidth(420)
        form = QFormLayout(self)

        self.account_combo = QComboBox()
        for entry in accounts:
            acc = entry["account"]
            self.account_combo.addItem(
                f"{acc.account_name} — {_fmt_afn(entry['balance_minor'])} AFN",
                acc.account_id,
            )
        form.addRow(i18n.t("Account"), self.account_combo)

        self.amount_edit = QLineEdit(str(fin._afn(remaining_minor)))
        form.addRow(i18n.t("Amount (AFN)"), self.amount_edit)

        self.method_combo = QComboBox()
        for code, key in PAYMENT_METHOD_LABELS.items():
            self.method_combo.addItem(i18n.t(key), code)
        form.addRow(i18n.t("Method"), self.method_combo)

        self.timestamp_edit = QLineEdit(_now_iso_timestamp())
        form.addRow(i18n.t("Date / time (ISO)"), self.timestamp_edit)
        _make_buttons(self, form)

    def values(self):
        return {
            "account_id": self.account_combo.currentData(),
            "amount": self.amount_edit.text().strip(),
            "method": self.method_combo.currentData(),
            "paid_at": self.timestamp_edit.text().strip(),
        }


class FinanceTransactionsWindow(QDialog):
    """Full management UI for expenses, other income, accounts, movements and refunds."""

    TAB_KEYS: ClassVar[tuple[str, ...]] = (
        "Expenses",
        "Other income",
        "Accounts & transfers",
        "Cash movements",
        "Fee reconciliation",
        "Refunds",
    )
    EXPENSE_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Date", "Category", "Description", "Recipient", "Course",
        "Amount (AFN)", "Paid", "Balance", "Status",
    )
    INCOME_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Date", "Category", "Account", "Amount (AFN)", "Description", "Status",
    )
    ACCOUNT_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Account name", "Account type", "Opening balance (AFN)",
        "Opening date", "Total in", "Total out", "Current balance", "Status",
    )
    MOVEMENT_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Date", "Account", "Direction", "Amount (AFN)", "Source",
        "Source ID", "Transfer group", "Status", "Reason",
    )
    RECONCILE_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Receipt", "Student code", "Student", "Date", "Method", "Amount (AFN)",
    )
    REFUND_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Receipt", "Student code", "Student", "Amount (AFN)", "Status",
        "Account", "Paid at", "Reason",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1140, 680)
        self._expenses: list[dict] = []
        self._incomes: list[dict] = []
        self._accounts: list[dict] = []
        self._movements: list[dict] = []
        self._unreconciled: list[dict] = []
        self._refunds: list[dict] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.start_label = QLabel()
        self.start_date = QDateEdit(calendarPopup=True)
        self.start_date.setDate(QDate.currentDate().addDays(1 - QDate.currentDate().day()))
        self.start_date.dateChanged.connect(self.refresh)
        top.addWidget(self.start_label)
        top.addWidget(self.start_date)

        self.end_label = QLabel()
        self.end_date = QDateEdit(calendarPopup=True)
        self.end_date.setDate(QDate.currentDate())
        self.end_date.dateChanged.connect(self.refresh)
        top.addWidget(self.end_label)
        top.addWidget(self.end_date)

        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self.refresh)
        top.addWidget(self.refresh_button)
        top.addStretch(1)
        root.addLayout(top)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # 1. Expenses
        exp_page = QWidget()
        exp_layout = QVBoxLayout(exp_page)
        exp_bar = QHBoxLayout()
        self.exp_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("New expense", self.new_expense),
            ("Approve expense", self.approve_expense),
            ("Pay expense", self.pay_expense),
            ("Void expense", self.void_expense),
            ("Expense categories", self.manage_categories),
            ("Export CSV", self.export_expenses_csv),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            exp_bar.addWidget(btn)
            self.exp_buttons[key] = btn
        exp_bar.addStretch(1)
        exp_layout.addLayout(exp_bar)
        self.exp_table = _table(list(self.EXPENSE_HEADERS))
        exp_layout.addWidget(self.exp_table, 1)
        self.exp_summary = QLabel()
        exp_layout.addWidget(self.exp_summary)
        self.tabs.addTab(exp_page, "")

        # 2. Other income
        inc_page = QWidget()
        inc_layout = QVBoxLayout(inc_page)
        inc_bar = QHBoxLayout()
        self.inc_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("Record other income", self.new_income),
            ("Void income", self.void_income),
            ("Export CSV", self.export_income_csv),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            inc_bar.addWidget(btn)
            self.inc_buttons[key] = btn
        inc_bar.addStretch(1)
        inc_layout.addLayout(inc_bar)
        self.inc_table = _table(list(self.INCOME_HEADERS))
        inc_layout.addWidget(self.inc_table, 1)
        self.inc_summary = QLabel()
        inc_layout.addWidget(self.inc_summary)
        self.tabs.addTab(inc_page, "")

        # 3. Accounts & transfers
        acc_page = QWidget()
        acc_layout = QVBoxLayout(acc_page)
        acc_bar = QHBoxLayout()
        self.acc_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("New account", self.new_account),
            ("Edit account", self.edit_account),
            ("Toggle active", self.toggle_account),
            ("Transfer between accounts", self.transfer_accounts),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            acc_bar.addWidget(btn)
            self.acc_buttons[key] = btn
        acc_bar.addStretch(1)
        acc_layout.addLayout(acc_bar)
        self.acc_table = _table(list(self.ACCOUNT_HEADERS))
        acc_layout.addWidget(self.acc_table, 1)
        self.acc_summary = QLabel()
        acc_layout.addWidget(self.acc_summary)
        self.tabs.addTab(acc_page, "")

        # 4. Cash movements
        mov_page = QWidget()
        mov_layout = QVBoxLayout(mov_page)
        mov_bar = QHBoxLayout()
        self.mov_account_label = QLabel()
        self.mov_account_filter = QComboBox()
        self.mov_account_filter.currentIndexChanged.connect(self._refresh_movements)
        mov_bar.addWidget(self.mov_account_label)
        mov_bar.addWidget(self.mov_account_filter)

        self.mov_source_label = QLabel()
        self.mov_source_filter = QComboBox()
        self.mov_source_filter.addItem("", None)
        for code in MOVEMENT_SOURCE_LABELS:
            self.mov_source_filter.addItem("", code)
        self.mov_source_filter.currentIndexChanged.connect(self._refresh_movements)
        mov_bar.addWidget(self.mov_source_label)
        mov_bar.addWidget(self.mov_source_filter)

        self.mov_export_button = QPushButton()
        self.mov_export_button.clicked.connect(self.export_movements_csv)
        mov_bar.addWidget(self.mov_export_button)
        mov_bar.addStretch(1)
        mov_layout.addLayout(mov_bar)
        self.mov_table = _table(list(self.MOVEMENT_HEADERS))
        mov_layout.addWidget(self.mov_table, 1)
        self.mov_summary = QLabel()
        mov_layout.addWidget(self.mov_summary)
        self.tabs.addTab(mov_page, "")

        # 5. Fee reconciliation
        rec_page = QWidget()
        rec_layout = QVBoxLayout(rec_page)
        rec_bar = QHBoxLayout()
        self.reconcile_button = QPushButton()
        self.reconcile_button.clicked.connect(self.reconcile_selected_payment)
        rec_bar.addWidget(self.reconcile_button)
        rec_bar.addStretch(1)
        rec_layout.addLayout(rec_bar)
        self.rec_table = _table(list(self.RECONCILE_HEADERS))
        rec_layout.addWidget(self.rec_table, 1)
        self.rec_summary = QLabel()
        rec_layout.addWidget(self.rec_summary)
        self.tabs.addTab(rec_page, "")

        # 6. Refunds
        ref_page = QWidget()
        ref_layout = QVBoxLayout(ref_page)
        ref_bar = QHBoxLayout()
        self.ref_buttons: dict[str, QPushButton] = {}
        for key, handler in (
            ("Request refund", self.request_refund),
            ("Approve & pay refund", self.approve_refund),
            ("Reject refund", self.reject_refund),
        ):
            btn = QPushButton()
            btn.clicked.connect(handler)
            ref_bar.addWidget(btn)
            self.ref_buttons[key] = btn
        ref_bar.addStretch(1)
        ref_layout.addLayout(ref_bar)
        self.ref_table = _table(list(self.REFUND_HEADERS))
        ref_layout.addWidget(self.ref_table, 1)
        self.tabs.addTab(ref_page, "")

        self.retranslate()

    def _date_range(self) -> tuple[str, str]:
        return (
            self.start_date.date().toString("yyyy-MM-dd"),
            self.end_date.date().toString("yyyy-MM-dd"),
        )

    def _sync_account_filter(self):
        selected = self.mov_account_filter.currentData()
        self.mov_account_filter.blockSignals(True)
        self.mov_account_filter.clear()
        self.mov_account_filter.addItem(i18n.t("All accounts"), None)
        for entry in self._accounts:
            acc = entry["account"]
            self.mov_account_filter.addItem(acc.account_name, acc.account_id)
        if selected is not None:
            idx = self.mov_account_filter.findData(selected)
            if idx >= 0:
                self.mov_account_filter.setCurrentIndex(idx)
        self.mov_account_filter.blockSignals(False)

    def retranslate(self):
        self.setWindowTitle(i18n.t("Financial transactions"))
        self.start_label.setText(i18n.t("From"))
        self.end_label.setText(i18n.t("Through"))
        self.refresh_button.setText(i18n.t("Refresh"))
        for mapping in (self.exp_buttons, self.inc_buttons, self.acc_buttons, self.ref_buttons):
            for key, button in mapping.items():
                button.setText(i18n.t(key))
        self.mov_account_label.setText(i18n.t("Account"))
        self.mov_source_label.setText(i18n.t("Source"))
        self.mov_export_button.setText(i18n.t("Export CSV"))
        self.reconcile_button.setText(i18n.t("Link to account…"))
        for idx, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(idx, i18n.t(key))
        self.exp_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.EXPENSE_HEADERS])
        self.inc_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.INCOME_HEADERS])
        self.acc_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.ACCOUNT_HEADERS])
        self.mov_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.MOVEMENT_HEADERS])
        self.rec_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.RECONCILE_HEADERS])
        self.ref_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.REFUND_HEADERS])
        if self.mov_source_filter.count():
            self.mov_source_filter.setItemText(0, i18n.t("All sources"))
            for idx in range(1, self.mov_source_filter.count()):
                code = self.mov_source_filter.itemData(idx)
                if code:
                    self.mov_source_filter.setItemText(idx, i18n.t(MOVEMENT_SOURCE_LABELS[code]))
        self.refresh()

    def refresh(self, *_):
        self._refresh_accounts()
        self._refresh_expenses()
        self._refresh_incomes()
        self._refresh_movements()
        self._refresh_reconciliation()
        self._refresh_refunds()
        parent = self.parent()
        if parent is not None and hasattr(parent, "refresh"):
            from contextlib import suppress
            with suppress(Exception):
                if parent.__class__.__name__ == "FinanceWindow":
                    parent.refresh()

    def _refresh_accounts(self):
        self._accounts = fin.list_financial_accounts(include_inactive=True)
        self._sync_account_filter()
        self.acc_table.setRowCount(len(self._accounts))
        cash_total = 0
        bank_total = 0
        for row_idx, entry in enumerate(self._accounts):
            acc = entry["account"]
            bal = entry["balance_minor"]
            if acc.is_active:
                if acc.account_type == "CASH":
                    cash_total += bal
                else:
                    bank_total += bal
            id_item = QTableWidgetItem(str(acc.account_id))
            id_item.setData(Qt.UserRole, acc.account_id)
            values = [
                acc.account_name,
                i18n.t(ACCOUNT_TYPE_LABELS.get(acc.account_type, acc.account_type)),
                _fmt_afn(acc.opening_balance_minor),
                acc.opening_date,
                _fmt_afn(entry["incoming_minor"]),
                _fmt_afn(entry["outgoing_minor"]),
                _fmt_afn(bal),
                i18n.t("Active" if acc.is_active else "Inactive"),
            ]
            self.acc_table.setItem(row_idx, 0, id_item)
            for col, value in enumerate(values, start=1):
                self.acc_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.acc_summary.setText(
            f"{i18n.t('Cash')}: {_fmt_afn(cash_total)} AFN  |  "
            f"{i18n.t('Bank')}: {_fmt_afn(bank_total)} AFN  |  "
            f"{i18n.t('Combined cash + bank balance')}: {_fmt_afn(cash_total + bank_total)} AFN"
        )

    def _refresh_expenses(self):
        start, end = self._date_range()
        self._expenses = fin.list_expenses(start_date=start, end_date=end)
        self.exp_table.setRowCount(len(self._expenses))
        approved_total = 0
        paid_total = 0
        remaining_total = 0
        for row_idx, entry in enumerate(self._expenses):
            exp = entry["expense"]
            cat = entry["category"]
            course = entry["course"]
            if exp.status == "APPROVED":
                approved_total += exp.amount_minor
                paid_total += entry["paid_minor"]
                remaining_total += entry["remaining_minor"]
            id_item = QTableWidgetItem(str(exp.expense_id))
            id_item.setData(Qt.UserRole, exp.expense_id)
            self.exp_table.setItem(row_idx, 0, id_item)
            values = [
                exp.incurred_on,
                cat.name,
                exp.description,
                exp.recipient_name or "",
                course.course_name if course else "",
                _fmt_afn(exp.amount_minor),
                _fmt_afn(entry["paid_minor"]),
                _fmt_afn(entry["remaining_minor"]),
                i18n.t(EXPENSE_STATUS_LABELS.get(exp.status, exp.status)),
            ]
            for col, value in enumerate(values, start=1):
                self.exp_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.exp_summary.setText(
            f"{i18n.t('Approved expenses')}: {_fmt_afn(approved_total)} AFN  |  "
            f"{i18n.t('Paid')}: {_fmt_afn(paid_total)} AFN  |  "
            f"{i18n.t('Balance')}: {_fmt_afn(remaining_total)} AFN"
        )

    def _refresh_incomes(self):
        start, end = self._date_range()
        self._incomes = fin.list_other_income(start_date=start, end_date=end)
        self.inc_table.setRowCount(len(self._incomes))
        total = 0
        for row_idx, entry in enumerate(self._incomes):
            inc = entry["income"]
            acc = entry["account"]
            if inc.status == "CONFIRMED":
                total += inc.amount_minor
            id_item = QTableWidgetItem(str(inc.income_id))
            id_item.setData(Qt.UserRole, inc.income_id)
            self.inc_table.setItem(row_idx, 0, id_item)
            values = [
                inc.received_at,
                inc.category,
                acc.account_name if acc else "",
                _fmt_afn(inc.amount_minor),
                inc.description or "",
                i18n.t(INCOME_STATUS_LABELS.get(inc.status, inc.status)),
            ]
            for col, value in enumerate(values, start=1):
                self.inc_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.inc_summary.setText(f"{i18n.t('Other income')}: {_fmt_afn(total)} AFN")

    def _refresh_movements(self, *_):
        start, end = self._date_range()
        account_id = self.mov_account_filter.currentData()
        source_type = self.mov_source_filter.currentData()
        self._movements = fin.list_cash_movements(
            account_id=account_id, start_date=start, end_date=end, source_type=source_type
        )
        self.mov_table.setRowCount(len(self._movements))
        total_in = 0
        total_out = 0
        for row_idx, entry in enumerate(self._movements):
            mov = entry["movement"]
            acc = entry["account"]
            if mov.status == "CONFIRMED":
                if mov.direction == "IN":
                    total_in += mov.amount_minor
                else:
                    total_out += mov.amount_minor
            id_item = QTableWidgetItem(str(mov.movement_id))
            id_item.setData(Qt.UserRole, mov.movement_id)
            self.mov_table.setItem(row_idx, 0, id_item)
            values = [
                mov.occurred_at,
                acc.account_name,
                mov.direction,
                _fmt_afn(mov.amount_minor),
                i18n.t(MOVEMENT_SOURCE_LABELS.get(mov.source_type, mov.source_type)),
                mov.source_id,
                mov.transfer_group_id or "",
                i18n.t("Confirmed" if mov.status == "CONFIRMED" else "Void"),
                mov.reason or "",
            ]
            for col, value in enumerate(values, start=1):
                self.mov_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.mov_summary.setText(
            f"{i18n.t('Total in')}: {_fmt_afn(total_in)} AFN  |  "
            f"{i18n.t('Total out')}: {_fmt_afn(total_out)} AFN  |  "
            f"{i18n.t('Net')}: {_fmt_afn(total_in - total_out)} AFN"
        )

    def _refresh_reconciliation(self):
        start, end = self._date_range()
        self._unreconciled = fin.list_unreconciled_payments(start_date=start, end_date=end)
        self.rec_table.setRowCount(len(self._unreconciled))
        total = 0
        for row_idx, entry in enumerate(self._unreconciled):
            pay = entry["payment"]
            student = entry["student"]
            total += entry["amount_minor"]
            id_item = QTableWidgetItem(str(pay.id))
            id_item.setData(Qt.UserRole, pay.id)
            self.rec_table.setItem(row_idx, 0, id_item)
            values = [
                pay.receipt_no,
                student.student_code,
                f"{student.first_name} {student.last_name or ''}".strip(),
                pay.paid_at.isoformat() if hasattr(pay.paid_at, "isoformat") else str(pay.paid_at),
                i18n.t(PAYMENT_METHOD_LABELS.get(pay.payment_method, pay.payment_method)),
                _fmt_afn(entry["amount_minor"]),
            ]
            for col, value in enumerate(values, start=1):
                self.rec_table.setItem(row_idx, col, QTableWidgetItem(value))
        self.rec_summary.setText(
            i18n.t("Unreconciled receipts: {count} — Total: {amount} AFN").format(
                count=len(self._unreconciled), amount=_fmt_afn(total)
            )
        )

    def _refresh_refunds(self):
        self._refunds = fin.list_refunds()
        self.ref_table.setRowCount(len(self._refunds))
        for row_idx, entry in enumerate(self._refunds):
            ref = entry["refund"]
            pay = entry["payment"]
            student = entry["student"]
            acc = entry["account"]
            id_item = QTableWidgetItem(str(ref.refund_id))
            id_item.setData(Qt.UserRole, ref.refund_id)
            self.ref_table.setItem(row_idx, 0, id_item)
            values = [
                pay.receipt_no,
                student.student_code,
                f"{student.first_name} {student.last_name or ''}".strip(),
                _fmt_afn(ref.amount_minor),
                i18n.t(REFUND_STATUS_LABELS.get(ref.status, ref.status)),
                acc.account_name if acc else "",
                ref.paid_at or "",
                ref.reason,
            ]
            for col, value in enumerate(values, start=1):
                self.ref_table.setItem(row_idx, col, QTableWidgetItem(value))

    def _active_accounts(self) -> list[dict]:
        return [entry for entry in self._accounts if entry["account"].is_active]

    def _selected_row(self, table: QTableWidget, rows: list[dict], title: str, message: str):
        idx = table.currentRow()
        if idx < 0 or idx >= len(rows):
            QMessageBox.information(self, i18n.t(title), i18n.t(message))
            return None
        return rows[idx]

    def _run(self, fn):
        try:
            fn()
            self.refresh()
        except (fin.FinanceError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    # ---------------------------------------------------------------- expenses
    def new_expense(self):
        categories = fin.list_expense_categories(include_inactive=False)
        if not categories:
            QMessageBox.information(
                self, i18n.t("Expenses"),
                i18n.t("Create an expense category first."),
            )
            self.manage_categories()
            categories = fin.list_expense_categories(include_inactive=False)
            if not categories:
                return
        dialog = _ExpenseDialog(self, categories, fin.list_courses_for_finance())
        if dialog.exec():
            vals = dialog.values()
            self._run(lambda: fin.create_expense(
                vals["category_id"], vals["amount"], vals["incurred_on"],
                vals["description"], recipient_name=vals["recipient_name"],
                course_id=vals["course_id"], status=vals["status"],
            ))

    def approve_expense(self):
        entry = self._selected_row(self.exp_table, self._expenses, "Expenses", "Select an expense first.")
        if entry is None:
            return
        self._run(lambda: fin.approve_expense(entry["expense"].expense_id))

    def pay_expense(self):
        entry = self._selected_row(self.exp_table, self._expenses, "Expenses", "Select an expense first.")
        if entry is None:
            return
        accounts = self._active_accounts()
        if not accounts:
            QMessageBox.information(self, i18n.t("Accounts & transfers"), i18n.t("Create an active account first."))
            return
        dialog = _PayExpenseDialog(self, accounts, entry["remaining_minor"])
        if dialog.exec():
            vals = dialog.values()
            self._run(lambda: fin.record_expense_payment(
                entry["expense"].expense_id, vals["account_id"],
                vals["amount"], vals["paid_at"], vals["method"],
            ))

    def void_expense(self):
        entry = self._selected_row(self.exp_table, self._expenses, "Expenses", "Select an expense first.")
        if entry is None:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Void expense"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        self._run(lambda: fin.void_expense(entry["expense"].expense_id, reason))

    def manage_categories(self):
        dialog = _ExpenseCategoriesDialog(self)
        dialog.exec()
        self.refresh()

    # ---------------------------------------------------------------- income
    def new_income(self):
        accounts = self._active_accounts()
        if not accounts:
            QMessageBox.information(self, i18n.t("Accounts & transfers"), i18n.t("Create an active account first."))
            return
        dialog = _OtherIncomeDialog(self, accounts)
        if dialog.exec():
            vals = dialog.values()
            self._run(lambda: fin.record_other_income(
                vals["category"], vals["amount"], vals["received_at"],
                vals["account_id"], description=vals["description"],
            ))

    def void_income(self):
        entry = self._selected_row(self.inc_table, self._incomes, "Other income", "Select an income record first.")
        if entry is None:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Void income"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        self._run(lambda: fin.void_other_income(entry["income"].income_id, reason))

    # ---------------------------------------------------------------- accounts
    def new_account(self):
        dialog = _AccountDialog(self)
        if dialog.exec():
            vals = dialog.values()
            self._run(lambda: fin.create_financial_account(
                vals["account_name"], vals["account_type"],
                vals["opening_balance"], vals["opening_date"],
            ))

    def edit_account(self):
        entry = self._selected_row(
            self.acc_table, self._accounts, "Accounts & transfers", "Select an account first."
        )
        if entry is None:
            return
        account = entry["account"]
        locked = fin.has_any_financial_close()
        dialog = _AccountDialog(self, account=account, lock_opening=locked)
        if dialog.exec():
            vals = dialog.values()
            if locked:
                self._run(lambda: fin.update_financial_account(
                    account.account_id,
                    account_name=vals["account_name"],
                    is_active=vals["is_active"],
                ))
            else:
                self._run(lambda: fin.update_financial_account(
                    account.account_id,
                    account_name=vals["account_name"],
                    account_type=vals["account_type"],
                    opening_balance=vals["opening_balance"],
                    opening_date=vals["opening_date"],
                    is_active=vals["is_active"],
                ))

    def toggle_account(self):
        entry = self._selected_row(
            self.acc_table, self._accounts, "Accounts & transfers", "Select an account first."
        )
        if entry is None:
            return
        account = entry["account"]
        self._run(lambda: fin.set_financial_account_active(account.account_id, not bool(account.is_active)))

    def transfer_accounts(self):
        accounts = self._active_accounts()
        if len(accounts) < 2:
            QMessageBox.information(
                self, i18n.t("Transfer between accounts"),
                i18n.t("Create at least two active accounts to transfer funds."),
            )
            return
        dialog = _TransferDialog(self, accounts)
        if dialog.exec():
            vals = dialog.values()
            self._run(lambda: fin.transfer_between_accounts(
                vals["from_account_id"], vals["to_account_id"],
                vals["amount"], vals["occurred_at"],
            ))

    # ---------------------------------------------------------------- reconciliation
    def reconcile_selected_payment(self):
        entry = self._selected_row(
            self.rec_table, self._unreconciled, "Fee reconciliation", "Select a fee receipt first."
        )
        if entry is None:
            return
        accounts = self._active_accounts()
        if not accounts:
            QMessageBox.information(self, i18n.t("Accounts & transfers"), i18n.t("Create an active account first."))
            return
        options = [f"{a['account'].account_id}: {a['account'].account_name}" for a in accounts]
        choice, ok = QInputDialog.getItem(
            self, i18n.t("Link to account…"), i18n.t("Account"), options, 0, False
        )
        if not ok or not choice:
            return
        account_id = int(choice.split(":", 1)[0])
        self._run(lambda: fin.record_fee_payment_movement(entry["payment"].id, account_id))

    # ---------------------------------------------------------------- refunds
    def request_refund(self):
        payments = fin.list_confirmed_payments()
        if not payments:
            QMessageBox.information(self, i18n.t("Refunds"), i18n.t("No confirmed fee payments found."))
            return
        options = [
            f"{p['payment'].id}: {p['payment'].receipt_no} — {p['student'].student_code} ({_fmt_afn(p['amount_minor'])} AFN)"
            for p in payments
        ]
        choice, ok = QInputDialog.getItem(self, i18n.t("Request refund"), i18n.t("Receipt"), options, 0, False)
        if not ok or not choice:
            return
        payment_id = int(choice.split(":", 1)[0])
        amount, ok = QInputDialog.getText(self, i18n.t("Request refund"), i18n.t("Amount (AFN)"))
        if not ok or not amount.strip():
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Request refund"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        self._run(lambda: fin.request_refund(payment_id, amount.strip(), reason))

    def approve_refund(self):
        from app import administrator_service as admins

        entry = self._selected_row(self.ref_table, self._refunds, "Refunds", "Select a refund first.")
        if entry is None:
            return
        refund = entry["refund"]
        accounts = self._active_accounts()
        if not accounts:
            QMessageBox.information(self, i18n.t("Accounts & transfers"), i18n.t("Create an active account first."))
            return
        username, ok = QInputDialog.getText(
            self, i18n.t("Approve & pay refund"), i18n.t("Administrator username")
        )
        if not ok:
            return
        password, ok = QInputDialog.getText(
            self, i18n.t("Approve & pay refund"), i18n.t("Administrator password")
        )
        if not ok:
            return
        try:
            admin = admins.authenticate_administrator(username, password, action="APPROVE_REFUND_FAILED")
        except admins.AdministrationError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        options = [f"{a['account'].account_id}: {a['account'].account_name}" for a in accounts]
        choice, ok = QInputDialog.getItem(
            self, i18n.t("Approve & pay refund"), i18n.t("Account"), options, 0, False
        )
        if not ok or not choice:
            return
        account_id = int(choice.split(":", 1)[0])
        try:
            allocs = fin.list_payment_allocations_summary(refund.payment_id)
        except fin.FinanceError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        remaining = refund.amount_minor
        planned: list[tuple[int, str]] = []
        for item in allocs:
            if remaining <= 0:
                break
            take = min(remaining, item["refundable_minor"])
            if take > 0:
                planned.append((item["allocation"].id, str(fin._afn(take))))
                remaining -= take
        if remaining > 0:
            QMessageBox.warning(
                self, i18n.t("Cannot complete action"),
                i18n.t("Refund amount exceeds the refundable payment allocations."),
            )
            return
        self._run(lambda: fin.approve_refund(
            refund.refund_id, account_id, admin.admin_id, _now_iso_timestamp(), planned, actor=admin.username
        ))

    def reject_refund(self):
        entry = self._selected_row(self.ref_table, self._refunds, "Refunds", "Select a refund first.")
        if entry is None:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Reject refund"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        self._run(lambda: fin.reject_refund(entry["refund"].refund_id, reason))

    # ---------------------------------------------------------------- CSV exports
    def _export(self, default_name: str, headers: tuple[str, ...], rows: list[list]):
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export CSV"), default_name, "CSV files (*.csv)")
        if not path:
            return
        try:
            fin.export_finance_csv([i18n.t(h) for h in headers], rows, path)
            QMessageBox.information(self, i18n.t("Export CSV"), i18n.t("Exported to {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def export_expenses_csv(self):
        rows = [
            [
                e["expense"].expense_id, e["expense"].incurred_on, e["category"].name,
                e["expense"].description, e["expense"].recipient_name or "",
                e["course"].course_name if e["course"] else "",
                _fmt_afn(e["expense"].amount_minor), _fmt_afn(e["paid_minor"]),
                _fmt_afn(e["remaining_minor"]),
                i18n.t(EXPENSE_STATUS_LABELS.get(e["expense"].status, e["expense"].status)),
            ]
            for e in self._expenses
        ]
        self._export("expenses.csv", self.EXPENSE_HEADERS, rows)

    def export_income_csv(self):
        rows = [
            [
                e["income"].income_id, e["income"].received_at, e["income"].category,
                e["account"].account_name if e["account"] else "",
                _fmt_afn(e["income"].amount_minor), e["income"].description or "",
                i18n.t(INCOME_STATUS_LABELS.get(e["income"].status, e["income"].status)),
            ]
            for e in self._incomes
        ]
        self._export("other-income.csv", self.INCOME_HEADERS, rows)

    def export_movements_csv(self):
        rows = [
            [
                e["movement"].movement_id, e["movement"].occurred_at, e["account"].account_name,
                e["movement"].direction, _fmt_afn(e["movement"].amount_minor),
                i18n.t(MOVEMENT_SOURCE_LABELS.get(e["movement"].source_type, e["movement"].source_type)),
                e["movement"].source_id, e["movement"].transfer_group_id or "",
                i18n.t("Confirmed" if e["movement"].status == "CONFIRMED" else "Void"),
                e["movement"].reason or "",
            ]
            for e in self._movements
        ]
        self._export("cash-movements.csv", self.MOVEMENT_HEADERS, rows)
