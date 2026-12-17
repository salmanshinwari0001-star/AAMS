"""Desktop fee ledger, filters, receipts, credits, adjustments and setup/collection workflows."""
from datetime import date
from typing import ClassVar

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import administrator_service as admins
from app import calendar_utils, i18n
from app import fee_service as fee
from app import finance_service as fin
from app.database import SessionLocal
from app.fee_models import (
    AcademicYear,
    FeeComponent,
    FeePlan,
    MonthlyFeeCharge,
    StudentFeeAssignment,
)
from app.models import Student
from app.ui.finance_reports_window import FinanceReportsWindow

STATUS_KEYS = {
    "Paid": "Paid",
    "Partial": "Partial",
    "Overdue": "Overdue",
    "Unpaid": "Unpaid",
    "Waived": "Waived",
}
METHOD_KEYS = {"CASH": "Cash", "BANK": "Bank", "MOBILE": "Mobile", "OTHER": "Other"}
FREQUENCY_KEYS = {"MONTHLY": "Monthly", "ONE_TIME": "One time"}
ADJUSTMENT_LABELS = {
    "DISCOUNT": "Discount",
    "WAIVER": "Waiver",
    "SCHOLARSHIP": "Scholarship",
}


def _status_label(status: str) -> str:
    return i18n.t(STATUS_KEYS.get(status, status))


class FeeWindow(QMainWindow):
    ACTION_KEYS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("New academic year", "new_year"),
        ("New fee plan", "new_plan"),
        ("New fee version", "new_version"),
        ("Add fee component", "new_component"),
        ("Assign plan", "assign_plan"),
        ("Generate monthly charges", "generate"),
        ("Record payment", "receive_payment"),
        ("Add discount", "discount"),
        ("Payments & credits", "payments_and_credits"),
        ("Financial reports", "open_reports"),
    )
    HEADER_KEYS: ClassVar[tuple[str, ...]] = (
        "Student Code", "Student", "Father", "Year", "Month", "Due", "Charge", "Paid", "Balance / Status",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1160, 680)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        bar = QHBoxLayout()
        self.action_buttons = {}
        for title, handler in self.ACTION_KEYS:
            button = QPushButton(i18n.t(title))
            button.clicked.connect(getattr(self, handler))
            bar.addWidget(button)
            self.action_buttons[title] = button
        layout.addLayout(bar)

        filt = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(i18n.t("Search student code or name…"))
        self.search_input.textChanged.connect(self.refresh)
        filt.addWidget(self.search_input, 1)

        self.status_filter = QComboBox()
        self.status_filter.addItem(i18n.t("All"), None)
        for st in ("Unpaid", "Partial", "Overdue", "Paid", "Waived"):
            self.status_filter.addItem(i18n.t(st), st)
        self.status_filter.currentIndexChanged.connect(self.refresh)
        filt.addWidget(self.status_filter)

        self.year_filter = QComboBox()
        self.year_filter.currentIndexChanged.connect(self.refresh)
        filt.addWidget(self.year_filter)
        self.filter_button = QPushButton(i18n.t("Refresh"))
        self.filter_button.clicked.connect(self.refresh)
        filt.addWidget(self.filter_button)
        layout.addLayout(filt)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 9)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.retranslate()

    def _reload_year_filter(self):
        current = self.year_filter.currentData()
        self.year_filter.blockSignals(True)
        self.year_filter.clear()
        self.year_filter.addItem(i18n.t("All"), None)
        with SessionLocal() as db:
            for yr in db.scalars(select(AcademicYear).order_by(AcademicYear.name)).all():
                self.year_filter.addItem(yr.name, yr.id)
        idx = self.year_filter.findData(current)
        if idx >= 0:
            self.year_filter.setCurrentIndex(idx)
        self.year_filter.blockSignals(False)

    def retranslate(self):
        self.setWindowTitle(i18n.t("AMS — Fee Management"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.filter_button.setText(i18n.t("Refresh"))
        self.search_input.setPlaceholderText(i18n.t("Search student code or name…"))
        self.table.setHorizontalHeaderLabels([i18n.t(key) for key in self.HEADER_KEYS])
        self._reload_year_filter()
        if hasattr(self, "reports_window") and self.reports_window is not None:
            self.reports_window.retranslate()
        self.refresh()

    def open_reports(self):
        self.reports_window = FinanceReportsWindow(self)
        self.reports_window.show()

    def run_action(self, fn):
        try:
            fn()
            self._reload_year_filter()
            self.refresh()
        except (fee.FeeError, fin.FinanceError, ValueError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Fee operation failed"), str(exc))

    def refresh(self):
        query = (self.search_input.text() or "").strip() or None
        status = self.status_filter.currentData()
        year_id = self.year_filter.currentData()
        data = fee.monthly_ledger(
            academic_year_id=year_id, status_filter=status, student_query=query
        )
        totals = data["totals"]
        self.summary.setText(
            f"{i18n.t('Total due')} {totals['amount_due']}  |  {i18n.t('Discounts')} {totals['discounts']}"
            f"  |  {i18n.t('Paid')} {totals['paid']}  |  {i18n.t('Balance')} {totals['balance']}"
            f"  |  {i18n.t('Unallocated credit')} {totals['unapplied_credit']}"
            f"  |  {i18n.t('Students')} {totals['student_count']}"
        )
        self.rows = data["rows"]
        self.table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            vals = [
                row["student_code"], row["name"], row["father_name"], str(row["year"]),
                str(row["month"]), calendar_utils.format_dual_date(row["due_date"]),
                str(row["amount_due"]), str(row["paid"]),
                f"{row['balance']} / {_status_label(row['status'])}",
            ]
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def choose(self, title, options):
        value, ok = QInputDialog.getItem(self, title, title, options, 0, False)
        if not ok or not value:
            return None
        return value

    def new_year(self):
        name, ok = QInputDialog.getText(self, i18n.t("Academic year"), i18n.t("Name, e.g. 1405"))
        if not ok:
            return
        start, ok = QInputDialog.getText(
            self, i18n.t("Academic year"), i18n.t("Start date (YYYY-MM-DD)"),
            text=f"{date.today().year}-01-01",
        )
        if not ok:
            return
        end, ok = QInputDialog.getText(
            self, i18n.t("Academic year"), i18n.t("End date (YYYY-MM-DD)"),
            text=f"{date.today().year + 1}-01-01",
        )
        if not ok:
            return
        activate = QMessageBox.question(
            self, i18n.t("Activate year?"), i18n.t("Make this the active academic year?")
        ) == QMessageBox.Yes
        self.run_action(lambda: fee.create_academic_year(
            name, date.fromisoformat(start), date.fromisoformat(end), activate
        ))

    def new_plan(self):
        with SessionLocal() as db:
            years = db.scalars(select(AcademicYear).order_by(AcademicYear.name)).all()
        selected = self.choose(
            i18n.t("Academic year"), [f"{y.id}: {y.name}" for y in years]
        )
        if not selected:
            return
        name, ok = QInputDialog.getText(self, i18n.t("Fee plan"), i18n.t("Plan name"))
        if not ok:
            return
        grade, _ = QInputDialog.getText(
            self, i18n.t("Fee plan"), i18n.t("Grade/program (optional)")
        )
        self.run_action(lambda: fee.create_fee_plan(int(selected.split(":")[0]), name, grade))

    def new_version(self):
        with SessionLocal() as db:
            plans = db.scalars(
                select(FeePlan).where(FeePlan.is_active.is_(True)).order_by(FeePlan.name, FeePlan.version_no)
            ).all()
            labels = [f"{p.id}: {p.name} v{p.version_no} (AY {p.academic_year_id})" for p in plans]
        selected = self.choose(i18n.t("Base fee version"), labels)
        if not selected:
            return
        plan_id = int(selected.split(":")[0])
        with SessionLocal() as db:
            components = db.scalars(select(FeeComponent).where(
                FeeComponent.fee_plan_id == plan_id, FeeComponent.is_active.is_(True)
            )).all()
        changes = {}
        for component in components:
            value, ok = QInputDialog.getText(
                self, i18n.t("New fee version"),
                f"{component.name} — {i18n.t('Amount')} ({component.amount})",
            )
            if not ok:
                return
            changes[component.name] = value or str(component.amount)
        effective, ok = QInputDialog.getText(
            self, i18n.t("New fee version"), i18n.t("Effective first day YYYY-MM-DD")
        )
        if not ok:
            return
        approver, ok = QInputDialog.getText(
            self, i18n.t("New fee version"), i18n.t("Approved by")
        )
        if not ok:
            return
        with SessionLocal() as db:
            years = db.scalars(select(AcademicYear).order_by(AcademicYear.start_date.desc())).all()
        year = self.choose(i18n.t("Academic year"), [f"{y.id}: {y.name}" for y in years])
        if not year:
            return
        year_id = int(year.split(":")[0])
        self.run_action(lambda: fee.create_fee_plan_version(
            plan_id, effective, changes, approver, year_id
        ))

    def new_component(self):
        with SessionLocal() as db:
            plans = db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True))).all()
        selected = self.choose(i18n.t("Fee plan"), [f"{p.id}: {p.name}" for p in plans])
        if not selected:
            return
        name, ok = QInputDialog.getText(
            self, i18n.t("Fee component"), i18n.t("Name (tuition, transport…)")
        )
        if not ok:
            return
        amount, ok = QInputDialog.getText(self, i18n.t("Fee component"), i18n.t("Amount"))
        if not ok:
            return
        options = [i18n.t(FREQUENCY_KEYS["MONTHLY"]), i18n.t(FREQUENCY_KEYS["ONE_TIME"])]
        frequency, ok = QInputDialog.getItem(
            self, i18n.t("Frequency"), i18n.t("Billing frequency"), options, 0, False
        )
        if not ok:
            return
        code = "MONTHLY" if frequency == options[0] else "ONE_TIME"
        self.run_action(lambda: fee.add_fee_component(int(selected.split(":")[0]), name, amount, code))

    def assign_plan(self):
        with SessionLocal() as db:
            students = db.scalars(
                select(Student).where(Student.status == "Active").order_by(Student.student_code)
            ).all()
            plans = db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True))).all()
        student = self.choose(
            i18n.t("Student"),
            [f"{s.student_id}: {s.student_code} — {s.first_name} {s.father_name}" for s in students],
        )
        if not student:
            return
        plan = self.choose(
            i18n.t("Fee plan"), [f"{p.id}: {p.name} (AY {p.academic_year_id})" for p in plans]
        )
        if not plan:
            return
        start, ok = QInputDialog.getInt(
            self, i18n.t("Assignment"), i18n.t("First billing month (1–12)"), 1, 1, 12
        )
        if not ok:
            return
        end, ok = QInputDialog.getInt(
            self, i18n.t("Assignment"), i18n.t("Last billing month (1–12)"), 10, start, 12
        )
        if not ok:
            return
        override, ok = QInputDialog.getText(
            self, i18n.t("Assignment"),
            i18n.t("Monthly amount override (blank uses plan component amount)"),
        )
        if not ok:
            return
        self.run_action(lambda: fee.assign_plan(
            int(student.split(":")[0]), int(plan.split(":")[0]), start, end, override or None
        ))

    def generate(self):
        with SessionLocal() as db:
            assignments = db.scalars(
                select(StudentFeeAssignment).where(StudentFeeAssignment.is_active.is_(True))
            ).all()
        selected = self.choose(
            i18n.t("Assignment"),
            [f"{a.id}: student {a.student_id}, plan {a.fee_plan_id}, AY {a.academic_year_id}" for a in assignments],
        )
        if not selected:
            return
        year, ok = QInputDialog.getInt(
            self, i18n.t("Generate charges"), i18n.t("Billing calendar year"),
            date.today().year, 2000, 2200,
        )
        if not ok:
            return

        def action():
            created = fee.generate_monthly_charges(int(selected.split(":")[0]), year)
            QMessageBox.information(self, i18n.t("Generated"), f"{created}")

        self.run_action(action)

    def selected_ledger_row(self):
        idx = self.table.currentRow()
        if idx < 0:
            QMessageBox.information(self, i18n.t("Select charge"), i18n.t("Choose a fee charge first."))
            return None
        row = self.rows[idx]
        with SessionLocal() as db:
            charge = db.get(MonthlyFeeCharge, row["charge_id"])
            if not charge:
                raise ValueError("Charge not found.")
            return row, charge.id, charge.student_fee_assignment_id

    def receive_payment(self):
        selected = self.selected_ledger_row()
        if selected is None:
            return
        row, charge_id, _ = selected
        amount, ok = QInputDialog.getText(
            self, i18n.t("Receive payment"), f"{i18n.t('Amount')} ({row['balance']})"
        )
        if not ok:
            return
        methods = [i18n.t(METHOD_KEYS[m]) for m in ("CASH", "BANK", "MOBILE", "OTHER")]
        method, ok = QInputDialog.getItem(
            self, i18n.t("Payment method"), i18n.t("Method"), methods, 0, False
        )
        if not ok:
            return
        method_code = list(METHOD_KEYS)[methods.index(method)]
        reference, ok = QInputDialog.getText(
            self, i18n.t("Receive payment"), i18n.t("Reference number (optional)")
        )
        if not ok:
            return
        account_id = None
        accounts = [a for a in fin.list_financial_accounts(include_inactive=False) if a["account"].is_active]
        if accounts:
            opts = [i18n.t("Link later")] + [
                f"{a['account'].account_id}: {a['account'].account_name} ({a['account'].account_type})"
                for a in accounts
            ]
            chosen, ok = QInputDialog.getItem(
                self, i18n.t("Account"), i18n.t("Deposit account"), opts, 0, False
            )
            if not ok:
                return
            if chosen != opts[0]:
                account_id = int(chosen.split(":", 1)[0])

        def action():
            _payment_id, receipt = fee.record_payment(
                row["student_id"],
                amount,
                {charge_id: amount},
                method_code,
                reference_no=reference,
                account_id=account_id,
                allow_unallocated=True,
            )
            QMessageBox.information(self, i18n.t("Receipt"), receipt)

        self.run_action(action)

    def discount(self):
        selected = self.selected_ledger_row()
        if selected is None:
            return
        _row, charge_id, assignment_id = selected
        types = list(ADJUSTMENT_LABELS.keys())
        labels = [i18n.t(ADJUSTMENT_LABELS[k]) for k in types]
        chosen, ok = QInputDialog.getItem(
            self, i18n.t("Add discount"), i18n.t("Adjustment type"), labels, 0, False
        )
        if not ok:
            return
        adj_type = types[labels.index(chosen)]
        amount, ok = QInputDialog.getText(self, i18n.t("Discount"), i18n.t("Amount"))
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Discount"), i18n.t("Reason"))
        if not ok:
            return
        approver, ok = QInputDialog.getText(self, i18n.t("Discount"), i18n.t("Approver name"))
        if not ok:
            return
        self.run_action(lambda: fee.add_adjustment(
            assignment_id, amount, reason, adj_type, charge_id, approver
        ))

    def payments_and_credits(self):
        selected = self.selected_ledger_row()
        if selected is None:
            return
        row, charge_id, _ = selected
        payments = fee.list_student_payments(student_id=row["student_id"], include_void=True)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{i18n.t('Payments & credits')} — {row['student_code']}")
        dlg.resize(860, 440)
        lay = QVBoxLayout(dlg)
        tbl = QTableWidget(len(payments), 7)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectRows)
        tbl.setHorizontalHeaderLabels([
            i18n.t("Receipt"), i18n.t("Date"), i18n.t("Method"),
            i18n.t("Reference"), i18n.t("Amount"), i18n.t("Credit"), i18n.t("Status"),
        ])
        for i, item in enumerate(payments):
            p = item["payment"]
            vals = [
                p.receipt_no, calendar_utils.format_dual_date(p.paid_at), p.payment_method,
                p.reference_no or "", str(item["amount"]), str(item["unallocated"]), item["allocation_status"],
            ]
            for c, v in enumerate(vals):
                tbl.setItem(i, c, QTableWidgetItem(v))
        lay.addWidget(tbl)

        btns = QHBoxLayout()
        btn_receipt = QPushButton(i18n.t("Receipt preview"))
        btn_alloc = QPushButton(i18n.t("Allocate credit"))
        btn_void = QPushButton(i18n.t("Void payment"))
        btns.addWidget(btn_receipt)
        btns.addWidget(btn_alloc)
        btns.addWidget(btn_void)
        btns.addStretch(1)
        lay.addLayout(btns)

        def _selected_payment():
            idx = tbl.currentRow()
            if idx < 0:
                QMessageBox.information(dlg, i18n.t("Payments & credits"), i18n.t("Select a payment row first."))
                return None
            return payments[idx]

        def view_receipt():
            item = _selected_payment()
            if not item:
                return
            html = fee.format_payment_receipt_html(fee.payment_receipt(item["payment"].id))
            preview = QDialog(dlg)
            preview.setWindowTitle(item["payment"].receipt_no)
            preview.resize(620, 480)
            pv = QVBoxLayout(preview)
            browser = QTextBrowser()
            browser.setHtml(html)
            pv.addWidget(browser)
            preview.exec()

        def alloc_credit():
            item = _selected_payment()
            if not item:
                return
            amt, ok = QInputDialog.getText(
                dlg, i18n.t("Allocate credit"), f"{i18n.t('Amount')} ({item['unallocated']})"
            )
            if not ok:
                return
            self.run_action(lambda: fee.allocate_payment_credit(item["payment"].id, {charge_id: amt}))
            dlg.accept()

        def void_pay():
            item = _selected_payment()
            if not item:
                return
            reason, ok = QInputDialog.getText(dlg, i18n.t("Void payment"), i18n.t("Reason"))
            if not ok:
                return
            if admins.is_authenticated():
                username, password = None, None
            else:
                username, ok = QInputDialog.getText(dlg, i18n.t("Void payment"), i18n.t("Administrator username"))
                if not ok:
                    return
                password, ok = QInputDialog.getText(
                    dlg, i18n.t("Void payment"), i18n.t("Administrator password"),
                    echo=QLineEdit.Password,
                )
                if not ok:
                    return
            self.run_action(lambda: fee.void_payment_authorized(
                item["payment"].id, reason, username=username, password=password
            ))
            dlg.accept()

        btn_receipt.clicked.connect(view_receipt)
        btn_alloc.clicked.connect(alloc_credit)
        btn_void.clicked.connect(void_pay)
        dlg.exec()
