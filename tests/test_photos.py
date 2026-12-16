from PIL import Image

from app import photo_service, student_service
from app.models import StudentPhoto


def test_photo_is_normalized_and_only_current(tmp_path, monkeypatch):
    student_id,_=student_service.save_student({"first_name":"Nadia","father_name":"Karim","admission_date":"2026-12-13"})
    source=tmp_path/"sample.png"
    Image.new("RGBA",(80,50),(200,20,20,255)).save(source)
    root=(tmp_path/"photos"/"students").resolve()
    monkeypatch.setattr(photo_service,"DATA_DIR",tmp_path)
    monkeypatch.setattr(photo_service,"PHOTO_ROOT",root)
    stored=photo_service.set_current_photo(student_id,source)
    assert stored.startswith("photos/students/")
    path=photo_service.current_photo_path(student_id)
    assert path and path.exists() and Image.open(path).format=="JPEG"
    photo_service.set_current_photo(student_id,source)
    with photo_service.SessionLocal() as db:
        photos=db.query(StudentPhoto).filter_by(student_id=student_id).all()
        assert len(photos)==2 and sum(p.is_current for p in photos)==1
    photo_service.clear_current_photo(student_id)
    assert photo_service.current_photo_path(student_id) is None
    with photo_service.SessionLocal() as db:
        assert db.query(StudentPhoto).filter_by(student_id=student_id).count()==2

def test_reject_non_image(tmp_path):
    path=tmp_path/"bad.png"; path.write_text("not an image")
    try:
        photo_service.set_current_photo(1,path)
        assert False, "expected a validation error"
    except photo_service.PhotoError:
        pass
