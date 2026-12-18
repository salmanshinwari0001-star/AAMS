import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.academic_models
import app.export_models
import app.fee_models
import app.finance_models
import app.messaging_models
import app.models
import app.results_models  # noqa: F401
from app import (
    student_service,
)
from app.database import _TRIGGERS, Base, install_financial_guards


@pytest.fixture(autouse=True)
def isolated_database(monkeypatch, tmp_path):
    engine=create_engine("sqlite:///:memory:")
    @event.listens_for(engine,"connect")
    def fk(conn,_): conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for statement in _TRIGGERS:
            connection.exec_driver_sql(statement)
        install_financial_guards(connection)
    factory=sessionmaker(bind=engine,expire_on_commit=False)
    monkeypatch.setattr(student_service,"SessionLocal",factory)
    from app import (
        administrator_service,
        attendance_policy_service,
        course_service,
        database,
        fee_assignment_service,
        fee_service,
        finance_service,
        payroll_service,
        photo_service,
        student_attendance_service,
        student_relations,
        teacher_reports,
        teacher_service,
        voice_service,
    )
    from app.ai import conversation_service
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(database, "DATA_DIR", tmp_path / "ams_data")
    monkeypatch.setattr(administrator_service, "SessionLocal", factory)
    monkeypatch.setattr(attendance_policy_service, "SessionLocal", factory)
    monkeypatch.setattr(photo_service,"SessionLocal",factory)
    monkeypatch.setattr(student_relations,"SessionLocal",factory)
    monkeypatch.setattr(student_attendance_service,"SessionLocal",factory)
    monkeypatch.setattr(fee_service,"SessionLocal",factory)
    monkeypatch.setattr(finance_service,"SessionLocal",factory)
    monkeypatch.setattr(fee_assignment_service,"SessionLocal",factory)
    monkeypatch.setattr(course_service,"SessionLocal",factory)
    monkeypatch.setattr(teacher_service,"SessionLocal",factory)
    monkeypatch.setattr(payroll_service,"SessionLocal",factory)
    monkeypatch.setattr(teacher_reports,"SessionLocal",factory)
    monkeypatch.setattr(voice_service,"SessionLocal",factory)
    monkeypatch.setattr(voice_service,"DATA_DIR",(tmp_path / "ams_data").resolve())
    monkeypatch.setattr(voice_service,"AUDIO_ROOT",(tmp_path / "ams_data" / "audio" / "sessions").resolve())
    conversation_service.set_ai_db_path(tmp_path / "ai_assistant.db")
    # Existing tests exercise privileged services directly; default them to a
    # signed-in session. Tests for the authentication gate call
    # auth_session.reset_session() to verify unauthenticated access is refused.
    from app import auth_session
    from app.administrator_service import AdministratorIdentity

    auth_session.session._identity = AdministratorIdentity(admin_id=1, username="test-session")
    yield
    auth_session.reset_session()
    conversation_service.set_ai_db_path(None)
    engine.dispose()
