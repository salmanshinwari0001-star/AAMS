"""Headless GUI tests for all desktop windows.

Run with `QT_QPA_PLATFORM=offscreen` (CI does this automatically). If PySide6
cannot load Qt libraries on the host, the module is skipped cleanly.
"""
import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtWidgets
except ImportError as exc:  # Qt system libraries missing on this host
    pytest.skip(f"PySide6/Qt is not loadable in this environment: {exc}", allow_module_level=True)

from app import administrator_service as admins
from app import fee_service as fees
from app import finance_service as fin
from app.student_service import save_student


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


@pytest.fixture
def gui_modules(monkeypatch):
    """Point UI modules at the isolated in-memory database session factory.

    `isolated_database` (tests/conftest.py) already creates every table and
    trigger in an in-memory database and patches SessionLocal on service
    modules; this fixture extends that to the UI modules that import it directly.
    """
    from app import administrator_service, finance_service
    from app.ui import (
        academic_dashboard_window,
        academic_reports_window,
        certificate_window,
        enrollment_window,
        exam_window,
        fee_window,
        finance_transactions_window,
        finance_window,
        main_window,
        monthly_close_window,
        program_course_window,
        qr_card_window,
        relations_window,
        student_attendance_window,
        teacher_assignment_window,
        teacher_attendance_window,
        teacher_profile_window,
        teacher_registration_window,
        teacher_reports_window,
        teacher_salary_window,
    )

    factory = finance_service.SessionLocal
    for module in (academic_dashboard_window, academic_reports_window, certificate_window,
                   enrollment_window, exam_window, fee_window, finance_window,
                   finance_transactions_window, main_window, monthly_close_window, qr_card_window,
                   program_course_window, relations_window, student_attendance_window,
                   administrator_service,
                   teacher_assignment_window, teacher_attendance_window,
                   teacher_profile_window, teacher_registration_window,
                   teacher_reports_window, teacher_salary_window):
        if hasattr(module, "SessionLocal"):
            monkeypatch.setattr(module, "SessionLocal", factory)
    return {
        "main_window": main_window, "fee_window": fee_window, "finance_window": finance_window,
        "finance_transactions_window": finance_transactions_window,
        "monthly_close_window": monthly_close_window, "program_course_window": program_course_window,
        "relations_window": relations_window,
        "student_attendance_window": student_attendance_window,
        "teacher_assignment_window": teacher_assignment_window,
        "teacher_attendance_window": teacher_attendance_window,
        "teacher_profile_window": teacher_profile_window,
        "teacher_registration_window": teacher_registration_window,
        "teacher_reports_window": teacher_reports_window,
        "teacher_salary_window": teacher_salary_window,
    }


@pytest.fixture(autouse=True)
def quiet_dialogues(monkeypatch):
    """Replace modal dialogs so button clicks never block the test run."""
    messages = []

    def record(kind):
        def _dialog(parent, title, text="", *args, **kwargs):
            messages.append((kind, title, text))
            return QtWidgets.QMessageBox.Ok
        return _dialog

    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, staticmethod(record(name)))
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes))
    return messages


def test_student_form_collects_only_checked_optional_fields(qapp, gui_modules):
    main_window = gui_modules["main_window"]
    form = main_window.StudentForm()
    form.show()
    qapp.processEvents()
    form.fields["first_name"].setText("Ahmad")
    form.fields["father_name"].setText("Karim")
    form.fields["phone"].setText("0700000001")  # unchecked -> ignored
    values = form.values()
    assert values["first_name"] == "Ahmad" and values["father_name"] == "Karim"
    assert values["phone"] is None
    assert values["admission_date"]

    form.optional_checks["email"].setChecked(True)
    with pytest.raises(ValueError):
        form.values()


def test_main_window_search_and_refresh(qapp, gui_modules):
    main_window = gui_modules["main_window"]
    save_student({"first_name": "Amina", "father_name": "Rahim", "admission_date": "2026-12-13"})
    window = main_window.MainWindow()
    window.show()
    qapp.processEvents()
    assert window.table.rowCount() == 1
    assert window.table.item(0, 1).text().startswith("ADE-")
    window.search.setText("Amina")
    window.refresh()
    assert window.table.rowCount() == 1
    window.search.setText("no-such-student")
    assert window.table.rowCount() == 0
    window.close()


def test_main_window_opens_all_child_windows(qapp, gui_modules):
    main_window = gui_modules["main_window"]
    window = main_window.MainWindow()
    window.show()
    for opener in ("open_relations", "open_student_attendance", "open_fees", "open_finance",
                   "open_finance_transactions", "open_program_courses",
                   "open_monthly_close", "open_teachers", "open_teacher_profile",
                   "open_teacher_assignments", "open_teacher_attendance",
                   "open_teacher_salary", "open_teacher_reports"):
        getattr(window, opener)()
    qapp.processEvents()
    assert window.relations_window.windowTitle() == "Guardians and courses"
    assert window.student_attendance_window.windowTitle() == "Student attendance"
    assert "Fee Management" in window.fee_window.windowTitle()
    assert window.finance_window.windowTitle() == "Center Financial Overview"
    assert window.finance_transactions_window.windowTitle() == "Financial transactions"
    assert "Offerings" in window.program_course_window.windowTitle()
    assert "Monthly Financial Closing" in window.monthly_close_window.windowTitle()
    assert window.teacher_registration_window.windowTitle() == "Teacher registration"
    assert window.teacher_profile_window.windowTitle() == "Teacher profile"
    assert window.teacher_assignment_window.windowTitle() == "Teacher course assignments"
    assert window.teacher_attendance_window.windowTitle() == "Teacher attendance and leaves"
    assert window.teacher_salary_window.windowTitle() == "Teacher salary"
    assert window.teacher_reports_window.windowTitle() == "Teacher reports"
    window.close()


def test_fee_window_lists_generated_charges(qapp, gui_modules):
    fee_window = gui_modules["fee_window"].FeeWindow
    student_id, _ = save_student({"first_name": "Fee", "father_name": "Student", "admission_date": "2026-01-01"})
    year = fees.create_academic_year("AY-GUI", date(2026, 1, 1), date(2027, 1, 1))
    plan = fees.create_fee_plan(year, "Standard")
    fees.add_fee_component(plan, "Tuition", "100.00")
    assignment = fees.assign_plan(student_id, plan, 1, 1)
    fees.generate_monthly_charges(assignment, 2026)
    window = fee_window()
    window.show()
    qapp.processEvents()
    assert window.table.rowCount() == 1
    assert "100.00" in window.table.item(0, 6).text()
    assert "Students 1" in window.summary.text()
    window.close()


def test_finance_overview_refreshes_from_posted_records(qapp, gui_modules):
    finance_window = gui_modules["finance_window"].FinanceWindow
    account = fin.create_financial_account("Cash box", "CASH", "1000", "2026-01-01")
    fin.record_other_income("Donation", "25.50", "2026-01-05T10:00:00", account, "tester")
    window = finance_window()
    window.show()
    qapp.processEvents()
    window.start_date.setDate(QtCore.QDate(2026, 1, 1))
    window.end_date.setDate(QtCore.QDate(2026, 1, 31))
    window.refresh()
    assert "25.50" in window.labels["other_income_minor"].text()
    assert "1,025.50" in window.labels["cash_bank_balance_minor"].text()
    window.close()


def test_monthly_close_window_shows_periods_reopens_and_corrections(qapp, gui_modules):
    monthly_close_window = gui_modules["monthly_close_window"].MonthlyCloseWindow
    admins.create_administrator("director", "Correct-Horse-1")
    account = fin.create_financial_account("Cash box", "CASH", "500", "2026-01-01")
    period = fin.create_financial_period("2026-01-01", "2026-01-31")
    fin.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")
    fin.submit_period_for_review(period, "tester")
    fin.close_financial_period(period, 1, "director")
    fin.create_financial_period("2026-02-01", "2026-02-28")
    fin.post_financial_correction(
        "OTHER_INCOME", 1, "OTHER_INCOME", "-10.00", reason="Overstated",
        approved_by="Accountant", posted_on="2026-02-05", username="director", password="Correct-Horse-1",
    )
    window = monthly_close_window()
    window.show()
    qapp.processEvents()
    assert window.period_table.rowCount() == 2
    assert "CLOSED" in window.period_table.item(0, 3).text()
    assert window.snapshot_table.rowCount() == 1
    assert window.correction_table.rowCount() == 1
    assert "-10.00" in window.correction_table.item(0, 4).text()
    assert "director" in window.status_label.text()
    window.close()


def test_relations_and_program_windows_open_with_data(qapp, gui_modules):
    relations_window = gui_modules["relations_window"].RelationsWindow
    program_window = gui_modules["program_course_window"].ProgramCourseWindow
    student_id, _ = save_student({"first_name": "Rel", "father_name": "Student", "admission_date": "2026-01-01"})
    from app import student_relations
    program_id = student_relations.create_program("English")
    student_relations.enroll_student(student_id, program_id, "2026-01-01")
    relations = relations_window()
    relations.student_id = student_id
    details = student_relations.list_student_relationships(student_id)
    assert details["enrollments"][0][0].program_id == program_id
    program_view = program_window()
    program_view.show()
    qapp.processEvents()
    assert program_view.program_table.rowCount() >= 1
    program_view.close()
    relations.close()

def test_monthly_close_window_buttons_drive_full_closing_cycle(qapp, gui_modules, monkeypatch):
    """Drive close, correction and authorized reopen through the window's handlers."""
    monthly_close_window = gui_modules["monthly_close_window"].MonthlyCloseWindow
    admins.create_administrator("director", "Correct-Horse-1")
    account = fin.create_financial_account("Cash box", "CASH", "500", "2026-01-01")
    fin.create_financial_period("2026-01-01", "2026-01-31")
    fin.record_other_income("Donation", "100.00", "2026-01-05T10:00:00", account, "tester")

    window = monthly_close_window()
    window.show()
    qapp.processEvents()
    window.period_table.setCurrentCell(0, 0)
    # Submit for review via the handler, then close with administrator credentials.
    window.submit_selected()
    assert "REVIEW" in window.period_table.item(0, 3).text()
    answers = iter(["director", "Correct-Horse-1"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: (next(answers), True)))
    window.close_selected()
    assert "CLOSED" in window.period_table.item(0, 3).text()
    assert window.snapshot_table.rowCount() == 1

    # Add an open February period through the window's new-period handler.
    texts = iter(["2026-02-01", "2026-02-28"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: (next(texts), True)))
    window.new_period()
    assert window.period_table.rowCount() == 2

    # Post an adjustment in February against the closed January income.
    items = iter(["OTHER_INCOME (OTHER_INCOME)", "ADJUSTMENT"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", staticmethod(lambda *a, **k: (next(items), True)))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getInt", staticmethod(lambda *a, **k: (1, True)))
    texts = iter(["-10.00", "Income overstated", "Accountant", "2026-02-05", "director", "Correct-Horse-1"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: (next(texts), True)))
    window.post_correction()
    assert window.correction_table.rowCount() == 1
    assert "-10.00" in window.correction_table.item(0, 4).text()

    # Reopen the closed January period with a documented reason and credentials.
    window.period_table.setCurrentCell(0, 0)
    texts = iter(["Approved January correction", "director", "Correct-Horse-1"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: (next(texts), True)))
    window.reopen_selected()
    assert "OPEN" in window.period_table.item(0, 3).text()
    assert "gen 1" in window.period_table.item(0, 3).text()
    assert window.reopen_table.rowCount() == 1
    assert "Approved January correction" in window.reopen_table.item(0, 4).text()
    window.close()

def test_language_button_switches_whole_ui_and_layout_direction(qapp, gui_modules):
    """The language button cycles English -> Pashto -> Dari and applies RTL."""
    from app import i18n

    main_window = gui_modules["main_window"]
    i18n.set_language("en")
    window = main_window.MainWindow()
    window.show()
    qapp.processEvents()
    assert "Adeeb Management System" in window.windowTitle()
    assert window.language_button.text().endswith("English")
    assert QtWidgets.QApplication.layoutDirection() == QtCore.Qt.LeftToRight

    window.cycle_language()  # -> Pashto
    qapp.processEvents()
    assert i18n.get_language() == "ps"
    assert "اديب" in window.windowTitle()
    assert "پښتو" in window.language_button.text()
    assert window.action_buttons["Add student"].text() == "زده‌کوونکی اضافه کړه"
    assert window.table.horizontalHeaderItem(1).text() == "کوډ"
    assert QtWidgets.QApplication.layoutDirection() == QtCore.Qt.RightToLeft

    window.cycle_language()  # -> Dari
    qapp.processEvents()
    assert i18n.get_language() == "fa"
    assert "ادیب" in window.windowTitle()
    assert window.action_buttons["Monthly closing"].text() == "بستن ماهانه"
    assert QtWidgets.QApplication.layoutDirection() == QtCore.Qt.RightToLeft

    window.cycle_language()  # -> English
    qapp.processEvents()
    assert i18n.get_language() == "en"
    assert window.action_buttons["Add student"].text() == "Add student"
    assert QtWidgets.QApplication.layoutDirection() == QtCore.Qt.LeftToRight
    window.close()


def test_language_button_repaints_open_child_windows(qapp, gui_modules):
    """Child windows that are already open are retranslated live."""
    from app import i18n

    main_window = gui_modules["main_window"]
    i18n.set_language("en")
    window = main_window.MainWindow()
    window.show()
    window.open_fees()
    window.open_finance()
    window.open_monthly_close()
    qapp.processEvents()
    assert "Fee Management" in window.fee_window.windowTitle()

    window.switch_language("ps")
    qapp.processEvents()
    assert "د فیس مدیریت" in window.fee_window.windowTitle()
    assert "د مرکز مالي کتنه" in window.finance_window.windowTitle()
    assert "میاشتنی مالي بندول" in window.monthly_close_window.windowTitle()
    for child in (window.fee_window, window.finance_window, window.monthly_close_window):
        child.close()
    i18n.set_language("en")
    window.close()


def test_teacher_windows_open_register_and_retranslate(qapp, gui_modules):
    """Teacher windows load real data, list teachers and follow language changes."""
    from app import course_service as cs
    from app import i18n
    from app import teacher_service as ts

    i18n.set_language("en")
    category = cs.create_program_category("GUITCAT", "GUI Teacher Category")
    program = cs.create_program("GUITPRG", "GUI Teacher Program", category)
    course = cs.create_course(program, "GUITCRS", "GUI Teacher Course")
    level = cs.create_level(course, "GUI Level", 1)
    shift = cs.create_shift("GUI Shift")
    term = cs.create_term("GUI Term", "2026-01-01", "2026-12-31")
    offering = cs.create_offering(course, level, shift, term, "GUITCLS", "A", "B1",
                                  "2026-01-01", "2026-12-31")
    teacher_id, _ = ts.create_teacher({"first_name": "Gui", "last_name": "Teacher",
                                       "joining_date": "2026-01-01", "commission_percent": "25"})
    ts.assign_teacher(offering, teacher_id, "2026-01-01", commission_percent="30")

    main_window = gui_modules["main_window"]
    window = main_window.MainWindow()
    window.show()
    for opener in ("open_teachers", "open_teacher_profile", "open_teacher_assignments",
                   "open_teacher_attendance", "open_teacher_salary", "open_teacher_reports"):
        getattr(window, opener)()
    qapp.processEvents()
    assert window.teacher_registration_window.table.rowCount() == 1
    assert window.teacher_attendance_window.teacher_filter.count() == 2  # All + one teacher
    assert window.teacher_salary_window.teacher_combo.count() == 2
    assert window.teacher_reports_window.report_combo.count() == 15
    # Profile loads every tab for the selected teacher (including Schedule).
    profile = window.teacher_profile_window
    profile.teacher_id = teacher_id
    profile.refresh()
    assert profile.assign_table.rowCount() == 1
    assert profile.schedule_table.rowCount() == 0
    assert profile.rate_table.rowCount() == 1
    assert profile.qual_table.rowCount() == 0
    # A report runs and reports its row count.
    reports_window = window.teacher_reports_window
    reports_window.report_combo.setCurrentIndex(0)
    reports_window.run_report()
    data_rows = len(reports_window.current_report["rows"])
    assert data_rows >= 1
    assert reports_window.table.rowCount() >= data_rows
    assert f"{data_rows} rows" in reports_window.status_label.text()
    # Language switch retranslates every open teacher window.
    window.switch_language("ps")
    qapp.processEvents()
    assert window.teacher_registration_window.windowTitle() == "د ښوونکي ثبت"
    assert window.teacher_salary_window.windowTitle() == "د ښوونکي معاش"
    window.switch_language("fa")
    qapp.processEvents()
    assert window.teacher_registration_window.windowTitle() == "ثبت معلم"
    window.switch_language("en")
    qapp.processEvents()
    assert window.teacher_registration_window.windowTitle() == "Teacher registration"
    for child in (window.teacher_registration_window, window.teacher_profile_window,
                  window.teacher_assignment_window, window.teacher_attendance_window,
                  window.teacher_salary_window, window.teacher_reports_window):
        child.close()
    window.close()


def test_theme_button_toggles_light_and_dark_stylesheet(qapp, gui_modules):
    """The theme button applies the light/dark stylesheet to the application."""
    from app import theme as app_theme

    main_window = gui_modules["main_window"]
    app_theme.set_theme("light")
    window = main_window.MainWindow()
    window.show()
    qapp.processEvents()
    app_theme.apply_theme(qapp, "light")
    assert "#f5f7fa" in qapp.styleSheet()
    assert "سپین" not in window.theme_button.text()  # English labels active

    window.toggle_theme()
    qapp.processEvents()
    assert app_theme.get_theme() == "dark"
    assert "#161d27" in qapp.styleSheet()
    assert "Dark" in window.theme_button.text()

    window.toggle_theme()
    qapp.processEvents()
    assert app_theme.get_theme() == "light"
    assert "#f5f7fa" in qapp.styleSheet()
    assert "Light" in window.theme_button.text()
    window.close()
    app_theme.set_theme("light")


def test_student_attendance_and_finance_transactions_windows(qapp, gui_modules, monkeypatch):
    """Both new windows load real records, run roll call and retranslate live."""
    from app import i18n
    from app import student_relations as sr

    monkeypatch.setattr(
        gui_modules["student_attendance_window"].QMessageBox,
        "information",
        lambda *_args, **_kwargs: QtWidgets.QMessageBox.Ok,
    )
    i18n.set_language("en")
    today_text = date.today().isoformat()
    student_id, _ = save_student({
        "first_name": "Hamed", "father_name": "Yusuf", "admission_date": today_text,
    })
    program_id = sr.create_program("Math Track")
    sr.enroll_student(student_id, program_id, today_text)

    cash = fin.create_financial_account("Cash Desk", "CASH", "500.00", today_text)
    cat = fin.create_expense_category("SUP", "Supplies")
    fin.create_expense(cat, "50.00", today_text, "Markers")
    fin.record_other_income("Donation", "120.00", today_text + "T09:00:00", cash, description="Book fair")

    main_window = gui_modules["main_window"]
    window = main_window.MainWindow()
    window.show()
    window.open_student_attendance()
    window.open_attendance_policies()
    window.open_teacher_attendance()
    window.open_finance_transactions()
    qapp.processEvents()

    att_win = window.student_attendance_window
    assert att_win.tabs.count() == 6
    assert att_win.roll_table.rowCount() == 1
    att_win.mark_all_present()
    att_win.save_roll_call()
    qapp.processEvents()
    assert att_win.record_table.rowCount() == 1
    assert att_win.summary_table.rowCount() == 1

    pol_win = window.attendance_policy_window
    assert pol_win.tabs.count() == 2

    t_att_win = window.teacher_attendance_window
    assert t_att_win.tabs.count() == 5

    fin_win = window.finance_transactions_window
    assert fin_win.tabs.count() == 6
    assert fin_win.exp_table.rowCount() == 1
    assert fin_win.inc_table.rowCount() == 1
    assert fin_win.acc_table.rowCount() == 1
    assert fin_win.mov_table.rowCount() == 1

    window.switch_language("ps")
    qapp.processEvents()
    assert att_win.windowTitle() == "د زده‌کوونکو حاضري"
    assert pol_win.windowTitle() == "د حاضري تګلارې"
    assert fin_win.windowTitle() == "مالي معاملې"
    window.switch_language("fa")
    qapp.processEvents()
    assert att_win.windowTitle() == "حاضری شاگردان"
    assert pol_win.windowTitle() == "پالیسی‌های حاضری"
    assert fin_win.windowTitle() == "معاملات مالی"
    window.switch_language("en")
    att_win.close()
    pol_win.close()
    t_att_win.close()
    fin_win.close()
    window.close()


def test_ai_assistant_window_navigation_and_retranslation(qapp, gui_modules):
    """AIMainWindow renders 3 panes, navigates all views and retranslates live."""
    from app import i18n

    i18n.set_language("en")
    main_window = gui_modules["main_window"]
    window = main_window.MainWindow()
    window.show()
    window.open_ai_assistant()
    qapp.processEvents()

    ai_win = window.ai_main_window
    assert ai_win.windowTitle() == "Adeeb AI Assistant"
    assert len(ai_win.sidebar_buttons) == 10
    assert ai_win.stack.count() == 7

    for slot in ("show_history", "show_voice", "show_database", "show_settings", "show_tools", "show_usage", "show_chat"):
        getattr(ai_win, slot)()
        qapp.processEvents()
    assert ai_win.tools_table.rowCount() >= 20

    window.switch_language("ps")
    qapp.processEvents()
    assert ai_win.windowTitle() == "د ادیب ځیرک مرستیال"
    window.switch_language("fa")
    qapp.processEvents()
    assert ai_win.windowTitle() == "دستیار هوشمند ادیب"
    window.switch_language("en")
    ai_win.close()
    window.close()


def test_phase4_academic_windows_open_and_retranslate(qapp, gui_modules):
    """All Phase 4 child screens initialize against the isolated DB and follow language changes."""
    from app import i18n

    i18n.set_language("en")
    window = gui_modules["main_window"].MainWindow()
    window.show()
    for opener in (
        "open_academic_dashboard",
        "open_enrollments",
        "open_exams",
        "open_certificates",
        "open_qr_cards",
        "open_academic_reports",
    ):
        getattr(window, opener)()
    qapp.processEvents()

    children = (
        (window.academic_dashboard_window, "Academic dashboard"),
        (window.enrollment_window, "Enrollment management"),
        (window.exam_window, "Exams and grading"),
        (window.certificate_window, "Certificate management"),
        (window.qr_card_window, "QR student card"),
        (window.academic_reports_window, "Academic reports"),
    )
    for child, key in children:
        assert child.windowTitle() == i18n.t(key)

    for language in ("ps", "fa"):
        window.switch_language(language)
        qapp.processEvents()
        for child, key in children:
            assert child.windowTitle() == i18n.t(key)

    window.switch_language("en")
    for child, _key in children:
        child.close()
    window.close()
