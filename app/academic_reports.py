# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""11 privacy-safe academic reports with dual Gregorian/Solar Hijri dates, CSV, Excel (.xlsx) and PDF exports."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from app import calendar_utils, exam_service, export_utils
from app.academic_models import (
    ClassOffering,
    Course,
    StudentAttendance,
    Teacher,
    TeacherAttendance,
)
from app.database import SessionLocal
from app.exam_models import Certificate, Exam, ExamResult
from app.fee_models import AcademicYear
from app.models import Enrollment, Program, Student

ACADEMIC_REPORT_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("STUDENT_REGISTER", "Student register"),
    ("ENROLLMENT_REPORT", "Enrollment report"),
    ("COURSE_ROSTER", "Course roster"),
    ("STUDENT_ATTENDANCE_REPORT", "Student attendance report"),
    ("TEACHER_ATTENDANCE_REPORT", "Teacher attendance report"),
    ("MONTHLY_ATTENDANCE_SUMMARY", "Monthly attendance summary"),
    ("EXAM_RESULTS", "Exam results report"),
    ("STUDENT_TRANSCRIPT", "Student transcript"),
    ("CERTIFICATE_REGISTER", "Certificate register"),
    ("COURSE_COMPLETION_REPORT", "Course completion report"),
    ("STUDENT_ACADEMIC_HISTORY", "Student academic history"),
)


class AcademicReportError(ValueError):
    pass


def _as_of() -> str:
    return calendar_utils.format_dual_date(datetime.now(timezone.utc).date())


def _report(title: str, headers: list[str], rows: list[list], totals: list | None = None, *, subtitle: str = "") -> dict:
    return {
        "title": title,
        "subtitle": subtitle or f"As of {_as_of()}",
        "headers": headers,
        "rows": rows,
        "totals": totals or [],
    }


def _date_range(start_date: str | None, end_date: str | None) -> tuple[str, str]:
    today = date.today()
    s = start_date or today.replace(day=1).isoformat()
    e = end_date or today.isoformat()
    date.fromisoformat(s)
    date.fromisoformat(e)
    if e < s:
        raise AcademicReportError("End date cannot precede start date.")
    return s, e


def report_student_register(*, include_inactive: bool = False) -> dict:
    """Privacy-safe register (omits phone/email/address/DOB/national ID)."""
    with SessionLocal() as db:
        stmt = select(Student)
        if not include_inactive:
            stmt = stmt.where(Student.status == "Active")
        students = list(db.scalars(stmt.order_by(Student.student_code)).all())
    rows = [
        [
            s.student_code,
            f"{s.first_name} {s.last_name or ''}".strip(),
            s.father_name,
            calendar_utils.format_dual_date(s.admission_date),
            s.status,
        ]
        for s in students
    ]
    return _report(
        "Student register",
        ["Student code", "Student", "Father name", "Admission date (Greg / SH)", "Status"],
        rows,
        ["Total", f"{len(rows)} students", "", "", ""],
    )


def report_enrollment_report(*, academic_year_id: int | None = None, status: str | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (
            select(Enrollment, Student, Program, ClassOffering, AcademicYear)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .outerjoin(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        )
        if academic_year_id is not None:
            stmt = stmt.where(Enrollment.academic_year_id == academic_year_id)
        if status:
            stmt = stmt.where(Enrollment.enrollment_status == status)
        data = db.execute(stmt.order_by(Enrollment.start_date.desc(), Student.student_code)).all()
    rows = [
        [
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            prg.program_name,
            off.class_code if off else "",
            ay.name if ay else "",
            calendar_utils.format_dual_date(enr.start_date),
            enr.end_date or "",
            enr.enrollment_status,
        ]
        for enr, st, prg, off, ay in data
    ]
    return _report(
        "Enrollment report",
        ["Student code", "Student", "Program", "Offering", "Academic year", "Start (Greg / SH)", "End", "Status"],
        rows,
        ["Total", f"{len(rows)} enrollments", "", "", "", "", "", ""],
    )


def report_course_roster(offering_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (
            select(ClassOffering, Course, Enrollment, Student)
            .join(Course, Course.course_id == ClassOffering.course_id)
            .join(Enrollment, Enrollment.class_id == ClassOffering.class_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .where(Enrollment.enrollment_status == "Active")
        )
        if offering_id is not None:
            stmt = stmt.where(ClassOffering.class_id == offering_id)
        data = db.execute(stmt.order_by(ClassOffering.class_code, Student.student_code)).all()
    rows = [
        [off.class_code, crs.course_name, st.student_code, f"{st.first_name} {st.last_name or ''}".strip(), enr.start_date]
        for off, crs, enr, st in data
    ]
    return _report(
        "Course roster",
        ["Offering", "Course", "Student code", "Student", "Start date"],
        rows,
        ["Total active", f"{len(rows)} students", "", "", ""],
    )


def report_student_attendance(start_date: str | None = None, end_date: str | None = None, offering_id: int | None = None) -> dict:
    s, e = _date_range(start_date, end_date)
    with SessionLocal() as db:
        stmt = (
            select(StudentAttendance, Enrollment, Student, ClassOffering)
            .join(Enrollment, Enrollment.enrollment_id == StudentAttendance.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .where(StudentAttendance.attendance_date >= s, StudentAttendance.attendance_date <= e)
        )
        if offering_id is not None:
            stmt = stmt.where(Enrollment.class_id == offering_id)
        data = db.execute(stmt.order_by(StudentAttendance.attendance_date.desc(), Student.student_code)).all()
    rows = [
        [
            calendar_utils.format_dual_date(att.attendance_date),
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            off.class_code if off else "",
            att.status,
            att.source,
            att.correction_reason or "",
        ]
        for att, _enr, st, off in data
    ]
    return _report(
        "Student attendance report",
        ["Date (Greg / SH)", "Student code", "Student", "Offering", "Status", "Source", "Correction reason"],
        rows,
        ["Total", f"{len(rows)} records", "", "", "", "", f"{s}..{e}"],
    )


def report_teacher_attendance(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _date_range(start_date, end_date)
    with SessionLocal() as db:
        data = db.execute(
            select(TeacherAttendance, Teacher, ClassOffering)
            .join(Teacher, Teacher.teacher_id == TeacherAttendance.teacher_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == TeacherAttendance.offering_id)
            .where(TeacherAttendance.attendance_date >= s, TeacherAttendance.attendance_date <= e)
            .order_by(TeacherAttendance.attendance_date.desc(), Teacher.teacher_code)
        ).all()
    rows = [
        [
            calendar_utils.format_dual_date(att.attendance_date),
            t.teacher_code,
            f"{t.first_name} {t.last_name or ''}".strip(),
            off.class_code if off else "",
            att.status,
            att.correction_reason or "",
        ]
        for att, t, off in data
    ]
    return _report(
        "Teacher attendance report",
        ["Date (Greg / SH)", "Teacher code", "Teacher", "Offering", "Status", "Correction reason"],
        rows,
        ["Total", f"{len(rows)} records", "", "", "", f"{s}..{e}"],
    )


def report_monthly_attendance_summary(start_date: str | None = None, end_date: str | None = None) -> dict:
    s, e = _date_range(start_date, end_date)
    with SessionLocal() as db:
        stu_counts = dict(db.execute(
            select(StudentAttendance.status, func.count())
            .where(StudentAttendance.attendance_date >= s, StudentAttendance.attendance_date <= e)
            .group_by(StudentAttendance.status)
        ).all())
        tch_counts = dict(db.execute(
            select(TeacherAttendance.status, func.count())
            .where(TeacherAttendance.attendance_date >= s, TeacherAttendance.attendance_date <= e)
            .group_by(TeacherAttendance.status)
        ).all())
    rows = []
    for st in ("PRESENT", "ABSENT", "LATE", "EXCUSED", "APPROVED_LEAVE", "UNAPPROVED_ABSENCE"):
        rows.append([st, str(stu_counts.get(st, 0)), str(tch_counts.get(st, 0))])
    return _report(
        "Monthly attendance summary",
        ["Status", "Student count", "Teacher count"],
        rows,
        ["Total", str(sum(stu_counts.values())), str(sum(tch_counts.values()))],
        subtitle=f"{s} .. {e} ({calendar_utils.format_solar_hijri(s)} .. {calendar_utils.format_solar_hijri(e)})",
    )


def report_exam_results(exam_id: int | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (
            select(ExamResult, Exam, Enrollment, Student, ClassOffering)
            .join(Exam, Exam.exam_id == ExamResult.exam_id)
            .join(Enrollment, Enrollment.enrollment_id == ExamResult.enrollment_id)
            .join(Student, Student.student_id == Enrollment.student_id)
            .join(ClassOffering, ClassOffering.class_id == Exam.offering_id)
        )
        if exam_id is not None:
            stmt = stmt.where(Exam.exam_id == exam_id)
        data = db.execute(stmt.order_by(Exam.exam_date.desc(), Student.student_code)).all()
    rows = [
        [
            ex.title,
            off.class_code,
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            f"{res.obtained_marks}/{ex.max_marks}" if res.obtained_marks is not None else res.attendance_status,
            f"{res.percentage}%" if res.percentage is not None else "",
            res.grade or "",
            "PASS" if res.passed == 1 else ("FAIL" if res.passed == 0 else "PENDING"),
            res.status,
        ]
        for res, ex, _enr, st, off in data
    ]
    return _report(
        "Exam results report",
        ["Exam", "Offering", "Student code", "Student", "Marks", "Pct", "Grade", "Outcome", "Status"],
        rows,
        ["Total", f"{len(rows)} results", "", "", "", "", "", "", ""],
    )


def report_student_transcript(student_id: int | None = None, *, published_only: bool = False) -> dict:
    if student_id is None:
        return _report(
            "Student transcript",
            ["Date", "Program", "Course", "Exam", "Marks", "Pct", "Grade", "Outcome", "Status"],
            [],
            ["Select a student to view transcript", "", "", "", "", "", "", "", ""],
        )
    data = exam_service.student_transcript(student_id, published_only=published_only)
    rows = [
        [
            item["exam_date"],
            item["program"],
            item["course"],
            item["exam_title"],
            f"{item['obtained_marks']}/{item['max_marks']}" if item["obtained_marks"] is not None else item["attendance_status"],
            f"{item['percentage']}%" if item["percentage"] is not None else "",
            item["grade"],
            "PASS" if item["passed"] == 1 else ("FAIL" if item["passed"] == 0 else "PENDING"),
            item["status"],
        ]
        for item in data["items"]
    ]
    avg = f"{data['average_percentage']}%" if data["average_percentage"] is not None else "N/A"
    return _report(
        "Student transcript",
        ["Date", "Program", "Course", "Exam", "Marks", "Pct", "Grade", "Outcome", "Status"],
        rows,
        ["Average", data["student_code"], data["student_name"], "", "", avg, "", "", ""],
    )


def report_certificate_register(status: str | None = None) -> dict:
    with SessionLocal() as db:
        stmt = (
            select(Certificate, Student, Program)
            .join(Student, Student.student_id == Certificate.student_id)
            .join(Program, Program.program_id == Certificate.program_id)
        )
        if status:
            stmt = stmt.where(Certificate.status == status.upper())
        data = db.execute(stmt.order_by(Certificate.issue_date.desc(), Certificate.certificate_no)).all()
    rows = [
        [
            cert.certificate_no,
            st.student_code,
            f"{st.first_name} {st.last_name or ''}".strip(),
            prg.program_name,
            calendar_utils.format_dual_date(cert.completion_date),
            cert.final_result_text,
            calendar_utils.format_dual_date(cert.issue_date),
            cert.status,
            cert.revoke_reason or "",
        ]
        for cert, st, prg in data
    ]
    return _report(
        "Certificate register",
        ["Certificate No", "Student code", "Student", "Program", "Completed (Greg / SH)", "Final result", "Issued", "Status", "Revoke reason"],
        rows,
        ["Total", f"{len(rows)} certificates", "", "", "", "", "", "", ""],
    )


def report_course_completion() -> dict:
    with SessionLocal() as db:
        data = db.execute(
            select(Program.program_name, Enrollment.enrollment_status, func.count())
            .join(Enrollment, Enrollment.program_id == Program.program_id)
            .group_by(Program.program_name, Enrollment.enrollment_status)
            .order_by(Program.program_name)
        ).all()
    grouped: dict[str, dict[str, int]] = {}
    for pname, st, cnt in data:
        entry = grouped.setdefault(pname, {"Active": 0, "Completed": 0, "Withdrawn": 0, "Transferred": 0})
        entry[st] = int(cnt)
    rows = []
    tot_a = tot_c = tot_w = tot_t = 0
    for pname, g in grouped.items():
        total = sum(g.values())
        rate = f"{(Decimal(g['Completed']) * 100 / Decimal(total)):.1f}%" if total else "0.0%"
        rows.append([pname, str(g["Active"]), str(g["Completed"]), str(g["Withdrawn"]), str(g["Transferred"]), rate])
        tot_a += g["Active"]
        tot_c += g["Completed"]
        tot_w += g["Withdrawn"]
        tot_t += g["Transferred"]
    return _report(
        "Course completion report",
        ["Program", "Active", "Completed", "Withdrawn", "Transferred", "Completion rate"],
        rows,
        ["Total", str(tot_a), str(tot_c), str(tot_w), str(tot_t), ""],
    )


def report_student_academic_history(student_id: int | None = None) -> dict:
    if student_id is None:
        return _report(
            "Student academic history",
            ["Student code", "Event", "Date (Greg / SH)", "Program / Course", "Details"],
            [],
        )
    rows = []
    with SessionLocal() as db:
        st = db.get(Student, student_id)
        if not st:
            raise AcademicReportError("Student not found.")
        enrs = db.execute(
            select(Enrollment, Program, ClassOffering)
            .join(Program, Program.program_id == Enrollment.program_id)
            .outerjoin(ClassOffering, ClassOffering.class_id == Enrollment.class_id)
            .where(Enrollment.student_id == student_id)
            .order_by(Enrollment.start_date)
        ).all()
        for enr, prg, off in enrs:
            rows.append([
                st.student_code,
                f"ENROLLMENT ({enr.enrollment_status})",
                calendar_utils.format_dual_date(enr.start_date),
                f"{prg.program_name} / {off.class_code}" if off else prg.program_name,
                enr.notes or "",
            ])
        certs = list(db.scalars(select(Certificate).where(Certificate.student_id == student_id).order_by(Certificate.issue_date)).all())
        for cert in certs:
            rows.append([
                st.student_code,
                f"CERTIFICATE ({cert.status})",
                calendar_utils.format_dual_date(cert.issue_date),
                cert.certificate_no,
                cert.final_result_text,
            ])
    tx = exam_service.student_transcript(student_id, published_only=False)
    for item in tx["items"]:
        rows.append([
            tx["student_code"],
            f"EXAM ({item['status']})",
            calendar_utils.format_dual_date(item["exam_date"]),
            item["exam_title"],
            f"{item['grade']} ({item['percentage']}%)" if item["percentage"] is not None else item["attendance_status"],
        ])
    return _report(
        "Student academic history",
        ["Student code", "Event", "Date (Greg / SH)", "Program / Item", "Details"],
        rows,
        ["Total", f"{len(rows)} events", "", "", ""],
    )


ACADEMIC_REPORT_BUILDERS = {
    "STUDENT_REGISTER": report_student_register,
    "ENROLLMENT_REPORT": report_enrollment_report,
    "COURSE_ROSTER": report_course_roster,
    "STUDENT_ATTENDANCE_REPORT": report_student_attendance,
    "TEACHER_ATTENDANCE_REPORT": report_teacher_attendance,
    "MONTHLY_ATTENDANCE_SUMMARY": report_monthly_attendance_summary,
    "EXAM_RESULTS": report_exam_results,
    "STUDENT_TRANSCRIPT": report_student_transcript,
    "CERTIFICATE_REGISTER": report_certificate_register,
    "COURSE_COMPLETION_REPORT": report_course_completion,
    "STUDENT_ACADEMIC_HISTORY": report_student_academic_history,
}


def build_report(code: str, **kwargs) -> dict:
    builder = ACADEMIC_REPORT_BUILDERS.get(code)
    if builder is None:
        raise AcademicReportError(f"Unknown academic report: {code}")
    return builder(**kwargs)


def export_csv(report: dict, path: str | Path) -> str:
    return export_utils.export_csv_file(
        report["title"], report["headers"], report["rows"], path,
        subtitle=report.get("subtitle", ""), totals=report.get("totals"),
    )


def export_xlsx(report: dict, path: str | Path) -> str:
    return export_utils.export_xlsx_file(
        report["title"], report["headers"], report["rows"], path,
        subtitle=report.get("subtitle", ""), totals=report.get("totals"),
        sheet_name=report["title"],
    )


def export_pdf(report: dict, path: str | Path) -> str:
    return export_utils.export_table_pdf(
        report["title"], report["headers"], report["rows"], path,
        subtitle=report.get("subtitle", ""), totals=report.get("totals"),
    )
