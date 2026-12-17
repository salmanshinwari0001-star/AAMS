"""Phase 4 end-to-end tests: enrollment lifecycle, attendance corrections, exams, grading, certificates, QR & reports."""
from __future__ import annotations

import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import (
    academic_reports,
    certificate_service,
    course_service,
    database,
    exam_service,
    fee_service,
    qr_service,
    qr_utils,
    student_attendance_service,
    student_service,
    teacher_service,
)
from app.academic_models import StudentAttendance, TeacherAttendance
from app.exam_models import Certificate
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database
from app.models import Enrollment, Student


def _bind_services(monkeypatch, factory):
    for mod in (
        database,
        course_service,
        exam_service,
        certificate_service,
        qr_service,
        student_attendance_service,
        student_service,
        teacher_service,
        fee_service,
        academic_reports,
    ):
        monkeypatch.setattr(mod, "SessionLocal", factory)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "phase4.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    factory = sessionmaker(bind=engine, future=True)
    upgrade_database(engine)
    with engine.begin() as conn:
        database.install_financial_guards(conn)
    _bind_services(monkeypatch, factory)

    today = date.today()
    yr_start_d = (today - timedelta(days=90)).replace(day=1)
    yr_end_d = (today + timedelta(days=270)).replace(day=28)
    yr_start = yr_start_d.isoformat()
    yr_end = yr_end_d.isoformat()
    ay_id = fee_service.create_academic_year("2026 Academic Year", yr_start_d, yr_end_d)
    plan_id = fee_service.create_fee_plan(ay_id, "Standard Monthly", "English")
    fee_service.add_fee_component(plan_id, "Monthly Tuition", Decimal("1500.00"))

    cat_id = course_service.create_program_category("LANG", "Languages")
    prog_id = course_service.create_program("ENG", "English Program", cat_id)
    crs_id = course_service.create_course(prog_id, "ENG101", "English Grammar")
    lvl_id = course_service.create_level(crs_id, "Level 1", 1)
    shf_id = course_service.create_shift("Morning")
    term_id = course_service.create_term("Term 1", yr_start, yr_end)
    course_service.create_classroom("R101", "Room 101", 25)
    off1_id = course_service.create_offering(crs_id, lvl_id, shf_id, term_id, "ENG-101-A", "Sec A", "B1", yr_start, yr_end, capacity=20)
    off2_id = course_service.create_offering(crs_id, lvl_id, shf_id, term_id, "ENG-101-B", "Sec B", "B1", yr_start, yr_end, capacity=20)
    course_service.assign_offering_fee_plan(off1_id, plan_id, yr_start, "Administrator")
    course_service.assign_offering_fee_plan(off2_id, plan_id, yr_start, "Administrator")

    stu_id, _stu_code = student_service.save_student({
        "first_name": "Ahmad",
        "last_name": "Karimi",
        "father_name": "Mahmood",
        "admission_date": yr_start,
        "phone": "0700111222",
        "email": "private@example.com",
    })
    tch_id, _tch_code = teacher_service.create_teacher({
        "first_name": "Zainab",
        "last_name": "Noori",
        "joining_date": yr_start,
        "commission_percent": "40",
    })
    enr_id = course_service.enroll_student_in_offering(stu_id, off1_id, yr_start)
    try:
        yield {
            "engine": engine,
            "factory": factory,
            "tmp_path": tmp_path,
            "ay_id": ay_id,
            "off1_id": off1_id,
            "off2_id": off2_id,
            "stu_id": stu_id,
            "tch_id": tch_id,
            "enr_id": enr_id,
            "yr_start": yr_start,
            "today": today.isoformat(),
        }
    finally:
        engine.dispose()


def test_migration_13_to_14_and_idempotence(tmp_path: Path):
    db_file = tmp_path / "mig14.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    try:
        assert upgrade_database(engine, 13) == 13
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO programs (program_code, program_name, is_active) "
                "VALUES ('P1', 'Prog', 1)"
            ))
            conn.execute(text(
                "INSERT INTO students (student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
                "VALUES ('S1', 'Ali', 'Reza', '2026-01-01', 'Active', '2026-01-01', '2026-01-01')"
            ))
            conn.execute(text(
                "INSERT INTO student_enrollments (student_id, program_id, start_date, enrollment_status, created_at) "
                "VALUES (1, 1, '2026-01-01', 'Active', '2026-01-01')"
            ))
            conn.execute(text(
                "INSERT INTO student_attendance (enrollment_id, attendance_date, status, created_at) "
                "VALUES (1, '2026-01-02', 'PRESENT', '2026-01-02')"
            ))
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 14
        assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 14
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert {
                "grading_scales", "grade_boundaries", "exams", "exam_candidates",
                "exam_results", "result_adjustments", "certificate_templates",
                "certificates", "certificate_reprints", "student_qr_tokens",
                "attendance_corrections",
            } <= tables
            enr_status = conn.execute(text("SELECT enrollment_status FROM student_enrollments WHERE enrollment_id=1")).scalar_one()
            att_src = conn.execute(text("SELECT source FROM student_attendance WHERE attendance_id=1")).scalar_one()
            assert enr_status == "Active"
            assert att_src == "MANUAL"
    finally:
        engine.dispose()


def test_enrollment_lifecycle_duplicate_and_transfer(env):
    # Academic year persisted on enrollment.
    with env["factory"]() as db:
        enr = db.get(Enrollment, env["enr_id"])
        assert enr.academic_year_id == env["ay_id"]

    # Duplicate active enrollment in same offering blocked.
    with pytest.raises(course_service.CourseManagementError, match="already has an active"):
        course_service.enroll_student_in_offering(env["stu_id"], env["off1_id"], env["today"])

    # Transfer requires reason and preserves history.
    with pytest.raises(course_service.CourseManagementError, match="reason"):
        course_service.transfer_enrollment(env["enr_id"], env["off2_id"], env["today"], "  ")
    dest_id = course_service.transfer_enrollment(env["enr_id"], env["off2_id"], env["today"], "Schedule change")
    with env["factory"]() as db:
        src = db.get(Enrollment, env["enr_id"])
        dst = db.get(Enrollment, dest_id)
        assert src.enrollment_status == "Transferred"
        assert dst.enrollment_status == "Active"
        assert dst.transferred_from_enrollment_id == src.enrollment_id

    course_service.complete_enrollment(dest_id, env["today"], "Passed final exam")
    summary = course_service.academic_dashboard_summary()
    assert summary["completed_enrollments"] == 1
    hist = course_service.list_enrollment_history(student_id=env["stu_id"])
    assert len(hist) == 2


def test_student_and_teacher_attendance_corrections_and_triggers(env):
    # Student attendance supports EXCUSED & unique enrollment+day.
    att_id = student_attendance_service.record_student_attendance(env["enr_id"], env["today"], "EXCUSED", "Medical note")
    with env["factory"]() as db:
        assert db.get(StudentAttendance, att_id).source == "MANUAL"
        with pytest.raises(IntegrityError):
            db.add(StudentAttendance(enrollment_id=env["enr_id"], attendance_date=env["today"], status="PRESENT", created_at="now"))
            db.flush()
        db.rollback()

    with pytest.raises(student_attendance_service.StudentAttendanceError, match="reason"):
        student_attendance_service.correct_student_attendance(att_id, "PRESENT", "")
    corr_id = student_attendance_service.correct_student_attendance(att_id, "PRESENT", "Doctor cleared")
    assert corr_id > 0
    corrs = student_attendance_service.list_attendance_corrections("STUDENT", att_id)
    assert len(corrs) == 1 and corrs[0].old_status == "EXCUSED" and corrs[0].new_status == "PRESENT"

    # Teacher attendance stays separate with optional offering_id.
    t_att_id = teacher_service.record_attendance(env["tch_id"], env["today"], "LATE", offering_id=env["off1_id"])
    with env["factory"]() as db:
        row = db.get(TeacherAttendance, t_att_id)
        assert row.offering_id == env["off1_id"]
    teacher_service.correct_teacher_attendance(t_att_id, "PRESENT", "Clock sync")

    # Append-only trigger blocks UPDATE/DELETE on attendance_corrections.
    with env["engine"].begin() as conn, pytest.raises(Exception, match="append-only"):
        conn.execute(text("UPDATE attendance_corrections SET reason='tampered' WHERE correction_id=1"))


def test_exams_configurable_grading_verification_publication_and_adjustment(env):
    # Reject overlapping grade boundaries.
    with pytest.raises(exam_service.ExamError, match="Overlapping"):
        exam_service.create_grading_scale("Bad Scale", [
            {"label": "A", "min_pct": "50", "max_pct": "100", "is_passing": True},
            {"label": "B", "min_pct": "40", "max_pct": "55", "is_passing": False},
        ])

    scale_id = exam_service.create_grading_scale(
        "Strict 60% Pass",
        [
            {"label": "Distinction", "min_pct": "85.00", "max_pct": "100.00", "is_passing": True, "gpa": "4.0"},
            {"label": "Pass", "min_pct": "60.00", "max_pct": "84.99", "is_passing": True, "gpa": "2.5"},
            {"label": "Fail", "min_pct": "0.00", "max_pct": "59.99", "is_passing": False, "gpa": "0.0"},
        ],
        passing_percentage="60.00",
    )
    exam_id = exam_service.create_exam(env["off1_id"], "Midterm Grammar", "MIDTERM", env["today"], "80", "48", grading_scale_id=scale_id)
    assert exam_service.auto_register_offering_candidates(exam_id) == 1

    # Out-of-range marks rejected.
    with pytest.raises(exam_service.ExamError, match="between 0 and"):
        exam_service.enter_exam_result(exam_id, env["enr_id"], "95")

    res_id = exam_service.enter_exam_result(exam_id, env["enr_id"], "68")  # 68/80 = 85.00% -> Distinction
    with pytest.raises(exam_service.ExamError, match="already exists"):
        exam_service.enter_exam_result(exam_id, env["enr_id"], "70")

    # Cannot publish before verification.
    with pytest.raises(exam_service.ExamError, match="verified before publishing"):
        exam_service.publish_exam_results(exam_id)

    assert exam_service.verify_all_exam_results(exam_id) == 1
    assert exam_service.publish_exam_results(exam_id) == 1

    # Published adjustment creates immutable ResultAdjustment.
    with pytest.raises(exam_service.ExamError, match="reason"):
        exam_service.adjust_exam_result(res_id, "40", " ")
    exam_service.adjust_exam_result(res_id, "40", "Re-check script")  # 50.00% -> Fail

    adjs = exam_service.list_result_adjustments(result_id=res_id)
    assert len(adjs) == 1 and adjs[0].old_grade == "Distinction" and adjs[0].new_grade == "Fail"
    with env["engine"].begin() as conn, pytest.raises(Exception, match="cannot be deleted"):
        conn.execute(text(f"DELETE FROM result_adjustments WHERE adjustment_id={adjs[0].adjustment_id}"))

    # Absent & incomplete evaluations.
    exam2 = exam_service.create_exam(env["off1_id"], "Final Grammar", "FINAL", env["today"], "100", "60", grading_scale_id=scale_id)
    r2 = exam_service.enter_exam_result(exam2, env["enr_id"], attendance_status="ABSENT")
    with env["factory"]() as db:
        from app.exam_models import ExamResult

        assert db.get(ExamResult, r2).grade == "AB"
        assert db.get(ExamResult, r2).passed == 0


def test_certificates_duplicates_reprints_revocation_and_pdf(env):
    cid, cno = certificate_service.issue_certificate(env["enr_id"], env["today"], "Passed — Grade A", certificate_no="CERT-2026-001")
    assert cno == "CERT-2026-001"

    # Duplicate active certificate number blocked.
    with pytest.raises(certificate_service.CertificateError, match="already exists"):
        certificate_service.issue_certificate(env["enr_id"], env["today"], "Passed", certificate_no="CERT-2026-001")

    pdf_path = env["tmp_path"] / "cert.pdf"
    certificate_service.export_certificate_pdf(cid, pdf_path, log_reprint=True)
    assert pdf_path.read_bytes().startswith(b"%PDF-1.4")

    detail = certificate_service.certificate_detail(cid)
    assert len(detail["reprints"]) == 1
    assert detail["certificate"].final_result_text == "Passed — Grade A"

    certificate_service.revoke_certificate(cid, "Clerical error")
    with env["factory"]() as db:
        assert db.get(Certificate, cid).status == "REVOKED"
    with pytest.raises(certificate_service.CertificateError, match="Revoked"):
        certificate_service.record_reprint(cid, "Attempt")


def test_qr_opaque_tokens_validation_duplicate_scan_and_exports(env):
    tok = qr_service.issue_or_get_qr_token(env["stu_id"])
    # Token must NOT expose confidential student info.
    assert "Ahmad" not in tok.token_value and "Karimi" not in tok.token_value
    assert "0700111222" not in tok.token_value and "private@example.com" not in tok.token_value
    assert tok.token_value.startswith("AAMS-")

    svg = qr_utils.render_qr_svg(tok.token_value)
    assert "<svg" in svg and "<rect" in svg
    png_path = env["tmp_path"] / "card.png"
    qr_service.export_student_card_png(env["stu_id"], png_path)
    assert png_path.read_bytes().startswith(b"\x89PNG")
    pdf_path = env["tmp_path"] / "card.pdf"
    qr_service.export_student_card_pdf(env["stu_id"], pdf_path)
    assert pdf_path.read_bytes().startswith(b"%PDF-1.4")

    # First scan records attendance with source='QR'; second scan on same date returns duplicate=True.
    first = qr_service.scan_qr_for_attendance(tok.token_value, attendance_date=env["today"])
    assert first["duplicate"] is False
    second = qr_service.scan_qr_for_attendance(tok.token_value, attendance_date=env["today"])
    assert second["duplicate"] is True and second["attendance_id"] == first["attendance_id"]
    with env["factory"]() as db:
        assert db.get(StudentAttendance, first["attendance_id"]).source == "QR"

    qr_service.revoke_qr_token(env["stu_id"], "Lost card")
    with pytest.raises(qr_service.QrError, match="revoked"):
        qr_service.validate_qr_token(tok.token_value)


def test_all_11_academic_reports_privacy_and_csv_xlsx_pdf_exports(env):
    assert len(academic_reports.ACADEMIC_REPORT_DEFINITIONS) == 11
    student_attendance_service.record_student_attendance(env["enr_id"], env["today"], "PRESENT")
    teacher_service.record_attendance(env["tch_id"], env["today"], "PRESENT", offering_id=env["off1_id"])

    for code, _title in academic_reports.ACADEMIC_REPORT_DEFINITIONS:
        kwargs = {}
        if code in ("STUDENT_TRANSCRIPT", "STUDENT_ACADEMIC_HISTORY"):
            kwargs["student_id"] = env["stu_id"]
        rep = academic_reports.build_report(code, **kwargs)
        assert rep["title"] and rep["headers"]
        # Privacy check: no phone/email leaked in any report.
        flat = str(rep)
        assert "0700111222" not in flat and "private@example.com" not in flat

    reg = academic_reports.build_report("STUDENT_REGISTER")
    csv_file = env["tmp_path"] / "reg.csv"
    xlsx_file = env["tmp_path"] / "reg.xlsx"
    pdf_file = env["tmp_path"] / "reg.pdf"
    academic_reports.export_csv(reg, csv_file)
    academic_reports.export_xlsx(reg, xlsx_file)
    academic_reports.export_pdf(reg, pdf_file)

    assert "Ahmad Karimi" in csv_file.read_text(encoding="utf-8-sig")
    assert zipfile.is_zipfile(xlsx_file)
    with zipfile.ZipFile(xlsx_file) as zf:
        assert {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml"} <= set(zf.namelist())
        xml_txt = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "Ahmad Karimi" in xml_txt
    assert pdf_file.read_bytes().startswith(b"%PDF-1.4")

    # Sanity check direct Student lookup remains intact.
    with env["factory"]() as db:
        assert db.get(Student, env["stu_id"]).first_name == "Ahmad"
