import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import (
    student_service,
)
from app.database import _TRIGGERS, Base


@pytest.fixture(autouse=True)
def isolated_database(monkeypatch):
    engine=create_engine("sqlite:///:memory:")
    @event.listens_for(engine,"connect")
    def fk(conn,_): conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for statement in _TRIGGERS:
            connection.exec_driver_sql(statement)
    factory=sessionmaker(bind=engine,expire_on_commit=False)
    monkeypatch.setattr(student_service,"SessionLocal",factory)
    from app import fee_service, photo_service, student_relations
    monkeypatch.setattr(photo_service,"SessionLocal",factory)
    monkeypatch.setattr(student_relations,"SessionLocal",factory)
    monkeypatch.setattr(fee_service,"SessionLocal",factory)
    yield
    engine.dispose()
