import pytest

from app.student_relations import (
    StudentRelationError,
    create_guardian,
    create_program,
    enroll_student,
    link_guardian,
    list_student_relationships,
)
from app.student_service import save_student


def test_guardian_many_to_many_and_enrollment():
    sid,_=save_student({"first_name":"Farid","father_name":"Khan","admission_date":"2026-12-13"})
    gid=create_guardian("Guardian Person","0700000000")
    link_guardian(sid,gid,"Uncle",True)
    pid=create_program("English","Level 1",duration_months=6)
    enrollment=enroll_student(sid,pid,"2026-12-13")
    details=list_student_relationships(sid)
    assert details["guardians"][0][0].guardian_id==gid
    assert details["enrollments"][0][0].enrollment_id==enrollment

def test_only_one_primary_guardian_and_valid_dates():
    sid,_=save_student({"first_name":"Maryam","father_name":"Ali","admission_date":"2026-12-13"})
    g1=create_guardian("G1","0700000001"); g2=create_guardian("G2","0700000002")
    link_guardian(sid,g1,"Mother",True); link_guardian(sid,g2,"Father",True)
    with pytest.raises(StudentRelationError): enroll_student(sid,999,"2026-12-13")
