"""Local SQLite storage and schema for the Student Management module."""
from __future__ import annotations
import os
from pathlib import Path
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, sessionmaker

ROOT = Path(__file__).resolve().parent.parent
if os.environ.get("AMS_DATA_DIR"):
    DATA_DIR = Path(os.environ["AMS_DATA_DIR"]).expanduser()
elif os.name == "nt":
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AdeebManagementSystem"
else:
    DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "ams.db"
engine = create_engine(URL.create("sqlite", database=str(DB_PATH)), future=True, connect_args={"timeout": 30})

@event.listens_for(engine, "connect")
def _foreign_keys_on(dbapi_connection, _record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()

class Base(DeclarativeBase):
    pass

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)

def initialize_database() -> None:
    from app.models import (Student, Guardian, StudentGuardian, StudentPhoto,
        Program, Enrollment, VoiceSession, AIExtraction, AuditLog)  # noqa: F401
    from app.fee_models import (AcademicYear, FeePlan, FeeComponent, StudentFeeAssignment,
        MonthlyFeeCharge, Payment, PaymentAllocation, FeeAdjustment)  # noqa: F401
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_primary_guardian ON student_guardians(student_id) WHERE is_primary = 1"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_current_photo ON student_photos(student_id) WHERE is_current = 1"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_name ON students(first_name, father_name)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_phone ON students(phone)"))
