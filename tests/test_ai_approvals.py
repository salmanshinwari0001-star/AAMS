"""Tests for human approval workflow, admin auth gating and audit trails."""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app import administrator_service as admins
from app import finance_service as fin
from app.ai import approval_service
from app.ai import conversation_service as conv
from app.ai.assistant import AIAssistantService
from app.models import AuditLog
from app.student_service import search_students


def test_write_approval_executes_once_and_audits():
    assistant = AIAssistantService()
    res = assistant.registry.invoke(
        "propose_create_student",
        {"first_name": "Approved", "father_name": "User", "admission_date": date.today().isoformat()},
    )
    aid = res["approval_id"]
    assert search_students("Approved") == []

    done = assistant.execute_approved_action(aid, decided_by="clerk", note="Checked form")
    assert done["status"] == "EXECUTED"
    assert len(search_students("Approved")) == 1

    # Re-executing the same approval is blocked.
    with pytest.raises(approval_service.ApprovalError, match="cannot be executed"):
        assistant.execute_approved_action(aid, decided_by="clerk")

    # Both AI activity log and core AAMS audit log recorded the event.
    events = [r["event_type"] for r in conv.list_activity_logs()]
    assert "APPROVAL_REQUESTED" in events
    assert "APPROVAL_EXECUTED" in events
    with fin.SessionLocal() as db:
        actions = [r.action for r in db.scalars(select(AuditLog)).all()]
    assert "CREATE" in actions


def test_reject_approval_never_writes_data():
    assistant = AIAssistantService()
    res = assistant.registry.invoke(
        "propose_create_student",
        {"first_name": "Rejected", "father_name": "User", "admission_date": date.today().isoformat()},
    )
    aid = res["approval_id"]
    rejected = assistant.reject_pending_action(aid, decided_by="clerk", note="Wrong person")
    assert rejected["status"] == "REJECTED"
    assert search_students("Rejected") == []


def test_admin_write_requires_valid_administrator_credentials():
    admins.create_administrator("boss", "StrongPass!9")
    cat = fin.create_expense_category("EXP", "Expenses")
    assistant = AIAssistantService()
    res = assistant.registry.invoke(
        "propose_create_expense",
        {
            "category_id": cat,
            "amount": "200.00",
            "incurred_on": date.today().isoformat(),
            "description": "Printer paper",
            "status": "APPROVED",
        },
    )
    aid = res["approval_id"]

    # Missing or wrong password must fail and block execution.
    with pytest.raises(approval_service.ApprovalError):
        assistant.execute_approved_action(aid, admin_username="boss", admin_password="wrong")
    assert fin.list_expenses() == []

    # Valid admin credentials allow execution.
    executed = assistant.execute_approved_action(aid, admin_username="boss", admin_password="StrongPass!9")
    assert executed["status"] == "EXECUTED"
    assert len(fin.list_expenses()) == 1
