"""Local SQLite storage, invariants and schema creation."""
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
def _connection_pragmas(dbapi_connection, _record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()

class Base(DeclarativeBase):
    pass

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)

_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS trg_assignment_year_insert BEFORE INSERT ON student_fee_assignments
       WHEN (SELECT academic_year_id FROM fee_plans WHERE id=NEW.fee_plan_id) IS NULL
         OR (SELECT academic_year_id FROM fee_plans WHERE id=NEW.fee_plan_id) != NEW.academic_year_id
       BEGIN SELECT RAISE(ABORT, 'assignment academic year must match its fee plan'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_assignment_year_update BEFORE UPDATE OF fee_plan_id, academic_year_id ON student_fee_assignments
       WHEN (SELECT academic_year_id FROM fee_plans WHERE id=NEW.fee_plan_id) IS NULL
         OR (SELECT academic_year_id FROM fee_plans WHERE id=NEW.fee_plan_id) != NEW.academic_year_id
       BEGIN SELECT RAISE(ABORT, 'assignment academic year must match its fee plan'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_charge_consistency_insert BEFORE INSERT ON monthly_fee_charges
       WHEN NOT EXISTS (SELECT 1 FROM student_fee_assignments a JOIN fee_components c ON c.id=NEW.fee_component_id
         WHERE a.id=NEW.student_fee_assignment_id AND a.academic_year_id=NEW.academic_year_id AND a.fee_plan_id=c.fee_plan_id)
       BEGIN SELECT RAISE(ABORT, 'charge assignment, component and academic year must match'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_charge_consistency_update BEFORE UPDATE OF student_fee_assignment_id, fee_component_id, academic_year_id ON monthly_fee_charges
       WHEN NOT EXISTS (SELECT 1 FROM student_fee_assignments a JOIN fee_components c ON c.id=NEW.fee_component_id
         WHERE a.id=NEW.student_fee_assignment_id AND a.academic_year_id=NEW.academic_year_id AND a.fee_plan_id=c.fee_plan_id)
       BEGIN SELECT RAISE(ABORT, 'charge assignment, component and academic year must match'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_adjustment_charge_insert BEFORE INSERT ON fee_adjustments
       WHEN NEW.monthly_fee_charge_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM monthly_fee_charges c
         WHERE c.id=NEW.monthly_fee_charge_id AND c.student_fee_assignment_id=NEW.student_fee_assignment_id)
       BEGIN SELECT RAISE(ABORT, 'adjustment charge must belong to its assignment'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_payment_allocation_insert BEFORE INSERT ON payment_allocations
       WHEN NOT EXISTS (SELECT 1 FROM payments p JOIN monthly_fee_charges c ON c.id=NEW.monthly_fee_charge_id
         JOIN student_fee_assignments a ON a.id=c.student_fee_assignment_id
         WHERE p.id=NEW.payment_id AND p.student_id=a.student_id AND p.is_void=0)
         OR (SELECT COALESCE(SUM(allocated_amount),0) FROM payment_allocations WHERE payment_id=NEW.payment_id)+NEW.allocated_amount
              > (SELECT amount_received FROM payments WHERE id=NEW.payment_id)
         OR NEW.allocated_amount > (SELECT amount_due
              - COALESCE((SELECT SUM(amount) FROM fee_adjustments WHERE monthly_fee_charge_id=NEW.monthly_fee_charge_id),0)
              - COALESCE((SELECT SUM(pa.allocated_amount) FROM payment_allocations pa JOIN payments p ON p.id=pa.payment_id
                          WHERE pa.monthly_fee_charge_id=NEW.monthly_fee_charge_id AND p.is_void=0),0)
              FROM monthly_fee_charges WHERE id=NEW.monthly_fee_charge_id)
       BEGIN SELECT RAISE(ABORT, 'invalid or excessive payment allocation'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_adjustment_balance_insert BEFORE INSERT ON fee_adjustments
       WHEN NEW.monthly_fee_charge_id IS NOT NULL AND NEW.amount >
         (SELECT amount_due
          - COALESCE((SELECT SUM(amount) FROM fee_adjustments WHERE monthly_fee_charge_id=NEW.monthly_fee_charge_id),0)
          - COALESCE((SELECT SUM(pa.allocated_amount) FROM payment_allocations pa JOIN payments p ON p.id=pa.payment_id
                      WHERE pa.monthly_fee_charge_id=NEW.monthly_fee_charge_id AND p.is_void=0),0)
          FROM monthly_fee_charges WHERE id=NEW.monthly_fee_charge_id)
       BEGIN SELECT RAISE(ABORT, 'adjustment exceeds charge balance'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_payment_immutable BEFORE UPDATE OF receipt_no, student_id, paid_at, amount_received, payment_method, reference_no, received_by, notes ON payments
       BEGIN SELECT RAISE(ABORT, 'payment details are immutable; void and re-record instead'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_payment_no_unvoid BEFORE UPDATE OF is_void ON payments
       WHEN OLD.is_void=1 AND NEW.is_void=0
       BEGIN SELECT RAISE(ABORT, 'voided receipts cannot be reactivated'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_payment_no_delete BEFORE DELETE ON payments
       BEGIN SELECT RAISE(ABORT, 'payments cannot be deleted; void the receipt instead'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_allocation_no_update BEFORE UPDATE ON payment_allocations
       BEGIN SELECT RAISE(ABORT, 'payment allocations are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_allocation_no_delete BEFORE DELETE ON payment_allocations
       BEGIN SELECT RAISE(ABORT, 'payment allocations cannot be deleted; void the receipt instead'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_adjustment_no_update BEFORE UPDATE ON fee_adjustments
       BEGIN SELECT RAISE(ABORT, 'adjustments are immutable; add a correcting adjustment'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_adjustment_no_delete BEFORE DELETE ON fee_adjustments
       BEGIN SELECT RAISE(ABORT, 'adjustments cannot be deleted; add a correcting adjustment'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_charge_no_delete BEFORE DELETE ON monthly_fee_charges
       BEGIN SELECT RAISE(ABORT, 'fee charges cannot be deleted'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_charge_no_update BEFORE UPDATE ON monthly_fee_charges
       BEGIN SELECT RAISE(ABORT, 'fee charges are immutable; use an adjustment instead'); END""",
)

def initialize_database() -> None:
    # Import entire model modules so their tables register on Base.metadata.
    import app.fee_models as _fee_models  # noqa: F401
    import app.models as _student_models  # noqa: F401
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_primary_guardian ON student_guardians(student_id) WHERE is_primary = 1"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_current_photo ON student_photos(student_id) WHERE is_current = 1"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_name ON students(first_name, father_name)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_phone ON students(phone)"))
        for statement in _TRIGGERS:
            conn.exec_driver_sql(statement)
