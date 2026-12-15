"""PySide6 monthly financial closing, reopen, correction and audit-history window."""
from datetime import date

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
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

from app import administrator_service as admins
from app import finance_service as fin
from app.database import SessionLocal
from app.finance_models import (
    FinancialCloseSnapshot,
    FinancialCorrection,
    FinancialPeriod,
    FinancialPeriodReopen,
)

CORRECTION_TARGETS = (
    ("PAYMENT", "FEE_INCOME"),
    ("REFUND", "REFUNDS"),
    ("OTHER_INCOME", "OTHER_INCOME"),
    ("EXPENSE", "EXPENSES"),
    ("TEACHER_SALARY", "SALARY"),
    ("MONTHLY_FEE_CHARGE", "RECEIVABLE"),
    ("FEE_ADJUSTMENT", "RECEIVABLE"),
)


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _fill(table: QTableWidget, rows: list[list[str]]) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            table.setItem(row_index, column_index, QTableWidgetItem(str(value)))


class MonthlyCloseWindow(QDialog):
    """Monthly closing workflow with authorized reopen and documented corrections."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AMS — Monthly Financial Closing")
        self.resize(1050, 680)

        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        for title, handler in (
            ("New month period", self.new_period),
            ("Submit for review", self.submit_selected),
            ("Close month…", self.close_selected),
            ("Reopen month…", self.reopen_selected),
            ("Post correction…", self.post_correction),
            ("Set up administrator…", self.setup_administrator),
            ("Refresh", self.refresh),
        ):
            button = QPushButton(title)
            button.clicked.connect(handler)
            bar.addWidget(button)
        root.addLayout(bar)
        self.status_label = QLabel()
        root.addWidget(self.status_label)

        tabs = QTabWidget()
        root.addWidget(tabs)
        self.period_table = _table(["ID", "Start", "End", "Status", "Generation", "Reopens", "Closed at"])
        self.correction_table = _table(
            ["ID", "Type", "Target", "Ledger", "Amount (AFN)", "Closed period", "Posting period", "Posted on", "Approved by", "Reason"]
        )
        self.snapshot_table = _table(
            ["Period", "Generation", "Closed at", "Fee income", "Expenses", "Profit / loss", "Cash + bank", "Snapshot hash"]
        )
        self.reopen_table = _table(["Period", "Generation", "Reopened at", "Administrator", "Reason"])
        tabs.addTab(self._page(self.period_table), "Periods")
        tabs.addTab(self._page(self.correction_table), "Adjustments / reversals")
        tabs.addTab(self._page(self.snapshot_table), "Close snapshots")
        tabs.addTab(self._page(self.reopen_table), "Reopen history")
        self.refresh()

    @staticmethod
    def _page(table: QTableWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(table)
        return page

    def refresh(self, *_):
        with SessionLocal() as db:
            corrections = db.scalars(select(FinancialCorrection).order_by(FinancialCorrection.correction_id)).all()
            snapshots = db.scalars(select(FinancialCloseSnapshot).order_by(
                FinancialCloseSnapshot.period_id, FinancialCloseSnapshot.generation)).all()
            reopens = db.scalars(select(FinancialPeriodReopen).order_by(
                FinancialPeriodReopen.period_id, FinancialPeriodReopen.generation)).all()
            rows = [list(r) for r in db.execute(
                select(FinancialPeriod.period_id, FinancialPeriod.period_start, FinancialPeriod.period_end,
                       FinancialPeriod.status, FinancialPeriod.reopen_count, FinancialPeriod.closed_at)
            ).all()]
            admin = admins.get_administrator(db)
            self._period_rows = rows
            _fill(self.period_table, [
                [r[0], r[1], r[2], f"{r[3]} (gen {r[4]})", r[4], r[4], r[5] or ""] for r in rows
            ])
            _fill(self.correction_table, [
                [c.correction_id, c.correction_type, f"{c.target_type} #{c.target_id}", c.ledger,
                 f"{fin._afn(c.amount_minor):,.2f}", c.closed_period_id, c.posting_period_id,
                 c.posted_on, c.approved_by, c.reason]
                for c in corrections
            ])
            _fill(self.snapshot_table, [
                [s.period_id, s.generation, s.closed_at, f"{fin._afn(s.fee_income_minor):,.2f}",
                 f"{fin._afn(s.expenses_minor):,.2f}", f"{fin._afn(s.profit_loss_minor):,.2f}",
                 f"{fin._afn(s.cash_minor + s.bank_minor):,.2f}", s.source_hash[:16] + "…"]
                for s in snapshots
            ])
            admin_names = {1: admin.username} if admin else {}
            _fill(self.reopen_table, [
                [r.period_id, r.generation, r.reopened_at, admin_names.get(r.admin_id, f"admin #{r.admin_id}"), r.reason]
                for r in reopens
            ])
        self.status_label.setText(
            f"Administrator: {admin.username if admin else 'not configured'}"
            "  |  Closed months stay locked until an authorized administrator reopens them."
        )

    def _selected_period_id(self) -> int | None:
        row = self.period_table.currentRow()
        if row < 0 or row >= len(self._period_rows):
            QMessageBox.information(self, "Select period", "Choose a financial period first.")
            return None
        return int(self._period_rows[row][0])

    def _ask_credentials(self, title: str) -> tuple[str, str] | None:
        username, ok = QInputDialog.getText(self, title, "Administrator username")
        if not ok:
            return None
        password, ok = QInputDialog.getText(self, title, "Administrator password")
        if not ok:
            return None
        return username, password

    def _run(self, action) -> None:
        try:
            action()
        except (fin.FinanceError, admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, "Monthly closing", str(exc))
        else:
            self.refresh()

    def new_period(self):
        start, ok = QInputDialog.getText(self, "New month", "First day (YYYY-MM-DD)", text=date.today().replace(day=1).isoformat())
        if not ok:
            return
        end, ok = QInputDialog.getText(self, "New month", "Last day (YYYY-MM-DD)")
        if not ok:
            return
        self._run(lambda: fin.create_financial_period(start.strip(), end.strip()))

    def submit_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        self._run(lambda: fin.submit_period_for_review(period_id, "Administrator"))

    def close_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        credentials = self._ask_credentials("Close month — authorize")
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.close_financial_period_authorized(period_id, username, password))

    def reopen_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        reason, ok = QInputDialog.getText(self, "Reopen closed month", "Documented reason for reopening")
        if not ok:
            return
        credentials = self._ask_credentials("Reopen month — authorize")
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.reopen_financial_period(period_id, username, password, reason))

    def post_correction(self):
        labels = [f"{target} ({ledger})" for target, ledger in CORRECTION_TARGETS]
        choice, ok = QInputDialog.getItem(self, "Correction", "Target record type", labels, 0, False)
        if not ok:
            return
        target_type, ledger = CORRECTION_TARGETS[labels.index(choice)]
        target_id, ok = QInputDialog.getInt(self, "Correction", "Target record ID", 1, 1, 10_000_000)
        if not ok:
            return
        kind, ok = QInputDialog.getItem(self, "Correction", "Correction type", ["ADJUSTMENT", "REVERSAL"], 0, False)
        if not ok:
            return
        amount, ok = QInputDialog.getText(self, "Correction", "Signed amount in AFN (negative reduces)")
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "Correction", "Reason")
        if not ok:
            return
        approver, ok = QInputDialog.getText(self, "Correction", "Approved by (name)")
        if not ok:
            return
        posted_on, ok = QInputDialog.getText(self, "Correction", "Posting date in an open period (YYYY-MM-DD)", text=date.today().isoformat())
        if not ok:
            return
        credentials = self._ask_credentials("Post correction — authorize")
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.post_financial_correction(
            target_type, target_id, ledger, amount.strip(), correction_type=kind,
            reason=reason, approved_by=approver, posted_on=posted_on.strip(),
            username=username, password=password,
        ))

    def setup_administrator(self):
        if admins.get_administrator() is not None:
            QMessageBox.information(self, "Administrator", "An administrator account already exists.")
            return
        username, ok = QInputDialog.getText(self, "Administrator setup", "Administrator username")
        if not ok:
            return
        password, ok = QInputDialog.getText(self, "Administrator setup", f"Password (minimum {admins.PASSWORD_MIN_LENGTH} characters)")
        if not ok:
            return
        self._run(lambda: admins.create_administrator(username, password))
