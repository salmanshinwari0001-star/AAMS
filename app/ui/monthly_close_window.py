"""PySide6 monthly financial closing, reopen, correction and audit-history window."""
from datetime import date
from typing import ClassVar

from PySide6.QtWidgets import (
    QDialog,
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

from app import administrator_service as admins
from app import calendar_utils, i18n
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
PERIOD_STATUS_KEYS = {"OPEN": "OPEN", "CLOSED": "CLOSED", "REVIEW": "REVIEW", "APPROVED": "APPROVED"}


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

    ACTION_KEYS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("New month period", "new_period"),
        ("Submit for review", "submit_selected"),
        ("Approve period…", "approve_selected"),
        ("Return to OPEN…", "return_selected"),
        ("Close month…", "close_selected"),
        ("Reopen month…", "reopen_selected"),
        ("Post correction…", "post_correction"),
        ("Set up administrator…", "setup_administrator"),
        ("Refresh", "refresh"),
    )
    PERIOD_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Start (Greg / SH)", "End", "Status", "Approved at", "Reopens", "Closed at",
    )
    CORRECTION_HEADERS: ClassVar[tuple[str, ...]] = (
        "ID", "Type", "Target", "Ledger", "Amount (AFN)", "Closed period",
        "Posting period", "Posted on", "Approved by", "Reason",
    )
    SNAPSHOT_HEADERS: ClassVar[tuple[str, ...]] = (
        "Period", "Generation", "Closed at", "Fee income", "Expenses",
        "Profit / loss", "Cash + bank", "Snapshot hash",
    )
    REOPEN_HEADERS: ClassVar[tuple[str, ...]] = (
        "Period", "Generation", "Reopened at", "Administrator", "Reason",
    )
    TAB_KEYS: ClassVar[tuple[str, ...]] = (
        "Periods", "Adjustments / reversals", "Close snapshots", "Reopen history",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1050, 680)

        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.action_buttons = {}
        for title, handler in self.ACTION_KEYS:
            button = QPushButton(i18n.t(title))
            button.clicked.connect(getattr(self, handler))
            bar.addWidget(button)
            self.action_buttons[title] = button
        root.addLayout(bar)
        self.status_label = QLabel()
        root.addWidget(self.status_label)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.period_table = _table([i18n.t(key) for key in self.PERIOD_HEADERS])
        self.correction_table = _table([i18n.t(key) for key in self.CORRECTION_HEADERS])
        self.snapshot_table = _table([i18n.t(key) for key in self.SNAPSHOT_HEADERS])
        self.reopen_table = _table([i18n.t(key) for key in self.REOPEN_HEADERS])
        self.tabs.addTab(self._page(self.period_table), i18n.t(self.TAB_KEYS[0]))
        self.tabs.addTab(self._page(self.correction_table), i18n.t(self.TAB_KEYS[1]))
        self.tabs.addTab(self._page(self.snapshot_table), i18n.t(self.TAB_KEYS[2]))
        self.tabs.addTab(self._page(self.reopen_table), i18n.t(self.TAB_KEYS[3]))
        self.retranslate()

    @staticmethod
    def _page(table: QTableWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(table)
        return page

    def retranslate(self):
        self.setWindowTitle(i18n.t("AMS — Monthly Financial Closing"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.period_table.setHorizontalHeaderLabels([i18n.t(key) for key in self.PERIOD_HEADERS])
        self.correction_table.setHorizontalHeaderLabels([i18n.t(key) for key in self.CORRECTION_HEADERS])
        self.snapshot_table.setHorizontalHeaderLabels([i18n.t(key) for key in self.SNAPSHOT_HEADERS])
        self.reopen_table.setHorizontalHeaderLabels([i18n.t(key) for key in self.REOPEN_HEADERS])
        for index, key in enumerate(self.TAB_KEYS):
            self.tabs.setTabText(index, i18n.t(key))
        self.refresh()

    def refresh(self, *_):
        with SessionLocal() as db:
            corrections = db.scalars(select(FinancialCorrection).order_by(FinancialCorrection.correction_id)).all()
            snapshots = db.scalars(select(FinancialCloseSnapshot).order_by(
                FinancialCloseSnapshot.period_id, FinancialCloseSnapshot.generation)).all()
            reopens = db.scalars(select(FinancialPeriodReopen).order_by(
                FinancialPeriodReopen.period_id, FinancialPeriodReopen.generation)).all()
            rows = [list(r) for r in db.execute(
                select(FinancialPeriod.period_id, FinancialPeriod.period_start, FinancialPeriod.period_end,
                       FinancialPeriod.status, FinancialPeriod.reopen_count, FinancialPeriod.closed_at,
                       FinancialPeriod.approved_at)
            ).all()]
            admin = admins.get_administrator(db)
            self._period_rows = rows
            _fill(self.period_table, [
                [r[0], calendar_utils.format_dual_date(r[1]), r[2],
                 f"{i18n.t(PERIOD_STATUS_KEYS.get(r[3], str(r[3])))} (gen {r[4]})",
                 (r[6] or "")[:19], r[4], (r[5] or "")[:19]] for r in rows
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
                [r.period_id, r.generation, r.reopened_at,
                 admin_names.get(r.admin_id, i18n.t("admin #{id}").format(id=r.admin_id)), r.reason]
                for r in reopens
            ])
        admin_name = admin.username if admin else i18n.t("not configured")
        self.status_label.setText(
            f"{i18n.t('Administrator')}: {admin_name}"
            f"  |  {i18n.t('Closed months stay locked until an authorized administrator reopens them.')}"
        )

    def _selected_period_id(self) -> int | None:
        row = self.period_table.currentRow()
        if row < 0 or row >= len(self._period_rows):
            QMessageBox.information(
                self, i18n.t("Select period"), i18n.t("Choose a financial period first.")
            )
            return None
        return int(self._period_rows[row][0])

    def _ask_credentials(self, title: str, *, allow_session: bool = False) -> tuple[str | None, str | None] | None:
        if allow_session and admins.is_authenticated():
            return None, None
        title = i18n.t(title)
        username, ok = QInputDialog.getText(self, title, i18n.t("Administrator username"))
        if not ok:
            return None
        password, ok = QInputDialog.getText(
            self, title, i18n.t("Administrator password"), echo=QLineEdit.Password
        )
        if not ok:
            return None
        return username, password

    def _run(self, action) -> None:
        try:
            action()
        except (fin.FinanceError, admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Monthly closing"), str(exc))
        else:
            self.refresh()

    def new_period(self):
        start, ok = QInputDialog.getText(
            self, i18n.t("New month"), i18n.t("First day (YYYY-MM-DD)"),
            text=date.today().replace(day=1).isoformat(),
        )
        if not ok:
            return
        end, ok = QInputDialog.getText(self, i18n.t("New month"), i18n.t("Last day (YYYY-MM-DD)"))
        if not ok:
            return
        self._run(lambda: fin.create_financial_period(start.strip(), end.strip()))

    def submit_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        self._run(lambda: fin.submit_period_for_review(period_id, "Administrator"))

    def approve_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        credentials = self._ask_credentials("Approve period — authorize", allow_session=True)
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.approve_financial_period_authorized(period_id, username, password))

    def return_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        reason, ok = QInputDialog.getText(
            self, i18n.t("Return to OPEN…"), i18n.t("Reason")
        )
        if not ok:
            return
        credentials = self._ask_credentials("Return to OPEN — authorize", allow_session=True)
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.return_period_to_open(period_id, reason, username=username, password=password))

    def close_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        credentials = self._ask_credentials("Close month — authorize", allow_session=True)
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.close_financial_period_authorized(period_id, username, password))

    def reopen_selected(self):
        period_id = self._selected_period_id()
        if period_id is None:
            return
        reason, ok = QInputDialog.getText(
            self, i18n.t("Reopen closed month"), i18n.t("Documented reason for reopening")
        )
        if not ok:
            return
        credentials = self._ask_credentials("Reopen month — authorize")
        if credentials is None:
            return
        username, password = credentials
        self._run(lambda: fin.reopen_financial_period(period_id, username, password, reason))

    def post_correction(self):
        labels = [f"{target} ({ledger})" for target, ledger in CORRECTION_TARGETS]
        choice, ok = QInputDialog.getItem(
            self, i18n.t("Correction"), i18n.t("Target record type"), labels, 0, False
        )
        if not ok:
            return
        target_type, ledger = CORRECTION_TARGETS[labels.index(choice)]
        target_id, ok = QInputDialog.getInt(
            self, i18n.t("Correction"), i18n.t("Target record ID"), 1, 1, 10_000_000
        )
        if not ok:
            return
        kind, ok = QInputDialog.getItem(
            self, i18n.t("Correction"), i18n.t("Correction type"), ["ADJUSTMENT", "REVERSAL"], 0, False
        )
        if not ok:
            return
        amount, ok = QInputDialog.getText(
            self, i18n.t("Correction"), i18n.t("Signed amount in AFN (negative reduces)")
        )
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Correction"), i18n.t("Reason"))
        if not ok:
            return
        approver, ok = QInputDialog.getText(self, i18n.t("Correction"), i18n.t("Approved by (name)"))
        if not ok:
            return
        posted_on, ok = QInputDialog.getText(
            self, i18n.t("Correction"),
            i18n.t("Posting date in an open period (YYYY-MM-DD)"),
            text=date.today().isoformat(),
        )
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
            QMessageBox.information(
                self, i18n.t("Administrator"), i18n.t("An administrator account already exists.")
            )
            return
        username, ok = QInputDialog.getText(
            self, i18n.t("Administrator setup"), i18n.t("Administrator username")
        )
        if not ok:
            return
        password_label = i18n.t("Password (minimum {count} characters)").format(
            count=admins.PASSWORD_MIN_LENGTH
        )
        password, ok = QInputDialog.getText(
            self, i18n.t("Administrator setup"), password_label, echo=QLineEdit.Password
        )
        if not ok:
            return
        self._run(lambda: admins.create_administrator(username, password))
