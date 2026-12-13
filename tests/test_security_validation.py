import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import photo_service, student_relations
from app.models import StudentGuardian
from app.photo_service import PhotoError, set_current_photo
from app.student_service import ValidationError, save_student


def test_email_length_and_dob_validation():
    base={"first_name":" A ","father_name":"B","admission_date":"2026-12-13"}
    with pytest.raises(ValidationError): save_student({**base,"email":"bad@host"})
    with pytest.raises(ValidationError): save_student({**base,"first_name":"x"*101})
    with pytest.raises(ValidationError): save_student({**base,"date_of_birth":"2026-12-14"})
    sid,code=save_student({**base,"email":"person@example.org"})
    assert sid and code

def test_foreign_keys_and_single_primary_guardian():
    sid,_=save_student({"first_name":"Student","father_name":"Parent","admission_date":"2026-12-13"})
    g1=student_relations.create_guardian("One","0700000001")
    g2=student_relations.create_guardian("Two","0700000002")
    student_relations.link_guardian(sid,g1,"Mother",True)
    student_relations.link_guardian(sid,g2,"Father",True)
    links=student_relations.list_student_relationships(sid)["guardians"]
    assert sum(link.is_primary for _,link in links)==1
    with student_relations.SessionLocal() as db:
        assert db.execute(text("PRAGMA foreign_keys")).scalar_one()==1
        with pytest.raises(IntegrityError):
            db.add(StudentGuardian(student_id=98765,guardian_id=g1,relationship="A",is_primary=0,created_at="x")); db.commit()

def test_photo_pixel_limit_rejects_large_images(tmp_path,monkeypatch):
    sid,_=save_student({"first_name":"Photo","father_name":"Owner","admission_date":"2026-12-13"})
    image=tmp_path/"image.png"; Image.new("RGB",(10,10)).save(image)
    monkeypatch.setattr(photo_service,"MAX_PIXELS",50)
    with pytest.raises(PhotoError): set_current_photo(sid,image)
