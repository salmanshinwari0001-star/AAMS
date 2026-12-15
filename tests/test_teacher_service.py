"""Teacher registration, profile, commission history, assignments, attendance, leaves."""
import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app import course_service as cs
from app import teacher_service as ts
from app.models import AuditLog


def _offering():
    category = cs.create_program_category("TCAT", "Teacher Test Category")
    program = cs.create_program("TPRG", "Teacher Program", category)
    course = cs.create_course(program, "TCRS", "Teacher Course")
    level = cs.create_level(course, "Level 1", 1)
    shift = cs.create_shift("Morning Shift T")
    term = cs.create_term("Term T", "2026-01-01", "2026-12-31")
    return cs.create_offering(course, level, shift, term, "TCLS", "A", "B1", "2026-01-01", "2026-12-31")


def test_teacher_registration_generates_unique_codes():
    first_id, first_code = ts.create_teacher({"first_name": "Ahmad", "father_name": "Karim", "joining_date": "2026-01-01"})
    second_id, second_code = ts.create_teacher({"first_name": "Sara", "joining_date": "2026-01-02"})
    assert first_code == "TCH-0001" and second_code == "TCH-0002"
    assert first_id != second_id
    with pytest.raises(ts.TeacherError):
        ts.create_teacher({"first_name": "", "joining_date": "2026-01-01"})
    with pytest.raises(ts.TeacherError):
        ts.create_teacher({"first_name": "Bad", "joining_date": "not-a-date"})
    with pytest.raises(ts.TeacherError):
        ts.create_teacher({"first_name": "Bad", "joining_date": "2026-01-01", "commission_percent": "150"})
    with pytest.raises(ts.TeacherError):
        ts.create_teacher({"first_name": "Bad", "joining_date": "2026-01-01", "email": "not-an-email"})
    teachers = ts.list_teachers()
    assert [t.teacher_code for t in teachers] == ["TCH-0001", "TCH-0002"]
    assert ts.list_teachers(query="ahmad")[0].teacher_code == "TCH-0001"


def test_teacher_profile_is_complete_and_commission_history_is_effective_dated():
    teacher_id, _ = ts.create_teacher({
        "first_name": "Nadia", "last_name": "Rahim", "father_name": "Omar",
        "joining_date": "2026-01-01", "phone": "0700000002", "specialty": "English",
        "gender": "Female", "employment_type": "FULL_TIME", "commission_percent": "20",
    })
    assert ts.effective_rate(teacher_id, "2026-06-01") == 2000
    ts.set_teacher_commission(teacher_id, "25", "2026-07-01", "Annual review")
    assert ts.effective_rate(teacher_id, "2026-06-30") == 2000
    assert ts.effective_rate(teacher_id, "2026-07-01") == 2500
    assert ts.effective_rate(teacher_id, "2026-12-31") == 2500
    history = ts.commission_history(teacher_id)
    assert [(r.commission_basis_points, r.effective_from, r.effective_to) for r in history] == [
        (2500, "2026-07-01", None),
        (2000, "2026-01-01", "2026-06-30"),
    ]
    with pytest.raises(ts.TeacherError):
        ts.set_teacher_commission(teacher_id, "30", "2026-07-01")  # duplicate effective date
    teacher = ts.get_teacher(teacher_id)
    assert teacher.commission_basis_points == 2500
    profile = ts.teacher_profile(teacher_id)
    assert profile["teacher"].teacher_code == "TCH-0001"
    assert profile["current_commission_bps"] is not None
    assert {k: profile[k] for k in ("qualifications", "documents", "assignments", "attendance", "leaves")} == {
        "qualifications": [], "documents": [], "assignments": [], "attendance": [], "leaves": []
    }


def test_teacher_update_contact_and_status_are_audited():
    teacher_id, _ = ts.create_teacher({"first_name": "Update", "joining_date": "2026-01-01"})
    ts.update_teacher(teacher_id, {"first_name": "Updated", "phone": "0700111222", "commission_percent": "12.5"})
    teacher = ts.get_teacher(teacher_id)
    assert teacher.first_name == "Updated" and teacher.phone == "0700111222"
    assert ts.effective_rate(teacher_id) == 1250
    ts.set_teacher_status(teacher_id, "Inactive")
    assert ts.get_teacher(teacher_id).status == "Inactive"
    assert ts.list_teachers(include_inactive=False) == []
    with pytest.raises(ts.TeacherError):
        ts.set_teacher_status(teacher_id, "Bogus")
    with ts.SessionLocal() as db:
        actions = [row.action for row in db.query(AuditLog).all()]
    assert "CREATE_TEACHER" in actions and "UPDATE_TEACHER" in actions and "SET_TEACHER_STATUS" in actions


def test_multiple_teachers_per_offering_and_commission_cap_never_redistributes():
    offering = _offering()
    t1, _ = ts.create_teacher({"first_name": "One", "joining_date": "2026-01-01", "commission_percent": "60"})
    t2, _ = ts.create_teacher({"first_name": "Two", "joining_date": "2026-01-01", "commission_percent": "50"})
    t3, _ = ts.create_teacher({"first_name": "Three", "joining_date": "2026-01-01", "commission_percent": "10"})
    a1 = ts.assign_teacher(offering, t1, "2026-01-01")
    assert ts.offering_rate_total(offering, "2026-06-01") == 6000
    # Second teacher's default 50% would make 110% -> rejected, nothing changes.
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, t2, "2026-01-01")
    assert len(ts.list_assignments(offering_id=offering)) == 1
    # An explicit individual override of 40% fits exactly at 100% and is allowed.
    a2 = ts.assign_teacher(offering, t2, "2026-01-01", commission_percent="40")
    assert ts.offering_rate_total(offering, "2026-06-01") == 10000
    rows = ts.list_assignments(offering_id=offering, active_only=True)
    assert {r["teacher"].teacher_id for r in rows} == {t1, t2}
    overrides = {r["teacher"].teacher_id: r["override_bps"] for r in rows}
    assert overrides[t1] is None and overrides[t2] == 4000
    # Third teacher cannot be added at 10% while the offering is at 100%.
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, t3, "2026-01-01")
    # Changing the override is also validated and never redistributes silently.
    with pytest.raises(ts.TeacherError):
        ts.update_assignment_rate(a2, "50")
    ts.update_assignment_rate(a2, "30")
    assert ts.offering_rate_total(offering, "2026-06-01") == 9000
    # Lower the first assignment to 20% override, then third at 10% fits.
    ts.update_assignment_rate(a1, "70")
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, t3, "2026-01-01")


def test_assignment_validation_dates_and_ending():
    offering = _offering()
    teacher, _ = ts.create_teacher({"first_name": "Dates", "joining_date": "2026-01-01", "commission_percent": "10"})
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, teacher, "2026-06-01", "2026-01-01")
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, teacher, "2026-01-01", confirmed_by="  ")
    assignment = ts.assign_teacher(offering, teacher, "2026-01-01", "2026-03-31")
    with pytest.raises(ts.TeacherError):
        ts.assign_teacher(offering, teacher, "2026-02-01", "2026-04-30")  # overlapping dates
    later = ts.assign_teacher(offering, teacher, "2026-05-01")  # after the ended one is fine
    ts.end_assignment(assignment, "2026-03-15", reason="Ended early")
    rows = ts.list_assignments(teacher_id=teacher)
    ended = next(r for r in rows if r["assignment"].assignment_id == assignment)
    assert ended["assignment"].valid_to == "2026-03-15"
    assert ended["assignment"].override_reason == "Ended early"
    ts.set_assignment_status(later, "Inactive", reason="Removed")
    by_status = {r["assignment"].assignment_id: r["assignment"].status
                 for r in ts.list_assignments(teacher_id=teacher, active_only=True)}
    assert by_status == {assignment: "Active"}
    with pytest.raises(ts.TeacherError):
        ts.set_assignment_status(later, "Weird")


def test_qualifications_and_documents_roundtrip(tmp_path, monkeypatch):
    teacher_id, _ = ts.create_teacher({"first_name": "Docs", "joining_date": "2026-01-01"})
    q_id = ts.add_qualification(teacher_id, "BA English", institution="Kabul University",
                                field_of_study="English", level="Bachelor",
                                start_year=2015, end_year=2019, grade="A")
    assert [q.title for q in ts.list_qualifications(teacher_id)] == ["BA English"]
    with pytest.raises(ts.TeacherError):
        ts.add_qualification(teacher_id, "Bad", start_year=2020, end_year=2018)
    with pytest.raises(ts.TeacherError):
        ts.add_qualification(teacher_id, "")
    ts.delete_qualification(q_id)
    assert ts.list_qualifications(teacher_id) == []

    monkeypatch.setattr(ts, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ts, "TEACHER_DOC_ROOT", (tmp_path / "teachers" / "documents").resolve())
    source = tmp_path / "certificate.pdf"
    source.write_bytes(b"%PDF-1.4 test certificate")
    document_id = ts.add_document(teacher_id, source, "CERTIFICATE", "Teaching certificate", notes="Original")
    docs = ts.list_documents(teacher_id)
    assert len(docs) == 1 and docs[0].title == "Teaching certificate"
    assert docs[0].document_type == "CERTIFICATE" and docs[0].size_bytes == len(source.read_bytes())
    stored = ts.document_path(document_id)
    assert stored.is_file() and stored.parent == (tmp_path / "teachers" / "documents").resolve()
    with pytest.raises(ts.TeacherError):
        ts.add_document(teacher_id, source, "WRONG", "Bad type")
    with pytest.raises(ts.TeacherError):
        ts.add_document(teacher_id, tmp_path / "missing.pdf", "OTHER", "Missing")
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    with pytest.raises(ts.TeacherError):
        ts.add_document(teacher_id, empty, "OTHER", "Empty")
    ts.delete_document(document_id)
    assert ts.list_documents(teacher_id) == []
    assert not stored.exists()


def test_attendance_is_single_row_per_day_and_never_changes_commission():
    teacher_id, _ = ts.create_teacher({"first_name": "Att", "joining_date": "2026-01-01", "commission_percent": "15"})
    first = ts.record_attendance(teacher_id, "2026-01-05", "PRESENT")
    second = ts.record_attendance(teacher_id, "2026-01-05", "LATE", remarks="Arrived 20 min late")
    assert first == second
    ts.record_attendance(teacher_id, "2026-01-06", "UNAPPROVED_ABSENCE")
    ts.record_attendance(teacher_id, "2026-01-07", "APPROVED_LEAVE")
    with pytest.raises(ts.TeacherError):
        ts.record_attendance(teacher_id, "2026-01-08", "BOGUS")
    with pytest.raises(ts.TeacherError):
        ts.record_attendance(teacher_id, "2999-01-01", "PRESENT")
    summary = ts.attendance_summary(teacher_id, "2026-01-01", "2026-01-31")
    assert summary["PRESENT"] == 0 and summary["LATE"] == 1
    assert summary["UNAPPROVED_ABSENCE"] == 1 and summary["APPROVED_LEAVE"] == 1
    assert summary["TOTAL"] == 3
    # Attendance never alters the teacher's commission rate.
    assert ts.effective_rate(teacher_id) == 1500
    with ts.SessionLocal() as db:
        try:
            db.execute(ts.TeacherAttendance.__table__.insert().values(
                teacher_id=teacher_id, attendance_date="2026-01-05", status="PRESENT", created_at="x"))
            db.commit()
            raise AssertionError("duplicate attendance day was accepted")
        except IntegrityError:
            db.rollback()


def test_leave_workflow_pending_to_decided_and_cancel():
    teacher_id, _ = ts.create_teacher({"first_name": "Leave", "joining_date": "2026-01-01"})
    leave_id = ts.request_leave(teacher_id, "ANNUAL", "2026-02-01", "2026-02-03", "Family trip", "Administrator")
    assert ts.list_leaves(teacher_id)[0].status == "PENDING"
    with pytest.raises(ts.TeacherError):
        ts.decide_leave(leave_id, "MAYBE", "Director")
    with pytest.raises(ts.TeacherError):
        ts.decide_leave(leave_id, "APPROVED", " ")
    ts.decide_leave(leave_id, "APPROVED", "Director", "Approved")
    leave = ts.list_leaves(teacher_id)[0]
    assert leave.status == "APPROVED" and leave.decided_by == "Director"
    with pytest.raises(ts.TeacherError):
        ts.decide_leave(leave_id, "REJECTED", "Director")  # already decided
    # Approved leave marks uncovered days as APPROVED_LEAVE in attendance.
    attendance = {a.attendance_date: a.status for a in ts.list_attendance(teacher_id)}
    assert attendance == {"2026-02-01": "APPROVED_LEAVE", "2026-02-02": "APPROVED_LEAVE",
                          "2026-02-03": "APPROVED_LEAVE"}
    # A second request can be cancelled while pending and rejected otherwise.
    second = ts.request_leave(teacher_id, "SICK", "2026-03-01", "2026-03-01", "Cold")
    ts.cancel_leave(second)
    assert [l.status for l in ts.list_leaves(teacher_id) if l.leave_id == second] == ["CANCELLED"]
    third = ts.request_leave(teacher_id, "SICK", "2026-04-01", "2026-04-01", "Cold")
    ts.decide_leave(third, "REJECTED", "Director", "Not needed")
    with pytest.raises(ts.TeacherError):
        ts.cancel_leave(third)
    with pytest.raises(ts.TeacherError):
        ts.request_leave(teacher_id, "ANNUAL", "2026-05-02", "2026-05-01", "Bad dates")
    with pytest.raises(ts.TeacherError):
        ts.request_leave(teacher_id, "ANNUAL", "2026-05-01", "2026-05-02", "  ")


def test_approved_leave_does_not_overwrite_existing_attendance():
    teacher_id, _ = ts.create_teacher({"first_name": "Overlap", "joining_date": "2026-01-01"})
    ts.record_attendance(teacher_id, "2026-06-02", "PRESENT")
    leave_id = ts.request_leave(teacher_id, "SICK", "2026-06-01", "2026-06-03", "Illness")
    ts.decide_leave(leave_id, "APPROVED", "Director")
    attendance = {a.attendance_date: a.status for a in ts.list_attendance(teacher_id)}
    assert attendance == {"2026-06-01": "APPROVED_LEAVE", "2026-06-02": "PRESENT",
                          "2026-06-03": "APPROVED_LEAVE"}


def test_course_service_assign_teacher_uses_the_same_rules_as_teacher_service():
    from app import course_service as cs_mod
    offering = _offering()
    first, _ = ts.create_teacher({"first_name": "Via", "joining_date": "2026-01-01", "commission_percent": "60"})
    second, _ = ts.create_teacher({"first_name": "Course", "joining_date": "2026-01-01", "commission_percent": "50"})
    cs_mod.assign_teacher(offering, first, "2026-01-01")
    # 60% + default 50% exceeds 100% -> rejected with the course error type too.
    with pytest.raises(cs_mod.CourseManagementError):
        cs_mod.assign_teacher(offering, second, "2026-01-01")
    # Explicit 30% override fits (90%) and multiple teachers share the offering.
    cs_mod.assign_teacher(offering, second, "2026-01-01", commission_percent="30")
    assert len(ts.list_assignments(offering_id=offering, active_only=True)) == 2
    assert ts.offering_rate_total(offering, "2026-06-01") == 9000
    # Same teacher overlapping dates is rejected through this path as well.
    with pytest.raises(cs_mod.CourseManagementError):
        cs_mod.assign_teacher(offering, first, "2026-02-01")


def test_commission_rate_history_is_append_only_at_database_layer():
    ts.create_teacher({"first_name": "Hist", "joining_date": "2026-01-01", "commission_percent": "10"})
    with ts.SessionLocal() as db:
        from app.academic_models import TeacherCommissionRate
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherCommissionRate.__table__.update().values(commission_basis_points=9999))
            db.commit()
        db.rollback()
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(TeacherCommissionRate.__table__.delete())
            db.commit()
        db.rollback()
