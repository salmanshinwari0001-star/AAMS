
"""Teacher management reports with CSV (Excel-friendly), PDF and print output.

Reports are computed live from service data; nothing is copied into stored
figures. PDF and print use the existing PySide6 stack (QTextDocument /
QPdfWriter / QPrintDialog) and are imported lazily so reporting data can be
built and tested without a Qt display.
"""
from __future__ import annotations

import csv
from datetime import date

from sqlalchemy import func, select

from app import payroll_service, teacher_service
from app.academic_models import (
    Teacher,
    TeacherAttendance,
    TeacherCommissionRate,
    TeacherDocument,
    TeacherLeave,
    TeacherQualification,
)
from app.database import SessionLocal
from app.finance_models import (
    FinancialPeriod,
    SalaryPayment,
    TeacherSalary,
    TeacherSalaryLine,
)


class ReportError(ValueError):
    pass


def _afn(puls: int | None) -> str:
    return f"{(puls or 0) / 100:,.2f}"


def _bps(bps: int | None) -> str:
    return teacher_service.percent_text(bps) + ("%" if bps is not None else "")


def _teacher_name(teacher: Teacher | None) -> str:
    if not teacher:
        return ""
    return " ".join(part for part in (teacher.first_name, teacher.last_name) if part)


REPORT_DEFINITIONS = (
    ("TEACHER_DIRECTORY", "Teacher directory"),
    ("TEACHER_PROFILE", "Teacher profile report"),
    ("TEACHER_ASSIGNMENTS", "Teacher course assignment report"),
    ("TEACHERS_BY_COURSE", "Teachers by course report"),
    ("TEACHER_WORKLOAD", "Teacher workload report"),
    ("COMMISSION_RATES", "Teacher commission rate history"),
    ("TEACHER_ATTENDANCE", "Teacher attendance report"),
    ("TEACHER_LEAVES", "Teacher leave report"),
    ("MONTHLY_COMMISSION", "Monthly commission calculation report"),
    ("SALARY_REGISTER", "Monthly salary register"),
    ("SALARY_ADJUSTMENTS", "Salary adjustments report"),
    ("SALARY_PAYMENTS", "Salary payment report"),
    ("OUTSTANDING_SALARIES", "Outstanding salary report"),
    ("QUALIFICATIONS_DOCUMENTS", "Teacher qualifications and documents report"),
    ("PAYROLL_SUMMARY", "Payroll summary report"),
)


def _safe_csv_cell(value) -> str:
    text = str(value) if value is not None else ""
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _report(title: str, headers: list[str], rows: list[list[str]], totals: list[str] | None = None,
            formula: str | None = None) -> dict:
    return {"title": title, "headers": headers, "rows": rows, "totals": totals or [], "formula": formula or ""}


def report_teacher_directory(include_inactive: bool = True, query: str | None = None) -> dict:
    teachers = teacher_service.list_teachers(include_inactive=include_inactive, query=query)
    rows = []
    active = 0
    for t in teachers:
        if t.status == "Active":
            active += 1
        rate = teacher_service.effective_rate(t.teacher_id)
        rows.append([
            t.teacher_code, _teacher_name(t), t.father_name or "", t.phone or "",
            t.specialty or "", t.employment_type or "", t.joining_date,
            _bps(rate), t.status,
        ])
    return _report(
        "Teacher directory",
        ["Code", "Name", "Father name", "Phone", "Specialty", "Employment type",
         "Joining date", "Commission %", "Status"],
        rows,
        ["Total", str(len(teachers)), f"Active: {active}", "", "", "", "", "", ""],
    )


def report_teacher_profile(teacher_id: int) -> dict:
    profile = teacher_service.teacher_profile(teacher_id)
    teacher = profile["teacher"]
    rows = [
        ["Code", teacher.teacher_code],
        ["Name", _teacher_name(teacher)],
        ["Father name", teacher.father_name or ""],
        ["Gender", teacher.gender or ""],
        ["Date of birth", teacher.date_of_birth or ""],
        ["Phone", teacher.phone or ""],
        ["Email", teacher.email or ""],
        ["National ID", teacher_service.mask_national_id(teacher.national_id)],
        ["Salary type", getattr(teacher, "salary_type", None) or "COMMISSION"],
        ["Province", teacher.province or ""],
        ["District", teacher.district or ""],
        ["Address", teacher.address or ""],
        ["Specialty", teacher.specialty or ""],
        ["Education level", teacher.education_level or ""],
        ["Employment type", teacher.employment_type or ""],
        ["Joining date", teacher.joining_date],
        ["Status", teacher.status],
        ["Current commission %", _bps(profile["current_commission_bps"])],
        ["Emergency contact", " ".join(p for p in (teacher.emergency_contact_name or "", teacher.emergency_contact_phone or "") if p)],
        ["Notes", teacher.notes or ""],
        ["Qualifications", str(len(profile["qualifications"]))],
        ["Documents", str(len(profile["documents"]))],
        ["Course assignments", str(len(profile["assignments"]))],
        ["Attendance records", str(len(profile["attendance"]))],
        ["Leave requests", str(len(profile["leaves"]))],
    ]
    return _report("Teacher profile report", ["Field", "Value"], rows)


def report_teacher_assignments(teacher_id: int | None = None, offering_id: int | None = None,
                               active_only: bool = False) -> dict:
    rows = []
    for item in teacher_service.list_assignments(teacher_id=teacher_id, offering_id=offering_id,
                                                 active_only=active_only):
        assignment, teacher, offering = item["assignment"], item["teacher"], item["offering"]
        rows.append([
            teacher.teacher_code, _teacher_name(teacher), offering.class_code,
            offering.section_name or offering.batch_name or "", assignment.valid_from,
            assignment.valid_to or "", _bps(item["effective_bps"]),
            _bps(item["override_bps"]) if item["override_bps"] is not None else "Default",
            assignment.status, assignment.confirmed_by,
        ])
    return _report(
        "Teacher course assignment report",
        ["Teacher code", "Teacher", "Offering", "Section", "Valid from", "Valid to",
         "Effective commission %", "Override %", "Status", "Confirmed by"],
        rows,
    )


def report_commission_rates(teacher_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(TeacherCommissionRate, Teacher)
                .join(Teacher, Teacher.teacher_id == TeacherCommissionRate.teacher_id))
        if teacher_id is not None:
            stmt = stmt.where(TeacherCommissionRate.teacher_id == teacher_id)
        rows = []
        for rate, teacher in db.execute(stmt.order_by(
                Teacher.teacher_code, TeacherCommissionRate.effective_from.desc())).all():
            rows.append([
                teacher.teacher_code, _teacher_name(teacher), _bps(rate.commission_basis_points),
                rate.effective_from, rate.effective_to or "", rate.reason or "",
                rate.created_by, rate.created_at,
            ])
    return _report(
        "Teacher commission rate history",
        ["Teacher code", "Teacher", "Commission %", "Effective from", "Effective to",
         "Reason", "Created by", "Created at"],
        rows,
    )


def report_teacher_attendance(teacher_id: int | None = None, start_date: str | None = None,
                              end_date: str | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(TeacherAttendance, Teacher)
                .join(Teacher, Teacher.teacher_id == TeacherAttendance.teacher_id))
        if teacher_id is not None:
            stmt = stmt.where(TeacherAttendance.teacher_id == teacher_id)
        if start_date:
            stmt = stmt.where(TeacherAttendance.attendance_date >= start_date)
        if end_date:
            stmt = stmt.where(TeacherAttendance.attendance_date <= end_date)
        rows = []
        counts: dict[str, int] = {}
        for record, teacher in db.execute(stmt.order_by(
                TeacherAttendance.attendance_date.desc(), TeacherAttendance.attendance_id.desc())).all():
            counts[record.status] = counts.get(record.status, 0) + 1
            rows.append([
                teacher.teacher_code, _teacher_name(teacher), record.attendance_date,
                record.status, record.remarks or "",
            ])
    total = sum(counts.values())
    totals = ["Total records: " + str(total)] + [f"{k}: {v}" for k, v in sorted(counts.items())] + [""]
    return _report(
        "Teacher attendance report",
        ["Teacher code", "Teacher", "Date", "Status", "Remarks"],
        rows, totals,
    )


def report_teacher_leaves(teacher_id: int | None = None, status: str | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(TeacherLeave, Teacher)
                .join(Teacher, Teacher.teacher_id == TeacherLeave.teacher_id))
        if teacher_id is not None:
            stmt = stmt.where(TeacherLeave.teacher_id == teacher_id)
        if status:
            stmt = stmt.where(TeacherLeave.status == status.upper())
        rows = []
        for leave, teacher in db.execute(stmt.order_by(TeacherLeave.start_date.desc(), TeacherLeave.leave_id.desc())).all():
            rows.append([
                teacher.teacher_code, _teacher_name(teacher), leave.leave_type,
                leave.start_date, leave.end_date, leave.status, leave.reason,
                leave.requested_by or "", leave.decided_by or "",
            ])
    return _report(
        "Teacher leave report",
        ["Teacher code", "Teacher", "Leave type", "Start date", "End date", "Status",
         "Reason", "Requested by", "Decided by"],
        rows,
    )


def report_monthly_commission(period_id: int, teacher_id: int | None = None) -> dict:
    with SessionLocal() as db:
        period = db.get(FinancialPeriod, period_id)
        if not period:
            raise ReportError("Financial period not found.")
        salaries = list(db.scalars(select(TeacherSalary).where(
            TeacherSalary.period_id == period_id,
            TeacherSalary.status != "VOID",
        ).order_by(TeacherSalary.teacher_id)).all())
        if teacher_id is not None:
            salaries = [s for s in salaries if s.teacher_id == teacher_id]
        rows = []
        total = 0
        for salary in salaries:
            teacher = db.get(Teacher, salary.teacher_id)
            lines = list(db.scalars(select(TeacherSalaryLine).where(
                TeacherSalaryLine.salary_id == salary.salary_id).order_by(TeacherSalaryLine.line_id)).all())
            received = sum(line.commission_base_minor for line in lines if line.line_type == "FEE_RECEIVED")
            refunded = sum(line.commission_base_minor for line in lines if line.line_type == "REFUND_ADJUSTMENT")
            total += salary.net_salary_minor
            rows.append([
                teacher.teacher_code if teacher else "", _teacher_name(teacher),
                str(len([line for line in lines if line.line_type == "FEE_RECEIVED"])),
                str(len([line for line in lines if line.line_type == "REFUND_ADJUSTMENT"])),
                _afn(received), _afn(refunded), _bps(salary.commission_basis_points),
                _afn(salary.gross_commission_minor), _afn(salary.adjustment_minor),
                _afn(salary.net_salary_minor), salary.status,
            ])
        return _report(
            "Monthly commission calculation report",
            ["Teacher code", "Teacher", "Received lines", "Refund lines", "Received base (AFN)",
             "Refund base (AFN)", "Rate %", "Gross commission (AFN)", "Adjustments (AFN)",
             "Net salary (AFN)", "Status"],
            rows,
            ["Total", "", "", "", "", "", "", "", "", _afn(total), ""],
            formula="Gross = max(0, sum(FEE_RECEIVED commission) - sum(REFUND_ADJUSTMENT deduction)); Net = max(0, Gross - Fine + Approved Adjustments).",
        )


def report_salary_register(period_id: int | None = None, teacher_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(TeacherSalary, Teacher, FinancialPeriod)
                .join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id)
                .join(FinancialPeriod, FinancialPeriod.period_id == TeacherSalary.period_id))
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            stmt = stmt.where(TeacherSalary.teacher_id == teacher_id)
        rows = []
        total_net = total_paid = 0
        for salary, teacher, period in db.execute(stmt.order_by(
                FinancialPeriod.period_start.desc(), Teacher.teacher_code)).all():
            paid = int(db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).where(
                SalaryPayment.salary_id == salary.salary_id, SalaryPayment.status == "CONFIRMED")) or 0)
            total_net += salary.net_salary_minor
            total_paid += paid
            rows.append([
                period.period_start + " .. " + period.period_end, teacher.teacher_code,
                _teacher_name(teacher), _afn(salary.gross_commission_minor),
                _afn(salary.adjustment_minor), _afn(salary.net_salary_minor),
                _afn(paid), _afn(max(0, salary.net_salary_minor - paid)), salary.status,
            ])
        return _report(
            "Monthly salary register",
            ["Period", "Teacher code", "Teacher", "Gross commission (AFN)", "Adjustments (AFN)",
             "Net salary (AFN)", "Paid (AFN)", "Outstanding (AFN)", "Status"],
            rows,
            ["Total", "", "", "", "", _afn(total_net), _afn(total_paid),
             _afn(max(0, total_net - total_paid)), ""],
            formula="Outstanding = max(0, Net salary - Confirmed payments). Net salary = max(0, Gross - Fine + Approved adjustments).",
        )


def report_salary_payments(period_id: int | None = None, teacher_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(SalaryPayment, TeacherSalary, Teacher)
                .join(TeacherSalary, TeacherSalary.salary_id == SalaryPayment.salary_id)
                .join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id))
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            stmt = stmt.where(TeacherSalary.teacher_id == teacher_id)
        rows = []
        total = 0
        for payment, salary, teacher in db.execute(stmt.order_by(
                SalaryPayment.paid_at.desc(), SalaryPayment.salary_payment_id.desc())).all():
            if payment.status == "CONFIRMED":
                total += payment.amount_minor
            rows.append([
                payment.receipt_no, teacher.teacher_code, _teacher_name(teacher),
                str(salary.salary_id), payment.paid_at[:10], payment.payment_method,
                _afn(payment.amount_minor), payment.status,
                payment.void_reason or "",
            ])
        return _report(
            "Salary payment report",
            ["Receipt", "Teacher code", "Teacher", "Salary ID", "Paid at", "Method",
             "Amount (AFN)", "Status", "Reversal reason"],
            rows,
            ["Confirmed total", "", "", "", "", "", _afn(total), "", ""],
        )


def report_outstanding_salaries(period_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (select(TeacherSalary, Teacher, FinancialPeriod)
                .join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id)
                .join(FinancialPeriod, FinancialPeriod.period_id == TeacherSalary.period_id)
                .where(TeacherSalary.status.in_(("APPROVED", "PARTIALLY_PAID"))))
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        rows = []
        total = 0
        for salary, teacher, period in db.execute(stmt.order_by(FinancialPeriod.period_start.desc())).all():
            paid = int(db.scalar(select(func.coalesce(func.sum(SalaryPayment.amount_minor), 0)).where(
                SalaryPayment.salary_id == salary.salary_id,
                SalaryPayment.status == "CONFIRMED",
            )) or 0)
            outstanding = max(0, salary.net_salary_minor - paid)
            total += outstanding
            rows.append([
                period.period_start + " .. " + period.period_end, teacher.teacher_code,
                _teacher_name(teacher), _afn(salary.net_salary_minor), _afn(paid),
                _afn(outstanding), salary.status,
            ])
        return _report(
            "Outstanding salary report",
            ["Period", "Teacher code", "Teacher", "Net salary (AFN)", "Paid (AFN)",
             "Outstanding (AFN)", "Status"],
            rows,
            ["Total outstanding", "", "", "", "", _afn(total), ""],
        )


def report_qualifications_documents(teacher_id: int | None = None) -> dict:
    rows = []
    with SessionLocal() as db:
        q_stmt = (select(TeacherQualification, Teacher)
                  .join(Teacher, Teacher.teacher_id == TeacherQualification.teacher_id))
        if teacher_id is not None:
            q_stmt = q_stmt.where(TeacherQualification.teacher_id == teacher_id)
        for q, teacher in db.execute(q_stmt.order_by(Teacher.teacher_code, TeacherQualification.qualification_id)).all():
            rows.append([
                "Qualification", teacher.teacher_code, _teacher_name(teacher), q.title,
                q.institution or "", q.level or "",
                f"{q.start_year or ''}-{q.end_year or ''}" if (q.start_year or q.end_year) else "",
                q.grade or "", q.certificate_no or "",
            ])
        d_stmt = (select(TeacherDocument, Teacher)
                  .join(Teacher, Teacher.teacher_id == TeacherDocument.teacher_id))
        if teacher_id is not None:
            d_stmt = d_stmt.where(TeacherDocument.teacher_id == teacher_id)
        for d, teacher in db.execute(d_stmt.order_by(Teacher.teacher_code, TeacherDocument.document_id)).all():
            rows.append([
                "Document", teacher.teacher_code, _teacher_name(teacher), d.title,
                d.original_name or "", d.document_type, d.mime_type or "",
                f"{(d.size_bytes or 0) / 1024:.1f} KB", d.uploaded_at[:10],
            ])
    return _report(
        "Teacher qualifications and documents report",
        ["Kind", "Teacher code", "Teacher", "Title", "Institution / file", "Level / type",
         "Years / MIME", "Grade / size", "Certificate / uploaded"],
        rows,
    )


def report_payroll_summary(period_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = select(FinancialPeriod).order_by(FinancialPeriod.period_start.desc())
        periods = list(db.scalars(stmt).all())
        if period_id is not None:
            periods = [p for p in periods if p.period_id == period_id]
        rows = []
        total_net = total_paid = total_out = 0
        for period in periods:
            summary = payroll_service.salary_payment_summary(period_id=period.period_id)
            total_net += summary["NET_TOTAL_MINOR"]
            total_paid += summary["PAID_TOTAL_MINOR"]
            total_out += summary["OUTSTANDING_MINOR"]
            rows.append([
                period.period_start + " .. " + period.period_end, period.status,
                str(summary["DRAFT"]["count"]), str(summary["APPROVED"]["count"]),
                str(summary["PARTIALLY_PAID"]["count"]), str(summary["PAID"]["count"]),
                str(summary["VOID"]["count"]), _afn(summary["NET_TOTAL_MINOR"]),
                _afn(summary["PAID_TOTAL_MINOR"]), _afn(summary["OUTSTANDING_MINOR"]),
            ])
        return _report(
            "Payroll summary report",
            ["Period", "Period status", "Draft", "Approved", "Partially paid", "Paid",
             "Void", "Net total (AFN)", "Paid total (AFN)", "Outstanding (AFN)"],
            rows,
            ["Total", "", "", "", "", "", "", _afn(total_net), _afn(total_paid), _afn(total_out)],
            formula="Net = SUM(non-void teacher_salaries.net_salary_minor); Paid = SUM(CONFIRMED salary_payments); Outstanding = Net - Paid",
        )


def report_teachers_by_course(active_only: bool = True) -> dict:
    from app.academic_models import ClassOffering, Course, OfferingTeacherAssignment

    with SessionLocal() as db:
        stmt = (
            select(Course, ClassOffering, OfferingTeacherAssignment, Teacher)
            .join(ClassOffering, ClassOffering.course_id == Course.course_id)
            .join(OfferingTeacherAssignment, OfferingTeacherAssignment.offering_id == ClassOffering.class_id)
            .join(Teacher, Teacher.teacher_id == OfferingTeacherAssignment.teacher_id)
            .order_by(Course.course_name, ClassOffering.class_code, Teacher.teacher_code)
        )
        if active_only:
            stmt = stmt.where(OfferingTeacherAssignment.status == "Active")
        rows = []
        for course, offering, assign, teacher in db.execute(stmt).all():
            rate = (
                assign.commission_basis_points
                if assign.commission_basis_points is not None
                else teacher_service._effective_rate_in_session(db, teacher.teacher_id, assign.valid_from)
            )
            rows.append([
                course.course_code, course.course_name, offering.class_code,
                teacher.teacher_code, _teacher_name(teacher),
                assign.valid_from, assign.valid_to or "", _bps(rate), assign.status,
            ])
    return _report(
        "Teachers by course report",
        ["Course code", "Course", "Offering", "Teacher code", "Teacher",
         "Valid from", "Valid to", "Commission %", "Status"],
        rows,
    )


def report_teacher_workload() -> dict:
    from app.academic_models import OfferingSchedule, OfferingTeacherAssignment
    from app.models import Enrollment

    with SessionLocal() as db:
        teachers = list(db.scalars(select(Teacher).where(Teacher.status == "Active").order_by(Teacher.teacher_code)).all())
        rows = []
        for teacher in teachers:
            assigns = list(db.scalars(select(OfferingTeacherAssignment).where(
                OfferingTeacherAssignment.teacher_id == teacher.teacher_id,
                OfferingTeacherAssignment.status == "Active",
            )).all())
            offering_ids = sorted({a.offering_id for a in assigns})
            sessions = 0
            minutes = 0
            students_count = 0
            if offering_ids:
                scheds = list(db.scalars(select(OfferingSchedule).where(
                    OfferingSchedule.offering_id.in_(offering_ids),
                    OfferingSchedule.status == "Active",
                )).all())
                sessions = len(scheds)
                for s in scheds:
                    h1, m1 = map(int, s.start_time.split(":"))
                    h2, m2 = map(int, s.end_time.split(":"))
                    minutes += max(0, (h2 * 60 + m2) - (h1 * 60 + m1))
                students_count = int(db.scalar(
                    select(func.count(Enrollment.enrollment_id)).where(
                        Enrollment.class_id.in_(offering_ids),
                        Enrollment.enrollment_status == "Active",
                    )
                ) or 0)
            rows.append([
                teacher.teacher_code, _teacher_name(teacher), str(len(offering_ids)),
                str(sessions), f"{minutes / 60:.1f}", str(students_count),
            ])
    return _report(
        "Teacher workload report",
        ["Teacher code", "Teacher", "Active offerings", "Weekly sessions", "Weekly hours", "Active students"],
        rows,
    )


def report_salary_adjustments(period_id: int | None = None, teacher_id: int | None = None) -> dict:
    from app.finance_models import TeacherSalaryAdjustment

    with SessionLocal() as db:
        stmt = (
            select(TeacherSalaryAdjustment, TeacherSalary, Teacher, FinancialPeriod)
            .join(TeacherSalary, TeacherSalary.salary_id == TeacherSalaryAdjustment.salary_id)
            .join(Teacher, Teacher.teacher_id == TeacherSalary.teacher_id)
            .join(FinancialPeriod, FinancialPeriod.period_id == TeacherSalary.period_id)
            .order_by(TeacherSalaryAdjustment.adjustment_id.desc())
        )
        if period_id is not None:
            stmt = stmt.where(TeacherSalary.period_id == period_id)
        if teacher_id is not None:
            stmt = stmt.where(TeacherSalary.teacher_id == teacher_id)
        rows = []
        approved_total = 0
        for adj, salary, teacher, period in db.execute(stmt).all():
            if adj.status == "APPROVED":
                approved_total += adj.amount_minor
            rows.append([
                period.period_start + " .. " + period.period_end,
                teacher.teacher_code, _teacher_name(teacher), str(salary.salary_id),
                adj.adjustment_type, _afn(adj.amount_minor), adj.reason, adj.status,
                adj.requested_by or "", (adj.approved_at or "")[:19],
            ])
    return _report(
        "Salary adjustments report",
        ["Period", "Teacher code", "Teacher", "Salary ID", "Type", "Amount (AFN)",
         "Reason", "Status", "Requested by", "Approved at"],
        rows,
        ["Approved net total", "", "", "", "", _afn(approved_total), "", "", "", ""],
    )


REPORT_BUILDERS = {
    "TEACHER_DIRECTORY": report_teacher_directory,
    "TEACHER_PROFILE": report_teacher_profile,
    "TEACHER_ASSIGNMENTS": report_teacher_assignments,
    "TEACHERS_BY_COURSE": report_teachers_by_course,
    "TEACHER_WORKLOAD": report_teacher_workload,
    "COMMISSION_RATES": report_commission_rates,
    "TEACHER_ATTENDANCE": report_teacher_attendance,
    "TEACHER_LEAVES": report_teacher_leaves,
    "MONTHLY_COMMISSION": report_monthly_commission,
    "SALARY_REGISTER": report_salary_register,
    "SALARY_ADJUSTMENTS": report_salary_adjustments,
    "SALARY_PAYMENTS": report_salary_payments,
    "OUTSTANDING_SALARIES": report_outstanding_salaries,
    "QUALIFICATIONS_DOCUMENTS": report_qualifications_documents,
    "PAYROLL_SUMMARY": report_payroll_summary,
}


def build_report(code: str, **params) -> dict:
    builder = REPORT_BUILDERS.get(code)
    if builder is None:
        raise ReportError("Unknown report.")
    builder_params = {k: v for k, v in params.items() if v is not None}
    if builder_params.get("period_id") is not None:
        with SessionLocal() as db:
            if db.get(FinancialPeriod, builder_params["period_id"]) is None:
                raise ReportError("Financial period not found.")
    if builder_params.get("teacher_id") is not None:
        with SessionLocal() as db:
            if db.get(Teacher, builder_params["teacher_id"]) is None:
                raise ReportError("Teacher not found.")
    try:
        return builder(**builder_params)
    except TypeError as exc:
        raise ReportError(f"Report parameters are invalid: {exc}") from exc


def report_as_of() -> str:
    return date.today().isoformat()


def export_csv(report: dict, path: str) -> str:
    """Write the report as formula-safe UTF-8 CSV (opens directly in Excel)."""
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_safe_csv_cell(report["title"]), "as of " + report_as_of()])
        if report.get("formula"):
            writer.writerow([_safe_csv_cell("Calculation formula: " + report["formula"])])
        writer.writerow([_safe_csv_cell(h) for h in report["headers"]])
        for row in report["rows"]:
            writer.writerow([_safe_csv_cell(cell) for cell in row])
        if report.get("totals"):
            writer.writerow([_safe_csv_cell(cell) for cell in report["totals"]])
    return path


def _report_html(report: dict) -> str:
    from html import escape

    cols = max(1, len(report["headers"]))
    width = f"{100 / cols:.2f}%"
    header_cells = "".join(f'<th width="{width}">{escape(str(h))}</th>' for h in report["headers"])
    body = []
    for row in report["rows"]:
        cells = "".join(f"<td>{escape(str(value))}</td>" for value in row)
        body.append(f"<tr>{cells}</tr>")
    if report.get("totals"):
        cells = "".join(f"<td><b>{escape(str(value))}</b></td>" for value in report["totals"])
        body.append(f"<tr>{cells}</tr>")
    formula_html = f"<p><i>{escape(report['formula'])}</i></p>" if report.get("formula") else ""
    return (
        f"<h2>{escape(report['title'])}</h2>"
        f"<p>As of {escape(report_as_of())}</p>"
        f"{formula_html}"
        "<table border='1' cellspacing='0' cellpadding='4' width='100%'>"
        f"<tr>{header_cells}</tr>{''.join(body)}</table>"
    )


def export_pdf(report: dict, path: str) -> str:
    """Render the report to a PDF file using Qt's QTextDocument/QPdfWriter."""
    from PySide6.QtGui import QPdfWriter, QTextDocument

    writer = QPdfWriter(path)
    writer.setResolution(300)
    document = QTextDocument()
    document.setHtml(_report_html(report))
    document.print_(writer)
    return path


def print_report(report: dict, parent=None) -> bool:
    """Print the report using the system print dialog; returns False when cancelled."""
    from PySide6.QtGui import QTextDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter

    printer = QPrinter(QPrinter.HighResolution)
    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QPrintDialog.Accepted:
        return False
    document = QTextDocument()
    document.setHtml(_report_html(report))
    document.print_(printer)
    return True
