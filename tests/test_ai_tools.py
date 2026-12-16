"""Tests for narrowly scoped AAMS AI tools, PII minimization and write gating."""
from __future__ import annotations

from datetime import date

import pytest

from app import administrator_service as admins
from app import course_service as cs
from app import fee_service as fees
from app import finance_service as fin
from app import student_attendance_service as sas
from app import student_relations as sr
from app import teacher_service as ts
from app.ai.ai_tools import create_aams_tool_registry
from app.ai.tool_registry import ToolRegistryError
from app.student_service import save_student


def test_read_only_tools_across_all_aams_modules():
    today_text = date.today().isoformat()
    sid, _code = save_student({
        "first_name": "Karim", "father_name": "Nadir", "admission_date": today_text,
        "email": "private@example.com", "notes": "secret-note",
    })
    prog_id = sr.create_program("English Track")
    enrollment_id = sr.enroll_student(sid, prog_id, today_text)
    sas.record_student_attendance(enrollment_id, today_text, "PRESENT")

    cat_id = cs.create_program_category("AICAT", "AI Cat")
    cs.create_program("AIPRG", "AI Prog", cat_id)
    tid, _ = ts.create_teacher({"first_name": "Rashid", "father_name": "Aziz", "joining_date": today_text})
    ts.record_attendance(tid, today_text, "PRESENT")

    ay = fees.create_academic_year("2026-AI", date(2026, 1, 1), date(2026, 12, 31), True)
    plan = fees.create_fee_plan(ay, "Tuition")
    fees.add_fee_component(plan, "Monthly", "500.00", "MONTHLY")
    assignment = fees.assign_plan(sid, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)

    cash = fin.create_financial_account("Main Cash", "CASH", "500.00", today_text)
    exp_cat = fin.create_expense_category("OFF", "Office")
    fin.create_expense(exp_cat, "100.00", today_text, "Chalk")
    fin.record_other_income("Donation", "50.00", today_text + "T09:00:00", cash)
    admins.create_administrator("aiadmin", "StrongPass!9")

    reg = create_aams_tool_registry()
    # Minimized PII: search_students does NOT expose email or notes.
    res = reg.invoke("search_students", {"query": "Karim"})
    assert res["status"] == "ok"
    assert res["data"]["count"] == 1
    row = res["data"]["students"][0]
    assert "email" not in row and "notes" not in row

    assert reg.invoke("get_student_summary", {"student_id": sid})["data"]["found"] is True
    assert len(reg.invoke("list_programs_and_offerings", {})["data"]["programs"]) >= 1
    assert reg.invoke("list_teachers", {})["data"]["count"] == 1
    assert reg.invoke("get_teacher_summary", {"teacher_id": tid})["data"]["teacher_id"] == tid
    assert reg.invoke("get_fee_ledger_summary", {})["data"]["row_count"] == 1
    assert reg.invoke("get_student_fee_balance", {"student_id": sid})["status"] == "ok"
    assert reg.invoke("get_financial_summary", {"start_date": "2026-01-01", "end_date": "2026-12-31"})["status"] == "ok"
    assert len(reg.invoke("list_financial_accounts", {})["data"]["accounts"]) == 1
    assert reg.invoke("list_expenses_summary", {"start_date": "2026-01-01", "end_date": "2026-12-31"})["data"]["count"] == 1
    assert reg.invoke("list_other_income_summary", {"start_date": "2026-01-01", "end_date": "2026-12-31"})["data"]["count"] == 1
    assert reg.invoke("list_financial_periods", {})["status"] == "ok"
    assert reg.invoke("list_teacher_salaries", {})["status"] == "ok"
    assert reg.invoke("get_student_attendance_summary", {})["data"]["PRESENT"] == 1
    assert reg.invoke("get_teacher_attendance_summary", {})["data"]["PRESENT"] == 1
    assert reg.invoke("get_student_low_attendance_alerts", {})["status"] == "ok"
    assert reg.invoke("list_attendance_policies", {})["status"] == "ok"
    assert reg.invoke("preview_attendance_fines", {})["data"]["read_only_preview"] is True
    assert reg.invoke("list_student_leaves", {})["status"] == "ok"
    assert reg.invoke("list_teacher_leaves", {})["status"] == "ok"
    exams = reg.invoke("get_exams_and_certificates_status", {})["data"]
    assert exams["exams_enabled"] is False and exams["certificates_enabled"] is False


def test_write_tools_never_execute_directly_from_llm():
    reg = create_aams_tool_registry()
    res = reg.invoke(
        "propose_create_student",
        {"first_name": "Queued", "father_name": "Student", "admission_date": date.today().isoformat()},
    )
    assert res["status"] == "approval_required"
    assert res["approval_id"] >= 1
    # Confirm database was NOT mutated before human approval.
    from app.student_service import search_students
    assert search_students("Queued") == []

    leave_res = reg.invoke(
        "propose_request_student_leave",
        {"enrollment_id": 1, "leave_type": "SICK", "start_date": "2026-03-01", "end_date": "2026-03-02", "reason": "Flu"},
    )
    assert leave_res["status"] == "approval_required"
    t_att_res = reg.invoke(
        "propose_record_teacher_attendance",
        {"teacher_id": 1, "attendance_date": "2026-03-01", "status": "PRESENT"},
    )
    assert t_att_res["status"] == "approval_required"
    t_lv_res = reg.invoke(
        "propose_request_teacher_leave",
        {"teacher_id": 1, "leave_type": "ANNUAL", "start_date": "2026-03-01", "end_date": "2026-03-02", "reason": "Travel"},
    )
    assert t_lv_res["status"] == "approval_required"


def test_forbidden_tools_do_not_exist_in_registry():
    reg = create_aams_tool_registry()
    names = {t["name"] for t in reg.list_tools()}
    for forbidden in ("run_sql", "execute_sql", "shell", "python_exec", "read_file", "delete_database"):
        assert forbidden not in names
    with pytest.raises(ToolRegistryError, match="not allowed"):
        reg.invoke("run_sql", {"query": "SELECT * FROM students"})


def test_smolagents_wrappers_expose_all_enabled_tools():
    reg = create_aams_tool_registry()
    wrapped = reg.to_smolagents_tools()
    assert len(wrapped) == len(reg.list_tools())
    assert all(hasattr(t, "forward") and hasattr(t, "inputs") for t in wrapped)
