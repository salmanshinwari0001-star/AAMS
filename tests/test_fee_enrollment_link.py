from datetime import date

from app import fee_assignment_service, fee_service, student_relations, student_service
from app.fee_models import StudentFeeAssignment


def test_legacy_fee_assignment_is_explicitly_linked_to_enrollment():
    today = date.today()
    student_id, _ = student_service.save_student({
        "first_name": "Amina", "father_name": "Rahim", "admission_date": today.isoformat()
    })
    program_id = student_relations.create_program("English")
    enrollment_id = student_relations.enroll_student(student_id, program_id, today.isoformat())
    year_id = fee_service.create_academic_year("Test Year", date(today.year, 1, 1), date(today.year + 1, 1, 1))
    plan_id = fee_service.create_fee_plan(year_id, "English plan")
    assignment_id = fee_service.assign_plan(student_id, plan_id, enrollment_id=enrollment_id)
    second_program = student_relations.create_program("Arabic")
    second_enrollment = student_relations.enroll_student(student_id, second_program, today.isoformat())
    second_assignment = fee_service.assign_plan(student_id, plan_id, enrollment_id=second_enrollment)
    assert assignment_id != second_assignment

    legacy_assignment = fee_service.assign_plan(student_id, plan_id)
    third_program = student_relations.create_program("Calligraphy")
    third_enrollment = student_relations.enroll_student(student_id, third_program, today.isoformat())
    fee_assignment_service.link_assignment_to_enrollment(legacy_assignment, third_enrollment, "test-admin")
    with fee_assignment_service.SessionLocal() as db:
        row = db.get(StudentFeeAssignment, legacy_assignment)
        assert row.enrollment_id == third_enrollment
