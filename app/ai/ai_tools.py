"""Narrowly scoped AAMS tools wired directly to existing services.

Zero raw SQL, zero shell commands, zero Python eval/exec, zero unrestricted
file access. Read-only tools are enabled by default; all write tools queue
human-approval previews and preserve financial closing, adjustment, reversal,
salary, and audit restrictions already enforced by AAMS.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app import (
    attendance_policy_service,
    course_service,
    fee_service,
    finance_service,
    payroll_service,
    student_attendance_service,
    student_relations,
    student_service,
    teacher_service,
    voice_service,
)
from app.ai import database_manager, web_search_service
from app.ai.ai_security import wrap_untrusted_content
from app.ai.tool_registry import AIToolSpec, ToolRegistry
from app.finance_service import _afn
from app.migration_service import CURRENT_SCHEMA_VERSION
from app.validation.student_schema import StudentInput

# --------------------------------------------------------------------------- Pydantic arg schemas

class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchStudentsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=100, description="Name, code, father name, or phone substring")
    include_inactive: bool = Field(default=False, description="Whether to include inactive students")
    limit: int = Field(default=15, ge=1, le=50, description="Maximum rows to return")


class StudentIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: int = Field(ge=1, description="Internal student ID")


class ListTeachersArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=100)
    include_inactive: bool = Field(default=False)


class TeacherIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teacher_id: int = Field(ge=1, description="Teacher ID")


class DateRangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: str = Field(description="Start date YYYY-MM-DD")
    end_date: str = Field(description="End date YYYY-MM-DD")


class FeeLedgerArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    academic_year_id: int | None = Field(default=None, ge=1)
    billing_month: int | None = Field(default=None, ge=1, le=12)
    status_filter: str | None = Field(default=None, max_length=30)


class AttendanceSummaryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offering_id: int | None = Field(default=None, ge=1)
    program_id: int | None = Field(default=None, ge=1)
    start_date: str | None = Field(default=None, description="YYYY-MM-DD")
    end_date: str | None = Field(default=None, description="YYYY-MM-DD")


class TeacherAttendanceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teacher_id: int | None = Field(default=None, ge=1)
    start_date: str | None = Field(default=None, description="YYYY-MM-DD")
    end_date: str | None = Field(default=None, description="YYYY-MM-DD")


class ListSalariesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_id: int | None = Field(default=None, ge=1)
    teacher_id: int | None = Field(default=None, ge=1)


class WebSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=300, description="Online search query")
    max_results: int = Field(default=5, ge=1, le=10)


class FetchWebpageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=500, description="Public http(s) URL to retrieve")


class ProposeStudentArgs(StudentInput):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class ProposeDeactivateStudentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=300)


class ProposeGuardianLinkArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: int = Field(ge=1)
    full_name: str = Field(min_length=1, max_length=200)
    phone_primary: str = Field(min_length=3, max_length=40)
    relationship: str = Field(default="Guardian", max_length=60)
    is_primary: bool = Field(default=False)


class ProposeStudentAttendanceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: int = Field(ge=1)
    attendance_date: str = Field(description="YYYY-MM-DD")
    status: Literal["PRESENT", "ABSENT", "LATE", "APPROVED_LEAVE", "UNAPPROVED_ABSENCE"]
    remarks: str = Field(default="", max_length=300)


class ProposeTeacherAttendanceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teacher_id: int = Field(ge=1)
    attendance_date: str = Field(description="YYYY-MM-DD")
    status: Literal["PRESENT", "ABSENT", "LATE", "APPROVED_LEAVE", "UNAPPROVED_ABSENCE"]
    remarks: str = Field(default="", max_length=300)


class LowAttendanceAlertsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    threshold_percent: float = Field(default=75.0, ge=0.0, le=100.0)
    min_unapproved: int = Field(default=3, ge=0, le=365)
    program_id: int | None = Field(default=None, ge=1)
    offering_id: int | None = Field(default=None, ge=1)
    start_date: str | None = None
    end_date: str | None = None


class FinesPreviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: str | None = None
    end_date: str | None = None
    program_id: int | None = Field(default=None, ge=1)
    offering_id: int | None = Field(default=None, ge=1)
    teacher_id: int | None = Field(default=None, ge=1)


class ListLeavesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"] | None = None


class ProposeStudentLeaveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: int = Field(ge=1)
    leave_type: Literal["ANNUAL", "SICK", "EMERGENCY", "UNPAID", "OTHER"]
    start_date: str = Field(description="YYYY-MM-DD")
    end_date: str = Field(description="YYYY-MM-DD")
    reason: str = Field(min_length=2, max_length=300)


class ProposeTeacherLeaveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teacher_id: int = Field(ge=1)
    leave_type: Literal["ANNUAL", "SICK", "EMERGENCY", "UNPAID", "OTHER"]
    start_date: str = Field(description="YYYY-MM-DD")
    end_date: str = Field(description="YYYY-MM-DD")
    reason: str = Field(min_length=2, max_length=300)


class ProposeExpenseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: int = Field(ge=1)
    amount: str = Field(min_length=1, max_length=30, description="Amount in AFN, e.g. 250.00")
    incurred_on: str = Field(description="YYYY-MM-DD")
    description: str = Field(min_length=2, max_length=300)
    recipient_name: str | None = Field(default=None, max_length=150)
    status: Literal["DRAFT", "APPROVED"] = "DRAFT"


class ProposeOtherIncomeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1, max_length=100)
    amount: str = Field(min_length=1, max_length=30, description="Amount in AFN")
    received_at: str = Field(description="ISO timestamp or YYYY-MM-DDTHH:MM:SS")
    account_id: int = Field(ge=1)
    description: str | None = Field(default=None, max_length=300)


class ProposeFeePaymentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: int = Field(ge=1)
    amount: str = Field(min_length=1, max_length=30, description="Amount in AFN")
    allocations: dict[str, str] = Field(description="Map of charge_id string to AFN amount string")
    account_id: int = Field(ge=1, description="Active AFN financial account receiving the funds")
    payment_method: Literal["CASH", "BANK", "MOBILE", "OTHER"] = "CASH"
    notes: str | None = Field(default=None, max_length=300)


class ProposeBackupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="ai-manual", max_length=32)


class ProposeResetArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="Requested fresh database", max_length=300)


# --------------------------------------------------------------------------- Read-only handlers

def _search_students(args: SearchStudentsArgs, _actor: str) -> dict[str, Any]:
    rows = student_service.search_students(query=args.query, include_inactive=args.include_inactive)
    # Minimize personal information in search results (omit email/address/notes).
    items = [
        {
            "student_id": s.student_id,
            "student_code": s.student_code,
            "full_name": f"{s.first_name} {s.last_name or ''}".strip(),
            "father_name": s.father_name,
            "status": s.status,
        }
        for s in rows[: args.limit]
    ]
    return {"count": len(rows), "returned": len(items), "students": items}


def _get_student_summary(args: StudentIdArgs, _actor: str) -> dict[str, Any]:
    matches = [s for s in student_service.search_students("", include_inactive=True) if s.student_id == args.student_id]
    if not matches:
        return {"found": False, "student_id": args.student_id}
    s = matches[0]
    rel = student_relations.list_student_relationships(s.student_id)
    fees = fee_service.student_balance_summary(s.student_id)
    guardians = [
        {"full_name": g.full_name, "relationship": link.relationship, "is_primary": bool(link.is_primary)}
        for link, g in rel.get("guardians", [])
    ]
    enrollments = [
        {"enrollment_id": e.enrollment_id, "program": p.program_name, "status": e.enrollment_status, "start_date": e.start_date}
        for e, p in rel.get("enrollments", [])
    ]
    return {
        "found": True,
        "student": {
            "student_id": s.student_id,
            "student_code": s.student_code,
            "full_name": f"{s.first_name} {s.last_name or ''}".strip(),
            "father_name": s.father_name,
            "admission_date": s.admission_date,
            "status": s.status,
        },
        "guardians_count": len(guardians),
        "guardians": guardians,
        "enrollments": enrollments,
        "fee_balance": {k: str(v) for k, v in fees.items()},
    }


def _list_programs_and_offerings(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    programs = course_service.list_programs(include_inactive=False)
    courses = course_service.list_courses(include_inactive=False)
    offerings = course_service.list_offerings(include_inactive=False)
    return {
        "programs": [{"program_id": p.program_id, "code": p.program_code, "name": p.program_name} for p in programs[:50]],
        "courses": [{"course_id": c.course_id, "program_id": c.program_id, "code": c.course_code, "name": c.course_name} for c in courses[:50]],
        "offerings": [
            {"offering_id": o.class_id, "class_code": o.class_code, "section": o.section_name,
             "start_date": o.start_date, "end_date": o.end_date, "capacity": o.capacity}
            for o in offerings[:50]
        ],
    }


def _teacher_name(teacher) -> str:
    return f"{teacher.first_name} {teacher.last_name or ''}".strip()


def _list_teachers(args: ListTeachersArgs, _actor: str) -> dict[str, Any]:
    rows = teacher_service.list_teachers(include_inactive=args.include_inactive, query=args.query or None)
    return {
        "count": len(rows),
        "teachers": [
            {
                "teacher_id": t.teacher_id,
                "teacher_code": t.teacher_code,
                "full_name": _teacher_name(t),
                "status": t.status,
                "commission_percent": teacher_service.percent_text(teacher_service.effective_rate(t.teacher_id)),
            }
            for t in rows[:50]
        ],
    }


def _get_teacher_summary(args: TeacherIdArgs, _actor: str) -> dict[str, Any]:
    profile = teacher_service.teacher_profile(args.teacher_id)
    teacher = profile["teacher"]
    att = teacher_service.attendance_summary(teacher_id=args.teacher_id)
    return {
        "teacher_id": teacher.teacher_id,
        "teacher_code": teacher.teacher_code,
        "full_name": _teacher_name(teacher),
        "status": teacher.status,
        "effective_commission": teacher_service.percent_text(profile.get("current_commission_bps")),
        "assignments_count": len(profile.get("assignments", [])),
        "qualifications_count": len(profile.get("qualifications", [])),
        "attendance_summary": att,
    }


def _get_fee_ledger_summary(args: FeeLedgerArgs, _actor: str) -> dict[str, Any]:
    ledger = fee_service.monthly_ledger(
        academic_year_id=args.academic_year_id,
        billing_month=args.billing_month,
        status_filter=args.status_filter,
    )
    rows = ledger.get("rows", [])
    status_counts: dict[str, int] = {}
    for row in rows:
        st = row.get("status", "UNKNOWN")
        status_counts[st] = status_counts.get(st, 0) + 1
    return {
        "row_count": len(rows),
        "status_counts": status_counts,
        "totals": {k: str(v) for k, v in ledger.get("totals", {}).items()},
    }


def _get_student_fee_balance(args: StudentIdArgs, _actor: str) -> dict[str, Any]:
    summary = fee_service.student_balance_summary(args.student_id)
    credit = fee_service.student_unapplied_credit(args.student_id)
    return {
        "student_id": args.student_id,
        "summary": {k: str(v) for k, v in summary.items()},
        "unapplied_credit": str(credit),
    }


def _get_financial_summary(args: DateRangeArgs, _actor: str) -> dict[str, Any]:
    raw = finance_service.financial_summary(args.start_date, args.end_date)
    return {
        "start_date": args.start_date,
        "end_date": args.end_date,
        "summary_afn": {k: _afn(v) for k, v in raw.items()},
    }


def _list_financial_accounts(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    items = finance_service.list_financial_accounts(include_inactive=True)
    return {
        "accounts": [
            {
                "account_id": entry["account"].account_id,
                "name": entry["account"].account_name,
                "type": entry["account"].account_type,
                "active": bool(entry["account"].is_active),
                "balance_afn": _afn(entry["balance_minor"]),
            }
            for entry in items
        ]
    }


def _list_expenses_summary(args: DateRangeArgs, _actor: str) -> dict[str, Any]:
    items = finance_service.list_expenses(start_date=args.start_date, end_date=args.end_date)
    total_minor = sum(e["expense"].amount_minor for e in items if e["expense"].status != "VOID")
    paid_minor = sum(e["paid_minor"] for e in items)
    return {
        "count": len(items),
        "total_afn": _afn(total_minor),
        "paid_afn": _afn(paid_minor),
        "expenses": [
            {
                "expense_id": e["expense"].expense_id,
                "date": e["expense"].incurred_on,
                "category": e["category"].name if e.get("category") else "",
                "amount_afn": _afn(e["expense"].amount_minor),
                "paid_afn": _afn(e["paid_minor"]),
                "status": e["expense"].status,
            }
            for e in items[:30]
        ],
    }


def _list_other_income_summary(args: DateRangeArgs, _actor: str) -> dict[str, Any]:
    items = finance_service.list_other_income(start_date=args.start_date, end_date=args.end_date)
    total_minor = sum(i["income"].amount_minor for i in items if i["income"].status == "CONFIRMED")
    return {
        "count": len(items),
        "total_afn": _afn(total_minor),
        "items": [
            {
                "income_id": i["income"].income_id,
                "date": i["income"].received_at,
                "category": i["income"].category,
                "amount_afn": _afn(i["income"].amount_minor),
                "status": i["income"].status,
            }
            for i in items[:30]
        ],
    }


def _list_financial_periods(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    periods = payroll_service.list_periods()
    return {
        "periods": [
            {
                "period_id": p.period_id,
                "start": p.period_start,
                "end": p.period_end,
                "status": p.status,
                "reopen_count": p.reopen_count,
            }
            for p in periods[:50]
        ]
    }


def _list_teacher_salaries(args: ListSalariesArgs, _actor: str) -> dict[str, Any]:
    salaries = payroll_service.list_salaries(period_id=args.period_id, teacher_id=args.teacher_id)
    items = []
    for sal in salaries[:40]:
        detail = payroll_service.salary_detail(sal.salary_id)
        teacher = detail.get("teacher")
        items.append({
            "salary_id": sal.salary_id,
            "teacher": _teacher_name(teacher) if teacher else "",
            "status": sal.status,
            "net_afn": _afn(sal.net_salary_minor),
            "paid_afn": _afn(detail.get("paid_minor", 0)),
            "outstanding_afn": _afn(detail.get("outstanding_minor", 0)),
        })
    return {"count": len(salaries), "salaries": items}


def _get_student_attendance_summary(args: AttendanceSummaryArgs, _actor: str) -> dict[str, Any]:
    return student_attendance_service.student_attendance_summary(
        offering_id=args.offering_id,
        program_id=args.program_id,
        start_date=args.start_date,
        end_date=args.end_date,
    )


def _get_teacher_attendance_summary(args: TeacherAttendanceArgs, _actor: str) -> dict[str, Any]:
    return teacher_service.attendance_summary(
        teacher_id=args.teacher_id,
        start_date=args.start_date,
        end_date=args.end_date,
    )


def _get_student_low_attendance_alerts(args: LowAttendanceAlertsArgs, _actor: str) -> dict[str, Any]:
    alerts = student_attendance_service.low_attendance_alerts(
        threshold_percent=args.threshold_percent,
        min_unapproved=args.min_unapproved,
        offering_id=args.offering_id,
        program_id=args.program_id,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    return {
        "count": len(alerts),
        "alerts": [
            {
                "student_code": a["student"].student_code,
                "name": f"{a['student'].first_name} {a['student'].last_name or ''}".strip(),
                "total_days": a["TOTAL"],
                "rate_percent": a["RATE_PERCENT"],
                "unapproved_absences": a["UNAPPROVED_ABSENCE"],
                "reasons": a["alert_reasons"],
            }
            for a in alerts[:50]
        ],
    }


def _list_attendance_policies(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    rows = attendance_policy_service.list_policies()
    return {
        "count": len(rows),
        "policies": [
            {
                "policy_id": p.policy_id,
                "effective_from": p.effective_from,
                "effective_to": p.effective_to,
                "unapproved_absence_fine": attendance_policy_service.major_text(p.unapproved_absence_fine_minor),
                "late_fine": attendance_policy_service.major_text(p.late_fine_minor),
                "currency_code": p.currency_code,
            }
            for p in rows
        ],
    }


def _preview_attendance_fines(args: FinesPreviewArgs, _actor: str) -> dict[str, Any]:
    students = attendance_policy_service.calculate_student_fines_preview(
        args.start_date, args.end_date, program_id=args.program_id, offering_id=args.offering_id
    )
    teachers = attendance_policy_service.calculate_teacher_fines_preview(
        args.start_date, args.end_date, teacher_id=args.teacher_id
    )
    return {"read_only_preview": True, "students": students, "teachers": teachers}


def _list_student_leaves(args: ListLeavesArgs, _actor: str) -> dict[str, Any]:
    rows = student_attendance_service.list_student_leaves(status=args.status)
    return {
        "count": len(rows),
        "leaves": [
            {
                "leave_id": r["leave"].leave_id,
                "student_code": r["student"].student_code,
                "leave_type": r["leave"].leave_type,
                "start_date": r["leave"].start_date,
                "end_date": r["leave"].end_date,
                "status": r["leave"].status,
            }
            for r in rows[:50]
        ],
    }


def _list_teacher_leaves(args: ListLeavesArgs, _actor: str) -> dict[str, Any]:
    rows = teacher_service.list_leaves(status=args.status)
    return {
        "count": len(rows),
        "leaves": [
            {
                "leave_id": lv.leave_id,
                "teacher_id": lv.teacher_id,
                "leave_type": lv.leave_type,
                "start_date": lv.start_date,
                "end_date": lv.end_date,
                "status": lv.status,
            }
            for lv in rows[:50]
        ],
    }


def _get_exams_and_certificates_status(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    return {
        "exams_enabled": False,
        "certificates_enabled": False,
        "message": (
            "Exams and Certificates modules are documented in EXAM_CERTIFICATE_BACKUP_SETTINGS_DESIGN.py "
            f"but their database tables and services are not yet implemented in schema version {CURRENT_SCHEMA_VERSION}."
        ),
    }


def _get_database_inventory(_args: EmptyArgs, _actor: str) -> dict[str, Any]:
    return database_manager.inspect_database_inventory()


def _web_search(args: WebSearchArgs, _actor: str) -> dict[str, Any]:
    return web_search_service.search_web(args.query, max_results=args.max_results)


def _fetch_webpage(args: FetchWebpageArgs, _actor: str) -> dict[str, Any]:
    return web_search_service.fetch_webpage(args.url)


# --------------------------------------------------------------------------- Write handlers (executed ONLY post-approval)

def _exec_create_student(args: ProposeStudentArgs, actor: str) -> dict[str, Any]:
    data = args.model_dump(mode="json", exclude_none=True)
    duplicates = voice_service.find_possible_duplicates(data)
    student_id, code = student_service.save_student(data)
    return {"student_id": student_id, "student_code": code, "actor": actor, "duplicate_warnings": len(duplicates)}


def _exec_deactivate_student(args: ProposeDeactivateStudentArgs, actor: str) -> dict[str, Any]:
    student_service.deactivate_student(args.student_id)
    return {"student_id": args.student_id, "status": "Inactive", "reason": args.reason, "actor": actor}


def _exec_create_guardian_link(args: ProposeGuardianLinkArgs, actor: str) -> dict[str, Any]:
    guardian_id = student_relations.create_guardian(args.full_name, args.phone_primary)
    student_relations.link_guardian(args.student_id, guardian_id, args.relationship, is_primary=args.is_primary)
    return {"student_id": args.student_id, "guardian_id": guardian_id, "actor": actor}


def _exec_record_student_attendance(args: ProposeStudentAttendanceArgs, actor: str) -> dict[str, Any]:
    att_id = student_attendance_service.record_student_attendance(
        args.enrollment_id, args.attendance_date, args.status, remarks=args.remarks, actor=actor
    )
    return {"attendance_id": att_id, "status": args.status, "date": args.attendance_date}


def _exec_record_teacher_attendance(args: ProposeTeacherAttendanceArgs, actor: str) -> dict[str, Any]:
    att_id = teacher_service.record_attendance(
        args.teacher_id, args.attendance_date, args.status, remarks=args.remarks, actor=actor
    )
    return {"attendance_id": att_id, "status": args.status, "date": args.attendance_date}


def _exec_request_student_leave(args: ProposeStudentLeaveArgs, actor: str) -> dict[str, Any]:
    leave_id = student_attendance_service.request_student_leave(
        args.enrollment_id, args.leave_type, args.start_date, args.end_date, args.reason, actor=actor
    )
    return {"leave_id": leave_id, "status": "PENDING"}


def _exec_request_teacher_leave(args: ProposeTeacherLeaveArgs, actor: str) -> dict[str, Any]:
    leave_id = teacher_service.request_leave(
        args.teacher_id, args.leave_type, args.start_date, args.end_date, args.reason, actor=actor
    )
    return {"leave_id": leave_id, "status": "PENDING"}


def _exec_create_expense(args: ProposeExpenseArgs, actor: str) -> dict[str, Any]:
    expense_id = finance_service.create_expense(
        args.category_id, args.amount, args.incurred_on, args.description,
        recipient_name=args.recipient_name, actor=actor, status=args.status,
    )
    return {"expense_id": expense_id, "status": args.status, "amount": args.amount}


def _exec_record_other_income(args: ProposeOtherIncomeArgs, actor: str) -> dict[str, Any]:
    income_id = finance_service.record_other_income(
        args.category, args.amount, args.received_at, args.account_id,
        actor=actor, description=args.description,
    )
    return {"income_id": income_id, "amount": args.amount}


def _exec_record_fee_payment(args: ProposeFeePaymentArgs, actor: str) -> dict[str, Any]:
    alloc = {int(k): v for k, v in args.allocations.items()}
    payment_id, receipt_no = fee_service.record_payment(
        args.student_id, args.amount, alloc,
        payment_method=args.payment_method, received_by=actor, notes=args.notes,
        account_id=args.account_id,
    )
    return {"payment_id": payment_id, "receipt_no": receipt_no, "amount": args.amount}


def _exec_create_backup(args: ProposeBackupArgs, _actor: str) -> dict[str, Any]:
    return database_manager.create_managed_backup(label=args.label)


def _exec_refuse_direct_reset(_args: ProposeResetArgs, _actor: str) -> dict[str, Any]:
    raise ValueError(
        "Database reset cannot be executed through an AI tool. "
        "Open Database Manager -> Safe Start Fresh and complete separate administrator "
        f"authentication plus the typed '{database_manager.CONFIRMATION_PHRASE}' confirmation."
    )


def _student_preview(args: ProposeStudentArgs) -> str:
    data = args.model_dump(mode="json", exclude_none=True)
    dups = voice_service.find_possible_duplicates(data)
    lines = ["Create Student Record:"]
    for key, val in data.items():
        lines.append(f"  {key}: {val}")
    if dups:
        lines.append(f"WARNING: {len(dups)} possible duplicate student(s) found.")
    return "\n".join(lines)


def _build_default_registry() -> ToolRegistry:
    reg = ToolRegistry()

    # Read-only tools (enabled by default)
    read_specs = [
        AIToolSpec("search_students", "Search students by code, name, father name or phone (minimized PII).",
                   "Students", "read", SearchStudentsArgs, _search_students),
        AIToolSpec("get_student_summary", "Get a student's enrollments, guardians and fee balance summary.",
                   "Students", "read", StudentIdArgs, _get_student_summary),
        AIToolSpec("list_programs_and_offerings", "List active programs, courses and class offerings.",
                   "Courses", "read", EmptyArgs, _list_programs_and_offerings),
        AIToolSpec("list_teachers", "List teachers with codes, status and effective commission percent.",
                   "Teachers", "read", ListTeachersArgs, _list_teachers),
        AIToolSpec("get_teacher_summary", "Get teacher profile counts and attendance summary.",
                   "Teachers", "read", TeacherIdArgs, _get_teacher_summary),
        AIToolSpec("get_fee_ledger_summary", "Get aggregated monthly fee ledger counts and totals.",
                   "Fees", "read", FeeLedgerArgs, _get_fee_ledger_summary),
        AIToolSpec("get_student_fee_balance", "Get fee balance summary and unapplied credit for a student.",
                   "Fees", "read", StudentIdArgs, _get_student_fee_balance),
        AIToolSpec("get_financial_summary", "Get center financial overview in AFN for a date range.",
                   "Finance", "read", DateRangeArgs, _get_financial_summary),
        AIToolSpec("list_financial_accounts", "List cash/bank accounts and current AFN balances.",
                   "Finance", "read", EmptyArgs, _list_financial_accounts),
        AIToolSpec("list_expenses_summary", "List expenses summary and totals for a date range.",
                   "Finance", "read", DateRangeArgs, _list_expenses_summary),
        AIToolSpec("list_other_income_summary", "List other income summary and totals for a date range.",
                   "Finance", "read", DateRangeArgs, _list_other_income_summary),
        AIToolSpec("list_financial_periods", "List financial periods and their OPEN/UNDER_REVIEW/CLOSED status.",
                   "Finance", "read", EmptyArgs, _list_financial_periods),
        AIToolSpec("list_teacher_salaries", "List teacher salary summaries filtered by period or teacher.",
                   "Payroll", "read", ListSalariesArgs, _list_teacher_salaries),
        AIToolSpec("get_student_attendance_summary", "Get student attendance totals and attendance rate %.",
                   "Attendance", "read", AttendanceSummaryArgs, _get_student_attendance_summary),
        AIToolSpec("get_teacher_attendance_summary", "Get teacher attendance counts for a date range.",
                   "Attendance", "read", TeacherAttendanceArgs, _get_teacher_attendance_summary),
        AIToolSpec("get_student_low_attendance_alerts", "List active students below attendance threshold or over unapproved absence limit.",
                   "Attendance", "read", LowAttendanceAlertsArgs, _get_student_low_attendance_alerts),
        AIToolSpec("list_attendance_policies", "List effective-dated attendance fine policies.",
                   "Attendance", "read", EmptyArgs, _list_attendance_policies),
        AIToolSpec("preview_attendance_fines", "Read-only preview of student/teacher policy fines (never posts charges).",
                   "Attendance", "read", FinesPreviewArgs, _preview_attendance_fines),
        AIToolSpec("list_student_leaves", "List student leave requests filtered by status.",
                   "Attendance", "read", ListLeavesArgs, _list_student_leaves),
        AIToolSpec("list_teacher_leaves", "List teacher leave requests filtered by status.",
                   "Attendance", "read", ListLeavesArgs, _list_teacher_leaves),
        AIToolSpec("get_exams_and_certificates_status", "Report implementation status of Exams and Certificates modules.",
                   "Exams & Certificates", "read", EmptyArgs, _get_exams_and_certificates_status),
        AIToolSpec("get_database_inventory", "Return privacy-safe database integrity, schema version, and table counts.",
                   "Database", "read", EmptyArgs, _get_database_inventory),
        AIToolSpec("web_search", "Search the public web and return attributed untrusted-fenced results.",
                   "Online Search", "read", WebSearchArgs, _web_search),
        AIToolSpec("fetch_webpage", "Fetch a public http(s) webpage as untrusted-fenced text (SSRF protected).",
                   "Online Search", "read", FetchWebpageArgs, _fetch_webpage),
    ]

    # Write tools (ALWAYS queue human approval; admin_write also requires admin credentials)
    write_specs = [
        AIToolSpec("propose_create_student", "Propose creating a new student record (requires human approval).",
                   "Students", "write", ProposeStudentArgs, _exec_create_student,
                   preview_builder=_student_preview),
        AIToolSpec("propose_deactivate_student", "Propose deactivating a student (requires administrator approval).",
                   "Students", "admin_write", ProposeDeactivateStudentArgs, _exec_deactivate_student,
                   preview_builder=lambda a: f"Deactivate student ID {a.student_id}\nReason: {a.reason}"),
        AIToolSpec("propose_create_guardian_link", "Propose adding and linking a guardian to a student (requires approval).",
                   "Guardians", "write", ProposeGuardianLinkArgs, _exec_create_guardian_link,
                   preview_builder=lambda a: f"Link guardian '{a.full_name}' ({a.phone_primary}) to student ID {a.student_id} as {a.relationship}"),
        AIToolSpec("propose_record_student_attendance", "Propose recording student attendance (requires approval).",
                   "Attendance", "write", ProposeStudentAttendanceArgs, _exec_record_student_attendance,
                   preview_builder=lambda a: f"Record student attendance: enrollment={a.enrollment_id} date={a.attendance_date} status={a.status} remarks={a.remarks}"),
        AIToolSpec("propose_record_teacher_attendance", "Propose recording teacher attendance (requires approval).",
                   "Attendance", "write", ProposeTeacherAttendanceArgs, _exec_record_teacher_attendance,
                   preview_builder=lambda a: f"Record teacher attendance: teacher={a.teacher_id} date={a.attendance_date} status={a.status} remarks={a.remarks}"),
        AIToolSpec("propose_request_student_leave", "Propose submitting a student leave request (requires approval).",
                   "Attendance", "write", ProposeStudentLeaveArgs, _exec_request_student_leave,
                   preview_builder=lambda a: f"Request student leave: enrollment={a.enrollment_id} {a.leave_type} {a.start_date}..{a.end_date} ({a.reason})"),
        AIToolSpec("propose_request_teacher_leave", "Propose submitting a teacher leave request (requires approval).",
                   "Attendance", "write", ProposeTeacherLeaveArgs, _exec_request_teacher_leave,
                   preview_builder=lambda a: f"Request teacher leave: teacher={a.teacher_id} {a.leave_type} {a.start_date}..{a.end_date} ({a.reason})"),
        AIToolSpec("propose_create_expense", "Propose recording an expense in an open period (requires administrator approval).",
                   "Finance", "admin_write", ProposeExpenseArgs, _exec_create_expense,
                   preview_builder=lambda a: f"Create expense ({a.status}): {a.amount} AFN on {a.incurred_on} — {a.description}"),
        AIToolSpec("propose_record_other_income", "Propose recording other income in an open period (requires administrator approval).",
                   "Finance", "admin_write", ProposeOtherIncomeArgs, _exec_record_other_income,
                   preview_builder=lambda a: f"Record other income: {a.amount} AFN ({a.category}) account={a.account_id} at {a.received_at}"),
        AIToolSpec("propose_record_fee_payment", "Propose recording a student fee payment (requires administrator approval).",
                   "Fees", "admin_write", ProposeFeePaymentArgs, _exec_record_fee_payment,
                   preview_builder=lambda a: f"Record fee payment: student={a.student_id} amount={a.amount} AFN method={a.payment_method} allocations={a.allocations}"),
        AIToolSpec("propose_create_backup", "Propose creating a verified local backup archive (requires approval).",
                   "Database", "write", ProposeBackupArgs, _exec_create_backup,
                   preview_builder=lambda a: f"Create backup archive with label '{a.label}' under DATA_DIR/backups"),
        AIToolSpec("propose_database_reset", "Request a safe database reset (always routed to Database Manager wizard).",
                   "Database", "admin_write", ProposeResetArgs, _exec_refuse_direct_reset,
                   preview_builder=lambda a: f"Database reset requested: {a.reason}\nMust be executed in Database Manager -> Safe Start Fresh."),
    ]

    for spec in read_specs + write_specs:
        reg.register(spec)
    return reg


def create_aams_tool_registry() -> ToolRegistry:
    return _build_default_registry()


def fence_retrieved_text(label: str, text: str) -> str:
    """Expose untrusted wrapper for callers displaying retrieved DB/file text."""
    return wrap_untrusted_content(label, text)


def today_iso() -> str:
    return date.today().isoformat()
