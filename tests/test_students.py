import pytest
from sqlalchemy.exc import IntegrityError

from app import student_service as service
from app.models import Student


def data(**overrides):
    result={"first_name":"Amina","father_name":"Rahim","admission_date":"2026-12-13"}; result.update(overrides); return result

def test_create_search_and_code():
    sid,code=service.save_student(data())
    assert code.startswith("ADE-") and service.search_students("Amina")[0].student_id==sid

def test_required_names_reject_spaces():
    with pytest.raises(service.ValidationError): service.save_student(data(first_name="   "))

def test_edit_and_soft_deactivate():
    sid,_=service.save_student(data()); service.save_student(data(first_name="Sara"),sid)
    assert service.search_students("Sara")[0].status=="Active"
    service.deactivate_student(sid)
    assert service.search_students("Sara")[0].status=="Inactive"
    assert service.search_students("Sara",False)==[]

def test_database_rejects_bad_status():
    with service.SessionLocal() as db:
        db.add(Student(student_code="X",first_name="X",father_name="Y",admission_date="2026-01-01",status="Bogus",created_at="x",updated_at="x"))
        with pytest.raises(IntegrityError): db.commit()
