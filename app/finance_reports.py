# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Traceable financial reports (13 reports) with formula lines, dual dates and safe exports."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape

from sqlalchemy import func, or_, select

from app import calendar_utils, fee_service, finance_service
from app.academic_models import Teacher
from app.fee_models import (
    FeeAdjustment,
    MonthlyFeeCharge,
    Payment,
    StudentFeeAssignment,
)
from app.finance_models import (
    CashMovement,
    Expense,
    ExpenseCategory,
    FinancialAccount,
    FinancialCloseSnapshot,
    FinancialPeriod,
    Refund,
    SalaryPayment,
    TeacherSalary,
)
from app.models import AuditLog, Student

REPORT_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("DAILY_COLLECTION", "Daily collection report"),
    ("MONTHLY_COLLECTION", "Monthly collection report"),
    ("STUDENT_BALANCES", "Student balances report"),
    ("OUTSTANDING_FEES", "Outstanding fees report"),
    ("DISCOUNTS_WAIVERS", "Discounts and waivers report"),
    ("REFUNDS", "Refunds report"),
    ("EXPENSES", "Expenses report"),
    ("TEACHER_SALARY_EXPENSES", "Teacher salary expenses report"),
    ("CASH_ACCOUNT_STATEMENT", "Cash account statement"),
    ("BANK_ACCOUNT_STATEMENT", "Bank account statement"),
    ("INCOME_EXPENSE_SUMMARY", "Income and expense summary"),
    ("MONTHLY_CLOSING_REPORT", "Monthly closing report"),
    ("FINANCIAL_AUDIT_REPORT", "Financial audit report"),
)


class FinanceReportError(ValueError):
    pass


def _afn(puls: int) -> str:
    return f"{Decimal(puls) / Decimal(100):,.2f}"


def _dec(val: Decimal | float) -> str:
    return f"{Decimal(val):,.2f}"


def _now_as_of() -> str:
    today = datetime.now(timezone.utc).date()
    return calendar_utils.format_dual_date(today)


def _safe_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + text
    if text.startswith("-"):
        try:
            float(text.replace(",", ""))
        except ValueError:
            return "'" + text
    return text


def _report(title: str, headers: list[str], rows: list[list], totals: list | None = None, *, formula: str = "") -> dict:
    return {
        "title": title,
        "headers": headers,
        "rows": rows,
        "totals": totals or [],
        "formula": formula,
        "as_of": _now_as_of(),
    }


def _default_range(start_date: str | None, end_date: str | None) -> tuple[str, str]:
    today = date.today()
    s = start_date or today.replace(day=1).isoformat()
    e = end_date or today.isoformat()
    date.fromisoformat(s)
    date.fromisoformat(e)
    if e < s:
        raise FinanceReportError("Report end date cannot precede start date.")
    return s, e


def report_daily_collection(target_date: str | None = None) -> dict:
    day = target_date or date.today().isoformat()
    date.fromisoformat(day)
    payments = fee_service.list_student_payments(start_date=day, end_date=day, include_void=False)
    rows = []
    tot_recv = tot_alloc = tot_unalloc = Decimal(0)
    for item in payments:
        p = item["payment"]
        st = item["student"]
        acct = item["account"]
        rows.append([
            p.receipt_no,
            calendar_utils.format_dual_date(p.paid_at),
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            p.payment_method,
            p.reference_no or "",
            acct.account_name if acct else "Unreconciled",
            _dec(item["amount"]),
            _dec(item["allocated"]),
            _dec(item["unallocated"]),
        ])
        tot_recv += item["amount"]
        tot_alloc += item["allocated"]
        tot_unalloc += item["unallocated"]
    return _report(
        "Daily collection report",
        ["Receipt", "Date (Greg / SH)", "Student code", "Student", "Method", "Reference",
         "Account", "Received (AFN)", "Allocated (AFN)", "Credit (AFN)"],
        rows,
        ["Total", day, "", f"{len(rows)} receipts", "", "", "", _dec(tot_recv), _dec(tot_alloc), _dec(tot_unalloc)],
        formula="Total received = SUM(non-void payments on day); Credit = Received - Allocated",
    )


def report_monthly_collection(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    payments = fee_service.list_student_payments(start_date=s, end_date=e, include_void=False)
    by_method: dict[str, Decimal] = {"CASH": Decimal(0), "BANK": Decimal(0), "MOBILE": Decimal(0), "OTHER": Decimal(0)}
    rows = []
    tot = Decimal(0)
    for item in payments:
        p = item["payment"]
        st = item["student"]
        by_method[p.payment_method] = by_method.get(p.payment_method, Decimal(0)) + item["amount"]
        tot += item["amount"]
        rows.append([
            p.receipt_no,
            calendar_utils.format_dual_date(p.paid_at),
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            p.payment_method,
            p.reference_no or "",
            _dec(item["amount"]),
            item["allocation_status"],
        ])
    return _report(
        "Monthly collection report",
        ["Receipt", "Date (Greg / SH)", "Student code", "Student", "Method", "Reference", "Amount (AFN)", "Status"],
        rows,
        [
            "Totals", f"{s}..{e}",
            f"CASH {_dec(by_method['CASH'])}", f"BANK {_dec(by_method['BANK'])}",
            f"MOBILE {_dec(by_method['MOBILE'])}", f"OTHER {_dec(by_method['OTHER'])}",
            _dec(tot), f"{len(rows)} receipts",
        ],
        formula="Collection = SUM(non-void payments dated in [start, end]); broken out by method without double counting",
    )


def report_student_balances(academic_year_id: int | None = None) -> dict:
    ledger = fee_service.monthly_ledger(academic_year_id=academic_year_id)
    grouped: dict[int, dict] = {}
    for row in ledger["rows"]:
        sid = row["student_id"]
        entry = grouped.setdefault(sid, {
            "code": row["student_code"],
            "name": row["name"],
            "charges": Decimal(0),
            "discounts": Decimal(0),
            "paid": Decimal(0),
            "balance": Decimal(0),
        })
        entry["charges"] += row["amount_due"]
        entry["discounts"] += row["discount"]
        entry["paid"] += row["paid"]
        entry["balance"] += row["balance"]
    rows = []
    tot_ch = tot_dis = tot_paid = tot_bal = tot_cr = Decimal(0)
    for sid in sorted(grouped, key=lambda k: grouped[k]["code"]):
        g = grouped[sid]
        credit = fee_service.student_unapplied_credit(sid)
        net = max(Decimal(0), g["charges"] - g["discounts"])
        rows.append([
            g["code"], g["name"], _dec(g["charges"]), _dec(g["discounts"]),
            _dec(net), _dec(g["paid"]), _dec(g["balance"]), _dec(credit),
        ])
        tot_ch += g["charges"]
        tot_dis += g["discounts"]
        tot_paid += g["paid"]
        tot_bal += g["balance"]
        tot_cr += credit
    return _report(
        "Student balances report",
        ["Student code", "Student", "Charges (AFN)", "Discounts (AFN)", "Net due (AFN)",
         "Allocated paid (AFN)", "Balance (AFN)", "Unallocated credit (AFN)"],
        rows,
        ["Total", f"{len(rows)} students", _dec(tot_ch), _dec(tot_dis),
         _dec(max(Decimal(0), tot_ch - tot_dis)), _dec(tot_paid), _dec(tot_bal), _dec(tot_cr)],
        formula="Net due = Charges - Discounts/Waivers/Scholarships; Balance = Net due - Allocated paid",
    )


def report_outstanding_fees(academic_year_id: int | None = None) -> dict:
    ledger = fee_service.monthly_ledger(academic_year_id=academic_year_id)
    today = date.today()
    rows = []
    tot_bal = Decimal(0)
    for row in ledger["rows"]:
        if row["balance"] <= 0:
            continue
        days_overdue = max(0, (today - row["due_date"]).days)
        rows.append([
            row["student_code"], row["name"], f"{row['year']:04d}-{row['month']:02d}",
            calendar_utils.format_dual_date(row["due_date"]),
            str(days_overdue), _dec(row["amount_due"]), _dec(row["discount"]),
            _dec(row["paid"]), _dec(row["balance"]), row["status"],
        ])
        tot_bal += row["balance"]
    return _report(
        "Outstanding fees report",
        ["Student code", "Student", "Gregorian month", "Due date (Greg / SH)", "Days overdue",
         "Charge (AFN)", "Discount (AFN)", "Paid (AFN)", "Balance (AFN)", "Status"],
        rows,
        ["Total outstanding", f"{len(rows)} charges", "", "", "", "", "", "", _dec(tot_bal), ""],
        formula="Outstanding = SUM(MAX(0, amount_due - discounts - allocated_paid)) for open charges",
    )


def report_discounts_waivers(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    with finance_service.SessionLocal() as db:
        stmt = (
            select(FeeAdjustment, StudentFeeAssignment, Student, MonthlyFeeCharge)
            .join(StudentFeeAssignment, StudentFeeAssignment.id == FeeAdjustment.student_fee_assignment_id)
            .join(Student, Student.student_id == StudentFeeAssignment.student_id)
            .outerjoin(MonthlyFeeCharge, MonthlyFeeCharge.id == FeeAdjustment.monthly_fee_charge_id)
            .where(FeeAdjustment.created_at >= s, FeeAdjustment.created_at <= e + "T23:59:59.999999")
            .order_by(FeeAdjustment.created_at.desc(), FeeAdjustment.id.desc())
        )
        rows = []
        tot = Decimal(0)
        for adj, _sfa, st, ch in db.execute(stmt).all():
            amt = Decimal(adj.amount)
            tot += amt
            rows.append([
                calendar_utils.format_dual_date(adj.created_at),
                st.student_code,
                f"{st.first_name} {st.last_name or ''}".strip(),
                adj.adjustment_type,
                f"{ch.billing_year:04d}-{ch.billing_month:02d}" if ch else "",
                _dec(amt),
                adj.approved_by or "",
                adj.reason,
            ])
    return _report(
        "Discounts and waivers report",
        ["Date (Greg / SH)", "Student code", "Student", "Type", "Charge month",
         "Amount (AFN)", "Approved by", "Reason"],
        rows,
        ["Total", f"{len(rows)} adjustments", "", "", "", _dec(tot), "", ""],
        formula="Total concessions = SUM(fee_adjustments.amount) across DISCOUNT/WAIVER/SCHOLARSHIP/CORRECTION",
    )


def report_refunds(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    with finance_service.SessionLocal() as db:
        stmt = (
            select(Refund, Payment, Student, FinancialAccount)
            .join(Payment, Payment.id == Refund.payment_id)
            .join(Student, Student.student_id == Payment.student_id)
            .outerjoin(FinancialAccount, FinancialAccount.account_id == Refund.account_id)
            .where(Refund.created_at >= s, Refund.created_at <= e + "T23:59:59.999999")
            .order_by(Refund.refund_id.desc())
        )
        rows = []
        tot_paid = 0
        for ref, pay, st, acct in db.execute(stmt).all():
            if ref.status == "PAID":
                tot_paid += ref.amount_minor
            rows.append([
                str(ref.refund_id),
                pay.receipt_no,
                st.student_code,
                f"{st.first_name} {st.last_name or ''}".strip(),
                ref.status,
                _afn(ref.amount_minor),
                calendar_utils.format_dual_date(ref.paid_at) if ref.paid_at else "",
                acct.account_name if acct else "",
                ref.reason,
            ])
    return _report(
        "Refunds report",
        ["Refund ID", "Receipt", "Student code", "Student", "Status", "Amount (AFN)",
         "Paid at (Greg / SH)", "Account", "Reason"],
        rows,
        ["Paid total", f"{len(rows)} refunds", "", "", "", _afn(tot_paid), "", "", ""],
        formula="Paid refunds = SUM(fee_refunds.amount_minor WHERE status='PAID')",
    )


def report_expenses(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    items = finance_service.list_expenses(start_date=s, end_date=e, include_void=True)
    rows = []
    tot_app = tot_paid = tot_rem = 0
    for item in items:
        exp: Expense = item["expense"]
        cat: ExpenseCategory = item["category"]
        if exp.status == "APPROVED":
            tot_app += exp.amount_minor
            tot_paid += item["paid_minor"]
            tot_rem += item["remaining_minor"]
        rows.append([
            str(exp.expense_id),
            calendar_utils.format_dual_date(exp.incurred_on),
            cat.name,
            exp.recipient_name or "",
            exp.description,
            exp.status,
            _afn(exp.amount_minor),
            _afn(item["paid_minor"]),
            _afn(item["remaining_minor"]),
        ])
    return _report(
        "Expenses report",
        ["ID", "Incurred (Greg / SH)", "Category", "Recipient", "Description",
         "Status", "Amount (AFN)", "Paid (AFN)", "Remaining (AFN)"],
        rows,
        ["Approved total", f"{s}..{e}", "", "", "", "", _afn(tot_app), _afn(tot_paid), _afn(tot_rem)],
        formula="Approved expenses = SUM(expenses.amount_minor WHERE status='APPROVED'); Remaining = Approved - Paid",
    )


def report_teacher_salary_expenses(period_id: int | None = None) -> dict:
    with finance_service.SessionLocal() as db:
        stmt = (
            select(TeacherSalary, Teacher, FinancialPeriod)
            .join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id)
            .join(FinancialPeriod, FinancialPeriod.period_id == TeacherSalary.period_id)
            .order_by(FinancialPeriod.period_start.desc(), Teacher.teacher_code)
        )
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        paid_map = {
            sid: int(total or 0)
            for sid, total in db.execute(
                select(SalaryPayment.salary_id, func.coalesce(func.sum(SalaryPayment.amount_minor), 0))
                .where(SalaryPayment.status == "CONFIRMED")
                .group_by(SalaryPayment.salary_id)
            ).all()
        }
        rows = []
        tot_net = tot_paid = tot_out = 0
        for sal, t, per in db.execute(stmt).all():
            paid = paid_map.get(sal.salary_id, 0)
            out = 0 if sal.status == "VOID" else max(0, sal.net_salary_minor - paid)
            if sal.status in ("APPROVED", "PARTIALLY_PAID", "PAID"):
                tot_net += sal.net_salary_minor
                tot_paid += paid
                tot_out += out
            rows.append([
                f"{per.period_start}..{per.period_end}",
                t.teacher_code,
                f"{t.first_name} {t.last_name or ''}".strip(),
                sal.status,
                _afn(sal.gross_commission_minor),
                _afn(getattr(sal, "refund_deduction_minor", 0) or 0),
                _afn(sal.adjustment_minor),
                _afn(sal.net_salary_minor),
                _afn(paid),
                _afn(out),
            ])
    return _report(
        "Teacher salary expenses report",
        ["Period", "Teacher code", "Teacher", "Status", "Gross comm (AFN)", "Refund ded (AFN)",
         "Adjustments (AFN)", "Net salary (AFN)", "Paid (AFN)", "Outstanding (AFN)"],
        rows,
        ["Recognized total", "", "", "", "", "", "", _afn(tot_net), _afn(tot_paid), _afn(tot_out)],
        formula="Recognized salary expense = SUM(net_salary_minor WHERE status IN (APPROVED, PARTIALLY_PAID, PAID))",
    )


def _account_statement(account_type: str, title: str, account_id: int | None = None,
                       start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    with finance_service.SessionLocal() as db:
        acct_stmt = select(FinancialAccount).where(FinancialAccount.account_type == account_type)
        if account_id is not None:
            acct_stmt = acct_stmt.where(FinancialAccount.account_id == account_id)
        accounts = list(db.scalars(acct_stmt.order_by(FinancialAccount.account_name)).all())
        if not accounts:
            return _report(title, ["Account", "Date (Greg / SH)", "Source", "Ref", "In (AFN)", "Out (AFN)", "Running (AFN)"], [], [])
        aids = [a.account_id for a in accounts]
        opening = sum(a.opening_balance_minor for a in accounts if a.opening_date <= e)
        prior_rows = db.execute(
            select(CashMovement.direction, func.coalesce(func.sum(CashMovement.amount_minor), 0))
            .where(
                CashMovement.account_id.in_(aids),
                CashMovement.status == "CONFIRMED",
                CashMovement.occurred_at < s,
            )
            .group_by(CashMovement.direction)
        ).all()
        for direction, amt in prior_rows:
            opening += int(amt or 0) if direction == "IN" else -int(amt or 0)
        movements = db.execute(
            select(CashMovement, FinancialAccount)
            .join(FinancialAccount, FinancialAccount.account_id == CashMovement.account_id)
            .where(
                CashMovement.account_id.in_(aids),
                CashMovement.status == "CONFIRMED",
                CashMovement.occurred_at >= s,
                CashMovement.occurred_at <= e + "T23:59:59.999999",
            )
            .order_by(CashMovement.occurred_at, CashMovement.movement_id)
        ).all()
        running = opening
        tot_in = tot_out = 0
        rows = [["(Opening balance)", s, "", "", "", "", _afn(opening)]]
        for mov, acct in movements:
            in_amt = mov.amount_minor if mov.direction == "IN" else 0
            out_amt = mov.amount_minor if mov.direction == "OUT" else 0
            running += in_amt - out_amt
            tot_in += in_amt
            tot_out += out_amt
            rows.append([
                acct.account_name,
                calendar_utils.format_dual_date(mov.occurred_at),
                mov.source_type,
                mov.source_id,
                _afn(in_amt) if in_amt else "",
                _afn(out_amt) if out_amt else "",
                _afn(running),
            ])
    return _report(
        title,
        ["Account", "Date (Greg / SH)", "Source", "Ref", "In (AFN)", "Out (AFN)", "Running (AFN)"],
        rows,
        ["Closing balance", f"{s}..{e}", "", "", _afn(tot_in), _afn(tot_out), _afn(running)],
        formula="Closing = Opening_at_start + SUM(CONFIRMED IN) - SUM(CONFIRMED OUT)",
    )


def report_cash_account_statement(account_id: int | None = None, start_date: str | None = None, end_date: str | None = None) -> dict:
    return _account_statement("CASH", "Cash account statement", account_id, start_date, end_date)


def report_bank_account_statement(account_id: int | None = None, start_date: str | None = None, end_date: str | None = None) -> dict:
    return _account_statement("BANK", "Bank account statement", account_id, start_date, end_date)


def report_income_expense_summary(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    vals = finance_service.financial_summary(s, e)
    rows = [
        ["1. Total charges billed (memo — accrual)", _afn(vals["total_charges_minor"]), "MonthlyFeeCharge.due_date in range"],
        ["2. Total discounts / waivers / scholarships (memo)", _afn(vals["total_discounts_minor"]), "FeeAdjustment on charges due in range"],
        ["3. Cash fee payments collected", _afn(vals["cash_collected_minor"]), "Non-void CASH payments"],
        ["4. Bank fee payments collected", _afn(vals["bank_collected_minor"]), "Non-void BANK payments"],
        ["4b. Mobile / other fee payments collected", _afn(vals["other_method_collected_minor"]), "Non-void MOBILE/OTHER payments"],
        ["5. Unallocated student credits (within receipts)", _afn(vals["unallocated_credit_minor"]), "Received - Allocated on period payments"],
        ["6. Paid refunds", _afn(vals["refunds_minor"]), "PAID Refund + REFUNDS corrections"],
        ["7a. Teacher salary recognized (accrual expense)", _afn(vals["salary_recognized_minor"]), "APPROVED/PARTIALLY_PAID/PAID overlapping period"],
        ["7b. Teacher salary paid (cash outflow)", _afn(vals["salary_paid_minor"]), "CONFIRMED SalaryPayment in range"],
        ["8. Other operational expenses (approved)", _afn(vals["expenses_minor"]), "APPROVED Expense + EXPENSES corrections"],
        ["9. Other income (confirmed)", _afn(vals["other_income_minor"]), "CONFIRMED OtherIncome + OTHER_INCOME corrections"],
        ["10. Net cash movement (excl. transfers)", _afn(vals["net_cash_movement_minor"]), "Period IN - OUT + correction cash effect"],
        ["10b. Combined cash + bank balance (cumulative)", _afn(vals["cash_bank_balance_minor"]), "Opening + IN - OUT through end (NOT profit)"],
        ["11. Accounting profit / loss", _afn(vals["profit_loss_minor"]), "Fee income + Other income - Refunds - Expenses - Salary recognized"],
    ]
    return _report(
        "Income and expense summary",
        ["Line item", "Amount (AFN)", "Source / basis"],
        rows,
        ["Net Profit / Loss", _afn(vals["profit_loss_minor"]), f"{s}..{e}"],
        formula="P&L = (Fee income + Other income) - (Refunds + Approved expenses + Recognized teacher salary); Cash balance ≠ Profit",
    )


def report_monthly_closing_report(period_id: int | None = None) -> dict:
    with finance_service.SessionLocal() as db:
        stmt = select(FinancialPeriod).order_by(FinancialPeriod.period_start.desc())
        if period_id is not None:
            stmt = stmt.where(FinancialPeriod.period_id == period_id)
        periods = list(db.scalars(stmt).all())
        rows = []
        for p in periods:
            snap = db.scalar(
                select(FinancialCloseSnapshot)
                .where(FinancialCloseSnapshot.period_id == p.period_id)
                .order_by(FinancialCloseSnapshot.generation.desc())
                .limit(1)
            )
            rows.append([
                f"{p.period_start} .. {p.period_end}",
                calendar_utils.format_solar_hijri(p.period_start),
                p.status,
                str(p.reopen_count),
                (p.approved_at or "")[:19],
                (p.closed_at or "")[:19],
                _afn(snap.fee_income_minor) if snap else "",
                _afn(snap.expenses_minor + snap.salary_minor) if snap else "",
                _afn(snap.profit_loss_minor) if snap else "",
                _afn(snap.cash_minor + snap.bank_minor) if snap else "",
                (snap.source_hash[:16] + "…") if snap else "",
            ])
    return _report(
        "Monthly closing report",
        ["Period (Gregorian)", "Start (SH)", "Status", "Reopens", "Approved at", "Closed at",
         "Fee income (AFN)", "Expenses+Sal (AFN)", "P&L (AFN)", "Cash+Bank (AFN)", "Snapshot hash"],
        rows,
        formula="Immutable SHA-256 hash covers [fees, refunds, other_income, expenses, salary, receivable, payable, cash, bank, profit_loss]",
    )


def report_financial_audit_report(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _default_range(start_date, end_date)
    with finance_service.SessionLocal() as db:
        rows_db = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.action_date >= s,
                AuditLog.action_date <= e + "T23:59:59.999999",
                or_(
                    AuditLog.source_module.in_(("fee_service", "finance_service", "payroll_service")),
                    AuditLog.action.like("FEE_%"),
                    AuditLog.action.like("%REFUND%"),
                    AuditLog.action.like("%EXPENSE%"),
                    AuditLog.action.like("%FINANCIAL%"),
                    AuditLog.action.like("%SALARY%"),
                    AuditLog.action.like("%INCOME%"),
                ),
            )
            .order_by(AuditLog.log_id.desc())
            .limit(500)
        ).all()
        rows = [
            [
                calendar_utils.format_dual_date(r.action_date),
                r.actor or "",
                r.action_type or r.action,
                f"{r.entity_type or ''}#{r.entity_id or ''}".strip("#"),
                r.result or "SUCCESS",
                r.description or r.changed_fields or "",
            ]
            for r in rows_db
        ]
    return _report(
        "Financial audit report",
        ["Date (Greg / SH)", "Actor", "Action", "Entity", "Result", "Details"],
        rows,
        ["Total events", str(len(rows)), "", "", "", f"{s}..{e}"],
        formula="Append-only AuditLog entries (SQLite triggers block UPDATE/DELETE)",
    )


REPORT_BUILDERS = {
    "DAILY_COLLECTION": report_daily_collection,
    "MONTHLY_COLLECTION": report_monthly_collection,
    "STUDENT_BALANCES": report_student_balances,
    "OUTSTANDING_FEES": report_outstanding_fees,
    "DISCOUNTS_WAIVERS": report_discounts_waivers,
    "REFUNDS": report_refunds,
    "EXPENSES": report_expenses,
    "TEACHER_SALARY_EXPENSES": report_teacher_salary_expenses,
    "CASH_ACCOUNT_STATEMENT": report_cash_account_statement,
    "BANK_ACCOUNT_STATEMENT": report_bank_account_statement,
    "INCOME_EXPENSE_SUMMARY": report_income_expense_summary,
    "MONTHLY_CLOSING_REPORT": report_monthly_closing_report,
    "FINANCIAL_AUDIT_REPORT": report_financial_audit_report,
}


def build_report(code: str, **kwargs) -> dict:
    builder = REPORT_BUILDERS.get(code)
    if builder is None:
        raise FinanceReportError(f"Unknown financial report: {code}")
    return builder(**kwargs)


def export_csv(report: dict, path: str) -> str:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_safe_csv_cell(report["title"]), _safe_csv_cell("as of " + report.get("as_of", _now_as_of()))])
        if report.get("formula"):
            writer.writerow([_safe_csv_cell("Formula: " + report["formula"])])
        writer.writerow([_safe_csv_cell(h) for h in report["headers"]])
        for row in report["rows"]:
            writer.writerow([_safe_csv_cell(c) for c in row])
        if report.get("totals"):
            writer.writerow([_safe_csv_cell(c) for c in report["totals"]])
    return path


def _report_html(report: dict) -> str:
    cols = max(1, len(report["headers"]))
    width = f"{100 / cols:.2f}%"
    head = "".join(f'<th width="{width}">{escape(str(h))}</th>' for h in report["headers"])
    body = ["".join(f"<td>{escape(str(v))}</td>" for v in row) for row in report["rows"]]
    rows_html = "".join(f"<tr>{r}</tr>" for r in body)
    if report.get("totals"):
        tot = "".join(f"<td><b>{escape(str(v))}</b></td>" for v in report["totals"])
        rows_html += f"<tr>{tot}</tr>"
    formula_html = f"<p><i>{escape(report['formula'])}</i></p>" if report.get("formula") else ""
    return (
        f"<h2>{escape(report['title'])}</h2>"
        f"<p>As of {escape(report.get('as_of', _now_as_of()))}</p>"
        f"{formula_html}"
        f"<table border='1' cellspacing='0' cellpadding='4' width='100%'><tr>{head}</tr>{rows_html}</table>"
    )


def export_pdf(report: dict, path: str) -> str:
    from PySide6.QtGui import QPdfWriter, QTextDocument

    writer = QPdfWriter(path)
    writer.setResolution(300)
    doc = QTextDocument()
    doc.setHtml(_report_html(report))
    doc.print_(writer)
    return path


def print_report(report: dict, parent=None) -> bool:
    from PySide6.QtGui import QTextDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter

    printer = QPrinter()
    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QPrintDialog.Accepted:
        return False
    doc = QTextDocument()
    doc.setHtml(_report_html(report))
    doc.print_(printer)
    return True
