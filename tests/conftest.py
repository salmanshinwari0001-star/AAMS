import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.academic_models
import app.fee_models
import app.finance_models
import app.models  # noqa: F401
from app import (
    student_service,
)
from app.database import _TRIGGERS, Base, install_financial_guards


@pytest.fixture(autouse=True)
def isolated_database(monkeypatch):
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
        course_service,
        database,
        fee_assignment_service,
        fee_service,
        finance_service,
        payroll_service,
        photo_service,
        student_relations,
        teacher_reports,
        teacher_service,
    )
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(administrator_service, "SessionLocal", factory)
    monkeypatch.setattr(photo_service,"SessionLocal",factory)
    monkeypatch.setattr(student_relations,"SessionLocal",factory)
    monkeypatch.setattr(fee_service,"SessionLocal",factory)
    monkeypatch.setattr(finance_service,"SessionLocal",factory)
    monkeypatch.setattr(fee_assignment_service,"SessionLocal",factory)
    monkeypatch.setattr(course_service,"SessionLocal",factory)
    monkeypatch.setattr(teacher_service,"SessionLocal",factory)
    monkeypatch.setattr(payroll_service,"SessionLocal",factory)
    monkeypatch.setattr(teacher_reports,"SessionLocal",factory)
    yield
    engine.dispose()
