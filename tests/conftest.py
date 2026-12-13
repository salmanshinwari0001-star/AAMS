import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app import student_service
from app import fee_models  # register fee tables in the shared test schema

@pytest.fixture(autouse=True)
def isolated_database(monkeypatch):
    engine=create_engine("sqlite:///:memory:")
    @event.listens_for(engine,"connect")
    def fk(conn,_): conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    factory=sessionmaker(bind=engine,expire_on_commit=False)
    monkeypatch.setattr(student_service,"SessionLocal",factory)
    from app import photo_service, student_relations, fee_service
    monkeypatch.setattr(photo_service,"SessionLocal",factory)
    monkeypatch.setattr(student_relations,"SessionLocal",factory)
    monkeypatch.setattr(fee_service,"SessionLocal",factory)
    yield
    engine.dispose()
