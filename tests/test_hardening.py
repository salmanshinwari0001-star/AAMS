"""Regression tests for the code/security audit fixes (Phase 6 hardening)."""
from __future__ import annotations

import json

import pytest

from app import fee_service
from app import voice_service as vs
from app.ai import approval_service, results_service
from app.ai import conversation_service as conv
from app.ai import model_config as mc
from app.ai import report_export_service as rex
from app.ai import web_search_service as ws
from app.ai import whatsapp_service as wa


# ------------------------------------------------------------------ web search
def test_custom_json_search_accepts_json_array_and_malformed_payloads(monkeypatch):
    cfg = mc.AISettings(
        web_search_provider="custom_json",
        web_search_endpoint="https://search.example.com/q",
        web_search_enabled=True,
    )
    payloads = [
        [{"url": "https://example.com/a", "title": "A"}],
        {"results": [{"url": "https://example.com/b", "title": "B"}]},
        {"items": [{"url": "https://example.com/c"}]},
        "garbage",
        42,
        None,
    ]
    for payload in payloads:
        monkeypatch.setattr(
            ws, "_http_get",
            lambda url, timeout, allow_loopback=False, _p=payload: (json.dumps(_p), url),
        )
        res = ws.search_web("test", settings=cfg)
        assert res["ok"] is True
        assert isinstance(res["results"], list)


def test_custom_json_search_handles_non_json_body(monkeypatch):
    cfg = mc.AISettings(
        web_search_provider="custom_json",
        web_search_endpoint="https://search.example.com/q",
        web_search_enabled=True,
    )
    monkeypatch.setattr(ws, "_http_get", lambda url, timeout, allow_loopback=False: ("<html>", url))
    res = ws.search_web("test", settings=cfg)
    assert res["ok"] is False
    assert "unavailable" in res["error"].lower()


# ------------------------------------------------------------------ export race
def test_export_cannot_be_executed_twice():
    req = rex.request_export("TEACHER_DIRECTORY", {}, export_format="CSV", requested_by="clerk")
    done = rex.execute_export(req["export_id"], actor="clerk")
    assert done["status"] == "EXPORTED"
    with pytest.raises(rex.ReportExportError, match="cannot be executed"):
        rex.execute_export(req["export_id"], actor="clerk")


def test_export_get_tolerates_corrupt_params_json():
    from app import database
    from app.export_models import ReportExport

    req = rex.request_export("TEACHER_DIRECTORY", {}, export_format="CSV", requested_by="clerk")
    with database.SessionLocal.begin() as db:
        row = db.get(ReportExport, req["export_id"])
        row.params_json = "{not json"
    got = rex.get_export(req["export_id"])
    assert got["params"] == {}


# ------------------------------------------------------------------ whatsapp send
def _configured_wa(monkeypatch):
    cfg = mc.AISettings(
        whatsapp_provider="meta_cloud", whatsapp_enabled=True,
        whatsapp_phone_number_id="123456", whatsapp_api_base="https://graph.facebook.com",
    )
    monkeypatch.setattr(mc, "get_whatsapp_token", lambda _cfg: "test-token-not-real")
    return cfg


def test_whatsapp_provider_payload_variants_do_not_crash(monkeypatch):
    cfg = _configured_wa(monkeypatch)

    class _Resp:
        def __init__(self, body):
            self._body = body
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def geturl(self):
            return "https://graph.facebook.com/v20.0/123456/messages"

        def read(self):
            return self._body

    monkeypatch.setattr(wa.urllib.request, "urlopen", lambda *_a, **_k: _Resp(b"[1,2]"))
    out = wa._post_to_provider(cfg, "tok", "+93701234567", "hi")
    assert out["provider_message_id"] is None

    monkeypatch.setattr(wa.urllib.request, "urlopen", lambda *_a, **_k: _Resp(b"not-json"))
    with pytest.raises(ValueError, match="non-JSON"):
        wa._post_to_provider(cfg, "tok", "+93701234567", "hi")


def test_whatsapp_http_error_is_formatted_and_marks_failed(monkeypatch):
    import urllib.error
    from datetime import date

    from app import student_relations as sr
    from app.student_service import save_student

    sid, _code = save_student({"first_name": "Bilal", "father_name": "Rahman",
                               "admission_date": date.today().isoformat()})
    gid = sr.create_guardian("Rahman Wali", "+93701234567")
    sr.link_guardian(sid, gid, "Father", is_primary=True)
    wa.record_consent(gid, "+93701234567", "OPT_IN", actor="operator")
    cfg = _configured_wa(monkeypatch)
    draft = wa.create_draft(student_id=sid, template_kind="GENERAL", language="ps",
                            custom_body="Salaam", created_by="operator", force_new=True)
    mid = draft["message_id"]
    wa.approve_message(mid, decided_by="operator")

    def _fail(*_a, **_kw):
        raise urllib.error.HTTPError("https://graph.facebook.com", 401, "Unauthorized", None, None)

    monkeypatch.setattr(wa, "_post_to_provider", _fail)
    res = wa.send_message(mid, decided_by="operator", settings=cfg)
    assert res["sent"] is False
    assert res["status"] == "FAILED"
    assert "401" in res["reason"]
    assert wa.get_message(mid)["status"] == "FAILED"


# ------------------------------------------------------------------ corrupt JSON rows
def test_corrupt_ai_rows_do_not_crash_readers():
    cid = conv.create_conversation(title="t")
    conv.add_message(cid, "user", "hello")
    import sqlite3

    with sqlite3.connect(conv.get_ai_db_path()) as conn:
        conn.execute("UPDATE ai_messages SET sources_json='{bad', tool_calls_json='notjson'")
        conn.execute(
            "INSERT INTO ai_approvals (tool_name, module, permission, args_json, preview_text, "
            "status, requested_by, created_at) VALUES ('x','M','write','{bad','p','PENDING','ai','2026-01-01')"
        )
    msg = conv.get_messages(cid)[0]
    assert msg["sources"] == []
    assert msg["tool_calls"] == []
    approvals = approval_service.list_approvals()
    assert approvals[0]["args"] == {}
    assert approvals[0]["result"] is None


# ------------------------------------------------------------------ voice import
def test_import_audio_never_deletes_the_users_source_file(tmp_path):
    big = tmp_path / "user-recording.wav"
    big.write_bytes(b"x" * (vs.MAX_AUDIO_BYTES + 10))
    with pytest.raises(vs.VoiceError):
        vs.import_audio(big)
    assert big.exists()

    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    with pytest.raises(vs.VoiceError):
        vs.import_audio(empty)
    assert empty.exists()

    good = tmp_path / "sample.wav"
    good.write_bytes(b"RIFF0000WAVEfmt ")
    sid = vs.import_audio(good, language="ps")
    assert sid >= 1
    assert good.exists()


# ------------------------------------------------------------------ numeric guards
def test_marks_must_be_finite_and_storeable():
    for bad in ("Infinity", "-Infinity", "NaN", "1e999"):
        with pytest.raises(results_service.ResultsError):
            results_service.create_result_draft(
                enrollment_id=1, exam_title="Term 1", exam_date="2026-01-01",
                total_marks=bad, marks_obtained="5",
            )


def test_huge_money_amounts_raise_typed_errors():
    for bad in ("1e999", "-1e999"):
        with pytest.raises(fee_service.FeeError):
            fee_service.money(bad)


# ------------------------------------------------------------------ input coercion
def test_course_and_finance_text_inputs_do_not_leak_attribute_errors():
    from app import course_service, finance_service

    assert course_service.create_shift(12345) >= 1
    assert course_service.create_program(54321, "Program") >= 1
    assert finance_service.create_expense_category(9876, "Category") >= 1
    assert finance_service.create_financial_account(6543, "CASH") >= 1
    with pytest.raises(finance_service.FinanceError):
        finance_service.create_financial_period(None, "2026-12-31")
    with pytest.raises(finance_service.FinanceError):
        finance_service.create_financial_account("Acc", "CASH", "0", "not-a-date")
    with pytest.raises(course_service.CourseManagementError):
        course_service.create_classroom("R1", "Room", "abc")


def test_attendance_policy_fine_amounts_are_validated():
    from app import attendance_policy_service as aps

    for bad in ("1e999", "999999999999999999999999", "Infinity", "NaN", "abc", None, "-1"):
        with pytest.raises(aps.AttendancePolicyError):
            aps.create_policy("2026-01-01", bad)
    with pytest.raises(aps.AttendancePolicyError, match="whole number"):
        aps.create_policy("2026-01-01", "250.50")
    assert aps.create_policy("2026-01-01", "250") >= 1


def test_basis_point_and_matrix_helpers_raise_typed_errors():
    from app import payroll_service, student_attendance_service, teacher_service

    with pytest.raises(teacher_service.TeacherError):
        teacher_service.percent_text("")
    with pytest.raises(teacher_service.TeacherError):
        teacher_service.percent_from_bps(10**20)
    assert teacher_service.percent_from_bps(5000) == teacher_service.Decimal("50.00")
    with pytest.raises(payroll_service.PayrollError):
        payroll_service.commission_for(None, 100)
    with pytest.raises(teacher_service.TeacherError):
        teacher_service.teacher_monthly_matrix("x", 1)
    with pytest.raises(student_attendance_service.StudentAttendanceError):
        student_attendance_service.student_monthly_matrix("x", 1)
