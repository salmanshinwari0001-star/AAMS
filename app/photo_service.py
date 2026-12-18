"""Validated student photo storage using Pillow; only relative managed paths enter SQLite."""
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select

from app.backup_service import assert_operations_allowed
from app.database import DATA_DIR, SessionLocal
from app.models import Student, StudentPhoto

PHOTO_ROOT = (DATA_DIR / "photos" / "students").resolve()
MAX_INPUT_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_DIMENSION = 1600
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

class PhotoError(ValueError):
    pass

def set_current_photo(student_id: int, source_path: str | Path) -> str:
    assert_operations_allowed()
    source = Path(source_path)
    if not source.is_file():
        raise PhotoError("Selected image file does not exist.")
    try:
        if source.stat().st_size > MAX_INPUT_BYTES:
            raise PhotoError("Image file is too large (maximum 12 MB).")
        with Image.open(source) as original:
            if original.width * original.height > MAX_PIXELS:
                raise PhotoError("Image dimensions are too large to process safely.")
            if original.format not in ALLOWED_FORMATS:
                raise PhotoError("Choose a JPEG, PNG, or WebP image.")
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise PhotoError("The selected file is not a readable image.") from exc

    PHOTO_ROOT.mkdir(parents=True, exist_ok=True)
    filename = f"student-{student_id}-{uuid4().hex}.jpg"
    destination = (PHOTO_ROOT / filename).resolve()
    if PHOTO_ROOT not in destination.parents:
        raise PhotoError("Invalid photo destination.")
    image.save(destination, format="JPEG", quality=88, optimize=True)
    relative = destination.relative_to(DATA_DIR.resolve()).as_posix()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        with SessionLocal.begin() as db:
            if db.get(Student, student_id) is None:
                raise PhotoError("Student not found.")
            db.execute(StudentPhoto.__table__.update().where(StudentPhoto.student_id == student_id).values(is_current=0))
            db.add(StudentPhoto(student_id=student_id, photo_path=relative, photo_type="Profile", is_current=1, uploaded_at=now))
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return relative

def current_photo_paths(student_ids: list[int]) -> dict[int, Path]:
    if not student_ids:
        return {}
    root = (DATA_DIR / "photos" / "students").resolve()
    result = {}
    with SessionLocal() as db:
        photos = db.scalars(select(StudentPhoto).where(
            StudentPhoto.student_id.in_(student_ids), StudentPhoto.is_current == 1
        )).all()
        for photo in photos:
            candidate = (DATA_DIR.resolve() / photo.photo_path).resolve()
            if root in candidate.parents and candidate.is_file():
                result[photo.student_id] = candidate
    return result

def current_photo_path(student_id: int) -> Path | None:
    return current_photo_paths([student_id]).get(student_id)

def clear_current_photo(student_id: int) -> None:
    """Keep the old file/history, but remove its current-profile designation."""
    from datetime import datetime

    from app.models import AuditLog
    with SessionLocal.begin() as db:
        student = db.get(Student, student_id)
        if student is None:
            raise PhotoError("Student not found.")
        db.execute(StudentPhoto.__table__.update().where(
            StudentPhoto.student_id == student_id, StudentPhoto.is_current == 1
        ).values(is_current=0))
        db.add(AuditLog(student_id=student_id, action="PHOTO_CLEAR", changed_fields="current_photo", action_date=datetime.now().astimezone().isoformat(timespec="seconds")))
