"""PySide6 teacher salary window: calculate, approve, pay, reverse, adjust."""
from typing import ClassVar

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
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
    QTextBrowser,
    QVBoxLayout,
)
from sqlalchemy.exc import SQLAlchemyError

from app import administrator_service as admins
from app import course_service as courses
from app import i18n
from app import payroll_service as payroll
from app import teacher_service as svc


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _fill(table: QTableWidget, rows: list[list[str]], ids: list[int] | None = None) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            if column_index == 0 and ids is not None and row_index < len(ids):
                item.setData(Qt.UserRole, ids[row_index])
            table.setItem(row_index, column_index, item)


class PaymentDialog(QDialog):
    """Collect amount, account, date, method and receipt for a salary payment."""

    def __init__(self, parent=None, outstanding: str = ""):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("Pay salary"))
        form = QFormLayout(self)
        self.amount = QLineEdit()
        self.amount.setPlaceholderText(outstanding)
        self.account = QComboBox()
        for account in payroll.list_accounts():
            self.account.addItem(f"{account.account_name} ({account.account_type})", account.account_id)
        self.paid_at = QDateEdit(calendarPopup=True)
        self.paid_at.setDate(QDate.currentDate())
        self.method = QComboBox()
        for value in ("CASH", "BANK", "MOBILE", "OTHER"):
            self.method.addItem(i18n.t(value), value)
        self.receipt = QLineEdit()
        self.receipt.setPlaceholderText("SAL-0001")
        self.labels = {}
        for key, widget in (("Amount (AFN)", self.amount), ("Account", self.account),
                            ("Paid at", self.paid_at), ("Payment method", self.method),
                            ("Receipt", self.receipt)):
            label = QLabel(i18n.t(key))
            self.labels[key] = label
            form.addRow(label, widget)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText(i18n.t("Save"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)

    def values(self) -> dict:
        return {
            "amount": self.amount.text().strip(),
            "account_id": self.account.currentData(),
            "paid_at": self.paid_at.date().toString("yyyy-MM-dd") + "T10:00:00",
            "method": self.method.currentData(),
            "receipt_no": self.receipt.text().strip(),
        }


class SalaryDetailDialog(QDialog):
    """Read-only traceable salary detail: commission lines, payments, adjustments."""

    LINE_HEADERS: ClassVar[list[str]] = [
        "Type", "Receipt", "Offering", "Assignment", "Transaction date",
        "Received base (AFN)", "Rate %", "Commission (AFN)", "Refund ID",
    ]
    PAY_HEADERS: ClassVar[list[str]] = [
        "Receipt", "Paid at", "Method", "Amount (AFN)", "Status", "Reversal reason",
    ]
    ADJ_HEADERS: ClassVar[list[str]] = [
        "Type", "Amount (AFN)", "Reason", "Status", "Requested by", "Approved at",
    ]

    def __init__(self, parent=None, salary_id: int | None = None):
        super().__init__(parent)
        self.resize(1000, 620)
        self.salary_id = salary_id
        root = QVBoxLayout(self)
        self.summary = QLabel()
        root.addWidget(self.summary)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.line_table = _table([i18n.t(h) for h in self.LINE_HEADERS])
        self.pay_table = _table([i18n.t(h) for h in self.PAY_HEADERS])
        self.adj_table = _table([i18n.t(h) for h in self.ADJ_HEADERS])
        self.tabs.addTab(self.line_table, i18n.t("Commission lines"))
        self.tabs.addTab(self.pay_table, i18n.t("Payments"))
        self.tabs.addTab(self.adj_table, i18n.t("Adjustments"))
        btn_bar = QHBoxLayout()
        self.receipt_btn = QPushButton(i18n.t("View receipt"))
        self.receipt_btn.clicked.connect(self.open_receipt)
        btn_bar.addWidget(self.receipt_btn)
        btn_bar.addStretch(1)
        root.addLayout(btn_bar)
        self.refresh()

    def open_receipt(self):
        row = self.pay_table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("View receipt"), i18n.t("Select a payment first."))
            return
        payment_id = self.pay_table.item(row, 0).data(Qt.UserRole)
        if payment_id is None:
            return
        try:
            receipt = payroll.salary_receipt(int(payment_id))
            html = payroll.format_salary_receipt_html(receipt)
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{i18n.t('Salary receipt')} — {receipt['receipt_no']}")
        dlg.resize(640, 520)
        lay = QVBoxLayout(dlg)
        browser = QTextBrowser()
        browser.setHtml(html)
        lay.addWidget(browser, 1)
        row_btns = QHBoxLayout()
        pdf_btn = QPushButton(i18n.t("Export PDF"))
        def _export_pdf():
            from PySide6.QtGui import QPdfWriter, QTextDocument
            path, _ = QFileDialog.getSaveFileName(dlg, i18n.t("Export PDF"), f"salary-receipt-{receipt['receipt_no']}.pdf", "PDF (*.pdf)")
            if not path:
                return
            writer = QPdfWriter(path)
            writer.setResolution(300)
            doc = QTextDocument()
            doc.setHtml(html)
            doc.print_(writer)
            QMessageBox.information(dlg, i18n.t("Export PDF"), i18n.t("Exported to {path}").format(path=path))
        pdf_btn.clicked.connect(_export_pdf)
        row_btns.addWidget(pdf_btn)
        row_btns.addStretch(1)
        lay.addLayout(row_btns)
        dlg.exec()

    def refresh(self):
        if self.salary_id is None:
            return
        try:
            detail = payroll.salary_detail(self.salary_id)
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            self.summary.setText(str(exc))
            return
        salary, teacher = detail["salary"], detail["teacher"]
        self.setWindowTitle(i18n.t("Salary detail"))
        self.summary.setText(
            i18n.t("{code} {name} — gross {gross} AFN, adjustments {adj} AFN, net {net} AFN, "
                   "paid {paid} AFN, outstanding {out} AFN — {status}").format(
                code=teacher.teacher_code if teacher else "",
                name=(teacher.first_name if teacher else ""),
                gross=f"{salary.gross_commission_minor / 100:,.2f}",
                adj=f"{salary.adjustment_minor / 100:,.2f}",
                net=f"{salary.net_salary_minor / 100:,.2f}",
                paid=f"{detail['paid_minor'] / 100:,.2f}",
                out=f"{detail['outstanding_minor'] / 100:,.2f}",
                status=i18n.t(salary.status))
        )
        line_rows = []
        for item in detail["lines"]:
            line = item["line"]
            line_rows.append([
                i18n.t(line.line_type), line.payment_receipt_no, item["offering_name"],
                item["assignment_label"], line.transaction_at[:10],
                f"{line.commission_base_minor / 100:,.2f}", svc.percent_text(line.rate_bps),
                f"{line.commission_minor / 100:,.2f}", str(line.refund_id or ""),
            ])
        _fill(self.line_table, line_rows)
        _fill(self.pay_table, [
            [p.receipt_no, p.paid_at[:10], p.payment_method, f"{p.amount_minor / 100:,.2f}",
             i18n.t(p.status), p.void_reason or ""]
            for p in detail["payments"]
        ], [p.salary_payment_id for p in detail["payments"]])
        _fill(self.adj_table, [
            [i18n.t(a.adjustment_type), f"{a.amount_minor / 100:,.2f}", a.reason,
             i18n.t(a.status), a.requested_by or "", (a.approved_at or "")[:19]]
            for a in detail["adjustments"]
        ], [a.adjustment_id for a in detail["adjustments"]])


class TeacherSalaryWindow(QDialog):
    SALARY_HEADERS: ClassVar[list[str]] = [
        "Teacher code", "Teacher", "Rate %", "Gross commission (AFN)", "Refund deduction (AFN)",
        "Adjustments (AFN)", "Net salary (AFN)", "Status", "Calculated at",
    ]
    STATUS_OPTIONS: ClassVar[tuple[str, ...]] = ("", "DRAFT", "APPROVED", "PARTIALLY_PAID", "PAID", "VOID")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(1120, 680)
        self.current_salary_id = None
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.period_label = QLabel()
        top.addWidget(self.period_label)
        self.period_combo = QComboBox()
        self.period_combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.period_combo, 1)
        self.teacher_label = QLabel()
        top.addWidget(self.teacher_label)
        self.teacher_combo = QComboBox()
        self.teacher_combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.teacher_combo, 1)
        self.course_combo = QComboBox()
        self.course_combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.course_combo, 1)
        self.status_combo = QComboBox()
        for value in self.STATUS_OPTIONS:
            self.status_combo.addItem(i18n.t(value) if value else i18n.t("All"), value)
        self.status_combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.status_combo)
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self.refresh)
        top.addWidget(self.search_edit, 1)
        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self.refresh)
        top.addWidget(self.refresh_button)
        root.addLayout(top)

        buttons = QHBoxLayout()
        self.action_buttons = {}
        for label, handler in (
            ("Calculate salary", self.calculate),
            ("Approve salary", self.approve),
            ("Pay salary", self.pay),
            ("Reverse payment", self.reverse_payment),
            ("Add adjustment", self.add_adjustment),
            ("Decide adjustment", self.decide_adjustment),
            ("Void salary", self.void_salary),
            ("View detail", self.view_detail),
        ):
            button = QPushButton(i18n.t(label))
            button.clicked.connect(handler)
            buttons.addWidget(button)
            self.action_buttons[label] = button
        root.addLayout(buttons)

        self.table = _table([i18n.t(h) for h in self.SALARY_HEADERS])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        root.addWidget(self.table, 1)
        self.dashboard_label = QLabel()
        self.dashboard_label.setWordWrap(True)
        root.addWidget(self.dashboard_label)
        self.summary = QLabel()
        root.addWidget(self.summary)
        self._load_filters()
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(i18n.t("Teacher salary"))
        self.period_label.setText(i18n.t("Period"))
        self.teacher_label.setText(i18n.t("Teacher"))
        self.search_edit.setPlaceholderText(i18n.t("Search code or name…"))
        self.refresh_button.setText(i18n.t("Refresh"))
        for index, value in enumerate(self.STATUS_OPTIONS):
            self.status_combo.setItemText(index, i18n.t(value) if value else i18n.t("All"))
        for key, button in self.action_buttons.items():
            button.setText(i18n.t(key))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.SALARY_HEADERS])
        self._update_filter_texts()
        self.refresh()

    def _update_filter_texts(self):
        for index in range(self.period_combo.count()):
            data = self.period_combo.itemData(index)
            if data and len(data) > 2:
                self.period_combo.setItemText(
                    index, f"{data[2]} ({i18n.t(data[1])})")
        self.teacher_combo.setItemText(0, i18n.t("All teachers"))
        for index in range(1, self.teacher_combo.count()):
            data = self.teacher_combo.itemData(index)
            if data and data[0]:
                self.teacher_combo.setItemText(index, data[0])
        if self.course_combo.count():
            self.course_combo.setItemText(0, i18n.t("All courses"))

    def _load_filters(self):
        self.period_combo.blockSignals(True)
        self.teacher_combo.blockSignals(True)
        self.course_combo.blockSignals(True)
        self.period_combo.clear()
        for period in payroll.list_periods():
            label = f"{period.period_start} .. {period.period_end}"
            self.period_combo.addItem(f"{label} ({i18n.t(period.status)})",
                                      (period.period_id, period.status, label))
        self.teacher_combo.clear()
        self.teacher_combo.addItem("", None)
        for teacher in svc.list_teachers(include_inactive=True):
            label = f"{teacher.teacher_code} — {teacher.first_name} {teacher.last_name or ''}".strip()
            self.teacher_combo.addItem(label, (label, teacher.teacher_id))
        self.course_combo.clear()
        self.course_combo.addItem(i18n.t("All courses"), None)
        for course in courses.list_courses(include_inactive=True):
            self.course_combo.addItem(f"{course.course_code} — {course.course_name}", course.course_id)
        self.period_combo.blockSignals(False)
        self.teacher_combo.blockSignals(False)
        self.course_combo.blockSignals(False)
        self._update_filter_texts()
        self.refresh()

    def _period_id(self):
        data = self.period_combo.currentData()
        return data[0] if data else None

    def _teacher_id(self):
        data = self.teacher_combo.currentData()
        return data[1] if data else None

    def refresh(self, *_):
        period_id = self._period_id()
        teacher_id = self._teacher_id()
        course_id = self.course_combo.currentData()
        status_filter = self.status_combo.currentData() or None
        search_query = self.search_edit.text().strip() or None
        if course_id is not None or search_query:
            salaries = payroll.list_salaries_filtered(
                period_id=period_id, teacher_query=search_query,
                course_id=course_id, status=status_filter,
            )
            if teacher_id is not None:
                salaries = [s for s in salaries if s.teacher_id == teacher_id]
        else:
            salaries = payroll.list_salaries(
                period_id=period_id, teacher_id=teacher_id, status=status_filter
            )
        self.salaries = salaries
        teachers = {t.teacher_id: t for t in svc.list_teachers(include_inactive=True)}
        rows = []
        for salary in salaries:
            teacher = teachers.get(salary.teacher_id)
            rows.append([
                teacher.teacher_code if teacher else "",
                " ".join(p for p in (teacher.first_name, teacher.last_name or "") if p) if teacher else "",
                svc.percent_text(salary.commission_basis_points),
                f"{salary.gross_commission_minor / 100:,.2f}",
                f"{(getattr(salary, 'refund_deduction_minor', 0) or 0) / 100:,.2f}",
                f"{salary.adjustment_minor / 100:,.2f}",
                f"{salary.net_salary_minor / 100:,.2f}",
                i18n.t(salary.status),
                (salary.calculated_at or "")[:19],
            ])
        _fill(self.table, rows, [s.salary_id for s in salaries])
        try:
            summary = payroll.salary_payment_summary(period_id=period_id, teacher_id=teacher_id)
            self.dashboard_label.setText(
                f"{i18n.t('DRAFT')}: {summary['DRAFT']['count']} | "
                f"{i18n.t('APPROVED')}: {summary['APPROVED']['count']} | "
                f"{i18n.t('PARTIALLY_PAID')}: {summary['PARTIALLY_PAID']['count']} | "
                f"{i18n.t('PAID')}: {summary['PAID']['count']} | "
                f"{i18n.t('VOID')}: {summary['VOID']['count']}"
            )
            self.summary.setText(
                i18n.t("Net total: {net} AFN — Paid: {paid} AFN — Outstanding: {out} AFN").format(
                    net=f"{summary['NET_TOTAL_MINOR'] / 100:,.2f}",
                    paid=f"{summary['PAID_TOTAL_MINOR'] / 100:,.2f}",
                    out=f"{summary['OUTSTANDING_MINOR'] / 100:,.2f}")
            )
        except SQLAlchemyError:
            self.dashboard_label.setText("")
            self.summary.setText("")
        self.current_salary_id = salaries[0].salary_id if salaries else None

    def _selected_salary_id(self):
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) is not None:
                return item.data(Qt.UserRole)
        return self.current_salary_id

    def _need_period(self):
        period_id = self._period_id()
        if period_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"),
                                    i18n.t("Create a financial period in Monthly closing first."))
        return period_id

    def _need_teacher(self):
        teacher_id = self._teacher_id()
        if teacher_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Choose a teacher first."))
        return teacher_id

    def calculate(self):
        period_id = self._need_period()
        teacher_id = self._need_teacher()
        if period_id is None or teacher_id is None:
            return
        try:
            preview = payroll.preview_salary(teacher_id, period_id)
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        notes = "\n".join(preview["notes"][:10])
        message = i18n.t("Gross commission: {gross} AFN from {lines} received-fee lines.").format(
            gross=f"{preview['gross_commission_minor'] / 100:,.2f}", lines=len(preview["lines"]))
        if notes:
            message += "\n" + notes
        if QMessageBox.question(self, i18n.t("Calculate salary"), message) != QMessageBox.Yes:
            return
        try:
            payroll.calculate_salary(teacher_id, period_id, "Administrator")
            self.refresh()
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def _prompt_credentials(self, title: str) -> tuple[str | None, str | None] | None:
        if admins.current_session() is not None:
            return None, None
        username, ok = QInputDialog.getText(self, i18n.t(title), i18n.t("Administrator username"))
        if not ok:
            return None
        password, ok = QInputDialog.getText(
            self, i18n.t(title), i18n.t("Administrator password"), echo=QLineEdit.Password
        )
        if not ok:
            return None
        return username.strip(), password

    def approve(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        creds = self._prompt_credentials("Approve salary")
        if creds is None:
            return
        username, password = creds
        try:
            payroll.approve_salary_authorized(salary_id, username=username, password=password)
            self.refresh()
        except (payroll.PayrollError, admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def pay(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        try:
            detail = payroll.salary_detail(salary_id)
            outstanding = f"{detail['outstanding_minor'] / 100:,.2f}"
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        if not payroll.list_accounts():
            QMessageBox.information(self, i18n.t("Pay salary"), i18n.t("No active financial account exists."))
            return
        dialog = PaymentDialog(self, outstanding)
        if not dialog.exec():
            return
        values = dialog.values()
        try:
            payroll.record_salary_payment(
                salary_id, values["account_id"], values["amount"], values["paid_at"],
                values["method"], values["receipt_no"], "Administrator")
            self.refresh()
        except (payroll.PayrollError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def reverse_payment(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        try:
            detail = payroll.salary_detail(salary_id)
        except (payroll.PayrollError, SQLAlchemyError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        confirmed = [p for p in detail["payments"] if p.status == "CONFIRMED"]
        if not confirmed:
            QMessageBox.information(self, i18n.t("Reverse payment"), i18n.t("There is no confirmed payment to reverse."))
            return
        options = [f"{p.salary_payment_id}: {p.receipt_no} — {p.amount_minor / 100:,.2f} AFN" for p in confirmed]
        choice, ok = QInputDialog.getItem(self, i18n.t("Reverse payment"), i18n.t("Receipt"), options, 0, False)
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Reverse payment"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        payment_id = int(choice.split(":", 1)[0])
        try:
            payroll.reverse_salary_payment(payment_id, reason.strip(), "Administrator")
            self.refresh()
        except (payroll.PayrollError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def add_adjustment(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        types = ["BONUS", "DEDUCTION", "CORRECTION", "REVERSAL"]
        labels = [i18n.t(t) for t in types]
        choice, ok = QInputDialog.getItem(self, i18n.t("Add adjustment"), i18n.t("Type"), labels, 0, False)
        if not ok:
            return
        amount, ok = QInputDialog.getText(self, i18n.t("Add adjustment"), i18n.t("Amount (AFN)"))
        if not ok or not amount.strip():
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Add adjustment"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        try:
            payroll.request_salary_adjustment(
                salary_id, types[labels.index(choice)], amount.strip(), reason.strip(), "Administrator")
            self.refresh()
        except (payroll.PayrollError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def decide_adjustment(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        try:
            adjustments = [a for a in payroll.list_salary_adjustments(salary_id) if a.status == "PENDING"]
        except SQLAlchemyError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        if not adjustments:
            QMessageBox.information(self, i18n.t("Decide adjustment"), i18n.t("No pending adjustment exists."))
            return
        options = [f"{a.adjustment_id}: {a.adjustment_type} {a.amount_minor / 100:,.2f} AFN — {a.reason}"
                   for a in adjustments]
        choice, ok = QInputDialog.getItem(self, i18n.t("Decide adjustment"), i18n.t("Adjustment"), options, 0, False)
        if not ok:
            return
        decisions = ["APPROVED", "REJECTED"]
        decision, ok = QInputDialog.getItem(self, i18n.t("Decide adjustment"), i18n.t("Status"),
                                            [i18n.t(d) for d in decisions], 0, False)
        if not ok:
            return
        creds = self._prompt_credentials("Decide adjustment")
        if creds is None:
            return
        username, password = creds
        adjustment_id = int(choice.split(":", 1)[0])
        try:
            payroll.decide_salary_adjustment_authorized(
                adjustment_id,
                decisions[[i18n.t(d) for d in decisions].index(decision)],
                username=username,
                password=password,
            )
            self.refresh()
        except (payroll.PayrollError, admins.AdministrationError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def void_salary(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Void salary"), i18n.t("Reason"))
        if not ok or not reason.strip():
            return
        try:
            payroll.void_salary(salary_id, reason.strip(), "Administrator")
            self.refresh()
        except (payroll.PayrollError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def view_detail(self):
        salary_id = self._selected_salary_id()
        if salary_id is None:
            QMessageBox.information(self, i18n.t("Teacher salary"), i18n.t("Select a salary first."))
            return
        dialog = SalaryDetailDialog(self, salary_id)
        dialog.exec()
