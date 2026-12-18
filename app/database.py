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
ACTIVE_DB_POINTER_FILE = "active_database.json"


def resolve_db_path(data_dir: Path | None = None) -> Path:
    """Resolve the active SQLite database path inside ``data_dir``.

    Reads the explicit ``active_database.json`` pointer if present and valid;
    otherwise defaults to ``ams.db``. Path traversal and files outside
    ``data_dir`` are always rejected.
    """
    import json

    base = (data_dir or DATA_DIR).resolve()
    pointer = base / ACTIVE_DB_POINTER_FILE
    if pointer.is_file():
        try:
            payload = json.loads(pointer.read_text(encoding="utf-8"))
            name = payload.get("db_filename") if isinstance(payload, dict) else None
            if (
                isinstance(name, str)
                and name.endswith(".db")
                and "/" not in name
                and "\\" not in name
                and ".." not in name
                and Path(name).name == name
            ):
                candidate = (base / name).resolve()
                if base in candidate.parents:
                    return candidate
        except (OSError, ValueError, TypeError):
            pass
    return base / "ams.db"


def write_active_db_pointer(db_path: Path, data_dir: Path | None = None) -> Path:
    """Atomically record the active SQLite filename inside ``data_dir``."""
    import json

    base = (data_dir or DATA_DIR).resolve()
    resolved = Path(db_path).resolve()
    if base not in resolved.parents or resolved.suffix.lower() != ".db":
        raise ValueError("Active database file must be a .db file inside DATA_DIR.")
    base.mkdir(parents=True, exist_ok=True)
    pointer = base / ACTIVE_DB_POINTER_FILE
    temp = base / f".{ACTIVE_DB_POINTER_FILE}.tmp"
    temp.write_text(json.dumps({"db_filename": resolved.name}, indent=2), encoding="utf-8")
    os.replace(temp, pointer)
    return pointer


DB_PATH = resolve_db_path(DATA_DIR)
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
       WHEN NOT EXISTS (SELECT 1 FROM student_fee_assignments a
         JOIN fee_plans base_plan ON base_plan.id=a.fee_plan_id
         JOIN fee_components c ON c.id=NEW.fee_component_id
         JOIN fee_plans charge_plan ON charge_plan.id=c.fee_plan_id
         WHERE a.id=NEW.student_fee_assignment_id
           AND base_plan.family_id=charge_plan.family_id
           AND charge_plan.academic_year_id=NEW.academic_year_id)
       BEGIN SELECT RAISE(ABORT, 'charge assignment, component family and academic year must match'); END""",
    """CREATE TRIGGER IF NOT EXISTS trg_charge_consistency_update BEFORE UPDATE OF student_fee_assignment_id, fee_component_id, academic_year_id ON monthly_fee_charges
       WHEN NOT EXISTS (SELECT 1 FROM student_fee_assignments a
         JOIN fee_plans base_plan ON base_plan.id=a.fee_plan_id
         JOIN fee_components c ON c.id=NEW.fee_component_id
         JOIN fee_plans charge_plan ON charge_plan.id=c.fee_plan_id
         WHERE a.id=NEW.student_fee_assignment_id
           AND base_plan.family_id=charge_plan.family_id
           AND charge_plan.academic_year_id=NEW.academic_year_id)
       BEGIN SELECT RAISE(ABORT, 'charge assignment, component family and academic year must match'); END""",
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

def _closed_period_triggers(table: str, date_column: str) -> list[str]:
    """Protect rows whose *accounting* date falls inside a closed period.

    INSERT and DELETE are checked against NEW / OLD respectively; UPDATE checks
    both OLD and NEW so a row cannot be moved out of (or into) a closed period.
    The first ten ISO characters define the accounting day; SQLite's ``date()``
    would normalize timezone offsets to UTC and could shift a boundary date.
    Trigger definitions are recreated so installations upgrading from older
    date-source rules do not retain stale ``IF NOT EXISTS`` trigger bodies.
    """
    rules = []
    for operation in ("INSERT", "UPDATE", "DELETE"):
        if operation == "UPDATE":
            condition = (
                "EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED' "
                f"AND substr(OLD.{date_column}, 1, 10) BETWEEN p.period_start AND p.period_end)"
                " OR EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED' "
                f"AND substr(NEW.{date_column}, 1, 10) BETWEEN p.period_start AND p.period_end)"
            )
        else:
            ref = "OLD" if operation == "DELETE" else "NEW"
            condition = (
                "EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED' "
                f"AND substr({ref}.{date_column}, 1, 10) BETWEEN p.period_start AND p.period_end)"
            )
        rules.append(
            f"CREATE TRIGGER trg_lock_{table}_{operation.lower()} "
            f"BEFORE {operation} ON {table} WHEN {condition} "
            "BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END"
        )
    return rules


def _closed_related_period_triggers(
    table: str, relation_condition: str, trigger_prefix: str | None = None,
) -> list[str]:
    """Build period guards for rows whose accounting date belongs to a parent.

    ``relation_condition`` is an internal SQL template using ``{row}`` for OLD
    or NEW and must test whether the related accounting period is CLOSED.
    ``trigger_prefix`` permits a table to have both a direct-date guard and a
    separate parent-date guard.
    """
    prefix = trigger_prefix or table
    rules = []
    for operation in ("INSERT", "UPDATE", "DELETE"):
        if operation == "UPDATE":
            condition = (
                f"({relation_condition.format(row='OLD')}) OR "
                f"({relation_condition.format(row='NEW')})"
            )
        else:
            ref = "OLD" if operation == "DELETE" else "NEW"
            condition = relation_condition.format(row=ref)
        rules.append(
            f"CREATE TRIGGER trg_lock_{prefix}_{operation.lower()} "
            f"BEFORE {operation} ON {table} WHEN {condition} "
            "BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END"
        )
    return rules


def _install_refund_allocation_guards(connection) -> None:
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_refund_allocation_no_update")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_refund_allocation_no_delete")
    connection.exec_driver_sql("""CREATE TRIGGER trg_refund_allocation_no_update
        BEFORE UPDATE ON refund_allocations
        BEGIN SELECT RAISE(ABORT, 'refund allocations are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER trg_refund_allocation_no_delete
        BEFORE DELETE ON refund_allocations
        BEGIN SELECT RAISE(ABORT, 'refund allocations cannot be deleted'); END""")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_paid_refund_requires_paid_at_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_paid_refund_requires_paid_at_update")
    for operation in ("INSERT", "UPDATE"):
        connection.exec_driver_sql(f"""CREATE TRIGGER trg_paid_refund_requires_paid_at_{operation.lower()}
            BEFORE {operation} ON fee_refunds
            WHEN NEW.status='PAID' AND (NEW.paid_at IS NULL OR length(trim(NEW.paid_at))=0)
            BEGIN SELECT RAISE(ABORT, 'a paid refund requires an accounting date'); END""")


def _install_cash_movement_source_date_guards(connection) -> None:
    """Keep cash legs on the source transaction's real accounting date."""
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_cash_movement_source_date_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_cash_movement_source_date_update")
    for operation in ("INSERT", "UPDATE"):
        update_clause = "" if operation == "INSERT" else " OF source_type, source_id, occurred_at"
        connection.exec_driver_sql(f"""CREATE TRIGGER trg_cash_movement_source_date_{operation.lower()}
            BEFORE {operation}{update_clause} ON cash_movements
            WHEN (NEW.source_type='PAYMENT' AND NOT EXISTS (
                    SELECT 1 FROM payments s WHERE CAST(s.id AS TEXT)=NEW.source_id
                      AND substr(s.paid_at, 1, 10)=substr(NEW.occurred_at, 1, 10)))
              OR (NEW.source_type='REFUND' AND NOT EXISTS (
                    SELECT 1 FROM fee_refunds s WHERE CAST(s.refund_id AS TEXT)=NEW.source_id
                      AND s.status='PAID' AND substr(s.paid_at, 1, 10)=substr(NEW.occurred_at, 1, 10)))
              OR (NEW.source_type='OTHER_INCOME' AND NOT EXISTS (
                    SELECT 1 FROM other_income s WHERE CAST(s.income_id AS TEXT)=NEW.source_id
                      AND substr(s.received_at, 1, 10)=substr(NEW.occurred_at, 1, 10)))
              OR (NEW.source_type='SALARY_PAYMENT' AND NOT EXISTS (
                    SELECT 1 FROM salary_payments s WHERE CAST(s.salary_payment_id AS TEXT)=NEW.source_id
                      AND substr(s.paid_at, 1, 10)=substr(NEW.occurred_at, 1, 10)))
            BEGIN SELECT RAISE(ABORT, 'cash movement date must match its source transaction'); END""")


def install_financial_guards(connection) -> None:
    # These are standalone accounting dates. Created/approved timestamps remain
    # metadata except for fee adjustments, where creation is the posting event.
    for table, date_column in (
        ("payments", "paid_at"),
        ("monthly_fee_charges", "due_date"),
        ("fee_adjustments", "created_at"),
        ("fee_refunds", "paid_at"),
        ("expenses", "incurred_on"),
        ("cash_movements", "occurred_at"),
        ("other_income", "received_at"),
        ("salary_payments", "paid_at"),
    ):
        for operation in ("insert", "update", "delete"):
            connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS trg_lock_{table}_{operation}")
        for statement in _closed_period_triggers(table, date_column):
            connection.exec_driver_sql(statement)

    # Allocations inherit their posting date from the transaction they belong
    # to; salary records and details inherit the closed period of their salary.
    related_guards = (
        ("payment_allocations", "payment_allocations", """EXISTS (
            SELECT 1 FROM payments pay JOIN financial_periods p ON p.status='CLOSED'
              AND substr(pay.paid_at, 1, 10) BETWEEN p.period_start AND p.period_end
            WHERE pay.id={row}.payment_id)"""),
        ("fee_adjustments", "fee_adjustments_charge", """EXISTS (
            SELECT 1 FROM monthly_fee_charges c JOIN financial_periods p ON p.status='CLOSED'
              AND substr(c.due_date, 1, 10) BETWEEN p.period_start AND p.period_end
            WHERE c.id={row}.monthly_fee_charge_id)"""),
        ("teacher_salaries", "teacher_salaries", """EXISTS (
            SELECT 1 FROM financial_periods p WHERE p.period_id={row}.period_id
              AND p.status='CLOSED')"""),
        ("teacher_salary_lines", "teacher_salary_lines", """EXISTS (
            SELECT 1 FROM teacher_salaries s JOIN financial_periods p
              ON p.period_id=s.period_id AND p.status='CLOSED'
            WHERE s.salary_id={row}.salary_id)"""),
        ("teacher_salary_adjustments", "teacher_salary_adjustments", """EXISTS (
            SELECT 1 FROM teacher_salaries s JOIN financial_periods p
              ON p.period_id=s.period_id AND p.status='CLOSED'
            WHERE s.salary_id={row}.salary_id)"""),
        ("refund_allocations", "refund_allocations", """EXISTS (
            SELECT 1 FROM fee_refunds r JOIN financial_periods p ON p.status='CLOSED'
              AND substr(r.paid_at, 1, 10) BETWEEN p.period_start AND p.period_end
            WHERE r.refund_id={row}.refund_id)"""),
    )
    # Remove the legacy names before installing parent-date equivalents.
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_fee_adjustment_closed_period_insert")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_payment_allocation_closed_period_insert")
    for table, trigger_prefix, condition in related_guards:
        for operation in ("insert", "update", "delete"):
            connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS trg_lock_{trigger_prefix}_{operation}")
        for statement in _closed_related_period_triggers(table, condition, trigger_prefix):
            connection.exec_driver_sql(statement)

    # Financial-account opening balances are dated financial facts too. Metadata
    # edits remain possible, but creating/changing opening values in a closed
    # period is not.
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_lock_financial_account_opening_insert")
    connection.exec_driver_sql("""CREATE TRIGGER trg_lock_financial_account_opening_insert
        BEFORE INSERT ON financial_accounts
        WHEN EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                     AND substr(NEW.opening_date, 1, 10) BETWEEN p.period_start AND p.period_end)
        BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END""")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_lock_financial_account_opening_update")
    connection.exec_driver_sql("""CREATE TRIGGER trg_lock_financial_account_opening_update
        BEFORE UPDATE OF opening_balance_minor, opening_date, currency_code, account_type ON financial_accounts
        WHEN EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                     AND substr(OLD.opening_date, 1, 10) BETWEEN p.period_start AND p.period_end)
          OR EXISTS (SELECT 1 FROM financial_periods p WHERE p.status='CLOSED'
                     AND substr(NEW.opening_date, 1, 10) BETWEEN p.period_start AND p.period_end)
        BEGIN SELECT RAISE(ABORT, 'financial period is closed'); END""")

    _install_refund_allocation_guards(connection)
    _install_cash_movement_source_date_guards(connection)
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_financial_period_no_reopen")
    connection.exec_driver_sql("""CREATE TRIGGER trg_financial_period_no_reopen
        BEFORE UPDATE OF status ON financial_periods
        WHEN OLD.status='CLOSED' AND NEW.status!='CLOSED'
         AND NOT (NEW.status='OPEN' AND NEW.reopen_count=OLD.reopen_count+1
                  AND EXISTS (SELECT 1 FROM financial_period_reopens r
                              WHERE r.period_id=OLD.period_id AND r.generation=NEW.reopen_count))
        BEGIN SELECT RAISE(ABORT, 'closed financial period cannot be reopened without an authorized reopen record'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_reopen_insert
        BEFORE INSERT ON financial_period_reopens
        WHEN (SELECT status FROM financial_periods WHERE period_id=NEW.period_id) IS NOT 'CLOSED'
          OR NEW.generation != (SELECT reopen_count FROM financial_periods WHERE period_id=NEW.period_id) + 1
        BEGIN SELECT RAISE(ABORT, 'financial period reopen must advance a closed period generation'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_reopen_no_update
        BEFORE UPDATE ON financial_period_reopens
        BEGIN SELECT RAISE(ABORT, 'financial period reopen history is immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_reopen_no_delete
        BEFORE DELETE ON financial_period_reopens
        BEGIN SELECT RAISE(ABORT, 'financial period reopen history cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_reopen_count_guard
        BEFORE UPDATE OF reopen_count ON financial_periods
        WHEN NEW.reopen_count != OLD.reopen_count
         AND NOT (OLD.status='CLOSED' AND NEW.reopen_count=OLD.reopen_count+1
                  AND EXISTS (SELECT 1 FROM financial_period_reopens r
                              WHERE r.period_id=OLD.period_id AND r.generation=NEW.reopen_count))
        BEGIN SELECT RAISE(ABORT, 'period reopen generation requires an authorized reopen record'); END""")
    connection.exec_driver_sql("DROP TRIGGER IF EXISTS trg_financial_correction_insert")
    connection.exec_driver_sql("""CREATE TRIGGER trg_financial_correction_insert
        BEFORE INSERT ON financial_corrections
        WHEN NEW.admin_id IS NULL
          OR NOT EXISTS (SELECT 1 FROM administrator_accounts a WHERE a.admin_id=NEW.admin_id)
          OR (SELECT status FROM financial_periods WHERE period_id=NEW.closed_period_id) IS NOT 'CLOSED'
          OR NOT EXISTS (SELECT 1 FROM financial_periods p WHERE p.period_id=NEW.posting_period_id
                         AND p.status='OPEN' AND NEW.posted_on BETWEEN p.period_start AND p.period_end)
        BEGIN SELECT RAISE(ABORT, 'financial correction requires an authenticated administrator, a closed original period and an open posting period'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_correction_no_update
        BEFORE UPDATE ON financial_corrections
        BEGIN SELECT RAISE(ABORT, 'financial corrections are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_correction_no_delete
        BEFORE DELETE ON financial_corrections
        BEGIN SELECT RAISE(ABORT, 'financial corrections cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_close_snapshot_no_update
        BEFORE UPDATE ON financial_close_snapshots
        BEGIN SELECT RAISE(ABORT, 'financial close snapshots are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_close_snapshot_no_delete
        BEFORE DELETE ON financial_close_snapshots
        BEGIN SELECT RAISE(ABORT, 'financial close snapshots cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_no_edit_closed
        BEFORE UPDATE OF period_start, period_end ON financial_periods
        WHEN OLD.status='CLOSED'
        BEGIN SELECT RAISE(ABORT, 'closed financial period dates are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_period_no_delete_closed
        BEFORE DELETE ON financial_periods
        WHEN OLD.status='CLOSED'
        BEGIN SELECT RAISE(ABORT, 'closed financial periods cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_closed_account_opening_immutable
        BEFORE UPDATE OF opening_balance_minor, opening_date, currency_code, account_type ON financial_accounts
        WHEN EXISTS (SELECT 1 FROM financial_closes)
        BEGIN SELECT RAISE(ABORT, 'account opening values cannot change after a financial close'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_close_no_update
        BEFORE UPDATE ON financial_closes
        BEGIN SELECT RAISE(ABORT, 'financial close snapshots are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_financial_close_no_delete
        BEFORE DELETE ON financial_closes
        BEGIN SELECT RAISE(ABORT, 'financial close snapshots cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
        BEFORE UPDATE ON student_audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit history is append-only'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
        BEFORE DELETE ON student_audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit history cannot be deleted'); END""")
    install_teacher_payroll_guards(connection)


def install_teacher_payroll_guards(connection) -> None:
    """Database-level protection for teacher commission, salary and payments.

    Approved/paid salaries are never overwritten or deleted; status changes
    follow an explicit lifecycle; salary lines are an immutable snapshot;
    payment reversals keep the original row marked VOID; commission rate
    history is append-only (only the open-ended effective_to may be closed).
    """
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_no_overwrite
        BEFORE UPDATE ON teacher_salaries
        WHEN OLD.status <> 'DRAFT' AND (
            NEW.teacher_id <> OLD.teacher_id OR NEW.period_id <> OLD.period_id
            OR NEW.commission_basis_points <> OLD.commission_basis_points
            OR NEW.gross_commission_minor <> OLD.gross_commission_minor
            OR NEW.fine_minor <> OLD.fine_minor
            OR NEW.calculated_at <> OLD.calculated_at)
        BEGIN SELECT RAISE(ABORT, 'approved salary figures are immutable; use an adjustment'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_net_consistent
        BEFORE UPDATE ON teacher_salaries
        WHEN OLD.status <> 'DRAFT' AND (
            NEW.net_salary_minor <> MAX(0, NEW.gross_commission_minor - NEW.fine_minor + NEW.adjustment_minor)
            OR NEW.adjustment_minor <> COALESCE((SELECT SUM(amount_minor) FROM teacher_salary_adjustments
                WHERE salary_id = NEW.salary_id AND status = 'APPROVED'), 0))
        BEGIN SELECT RAISE(ABORT, 'salary net must equal gross minus fine plus approved adjustments'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_status_flow
        BEFORE UPDATE OF status ON teacher_salaries
        WHEN OLD.status <> NEW.status AND NOT (
             (OLD.status='DRAFT' AND NEW.status IN ('APPROVED','VOID'))
          OR (OLD.status='APPROVED' AND NEW.status IN ('PARTIALLY_PAID','PAID','VOID'))
          OR (OLD.status='PARTIALLY_PAID' AND NEW.status IN ('APPROVED','PAID','VOID'))
          OR (OLD.status='PAID' AND NEW.status IN ('APPROVED','PARTIALLY_PAID')))
        BEGIN SELECT RAISE(ABORT, 'invalid salary status transition'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_void_reason
        BEFORE UPDATE OF status ON teacher_salaries
        WHEN NEW.status = 'VOID' AND (NEW.void_reason IS NULL OR length(trim(NEW.void_reason)) = 0)
        BEGIN SELECT RAISE(ABORT, 'voiding a salary requires a documented reason'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_no_delete
        BEFORE DELETE ON teacher_salaries
        WHEN OLD.status <> 'DRAFT'
        BEGIN SELECT RAISE(ABORT, 'approved salaries cannot be deleted; void them with a reason'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_line_no_update
        BEFORE UPDATE ON teacher_salary_lines
        BEGIN SELECT RAISE(ABORT, 'salary commission lines are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_line_no_delete
        BEFORE DELETE ON teacher_salary_lines
        WHEN (SELECT status FROM teacher_salaries WHERE salary_id = OLD.salary_id) <> 'DRAFT'
        BEGIN SELECT RAISE(ABORT, 'approved salary lines are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_teacher_salary_line_no_insert
        BEFORE INSERT ON teacher_salary_lines
        WHEN (SELECT status FROM teacher_salaries WHERE salary_id = NEW.salary_id) IS NOT 'DRAFT'
        BEGIN SELECT RAISE(ABORT, 'salary lines can only be added to a draft salary'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_adjustment_no_delete
        BEFORE DELETE ON teacher_salary_adjustments
        BEGIN SELECT RAISE(ABORT, 'salary adjustments cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_adjustment_locked
        BEFORE UPDATE ON teacher_salary_adjustments
        WHEN OLD.status <> 'PENDING'
        BEGIN SELECT RAISE(ABORT, 'decided salary adjustments are immutable'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_payment_no_delete
        BEFORE DELETE ON salary_payments
        BEGIN SELECT RAISE(ABORT, 'salary payments cannot be deleted; reverse them instead'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_payment_no_unvoid
        BEFORE UPDATE OF status ON salary_payments
        WHEN OLD.status = 'VOID' AND NEW.status = 'CONFIRMED'
        BEGIN SELECT RAISE(ABORT, 'reversed salary payments cannot be reactivated'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_payment_figures_immutable
        BEFORE UPDATE ON salary_payments
        WHEN NEW.salary_id <> OLD.salary_id OR NEW.account_id <> OLD.account_id
            OR NEW.receipt_no <> OLD.receipt_no OR NEW.amount_minor <> OLD.amount_minor
            OR NEW.paid_at <> OLD.paid_at OR NEW.payment_method <> OLD.payment_method
        BEGIN SELECT RAISE(ABORT, 'salary payment details are immutable; reverse and re-pay instead'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_salary_payment_void_reason
        BEFORE UPDATE OF status ON salary_payments
        WHEN NEW.status = 'VOID' AND (NEW.void_reason IS NULL OR length(trim(NEW.void_reason)) = 0)
        BEGIN SELECT RAISE(ABORT, 'reversing a salary payment requires a documented reason'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_commission_rate_no_delete
        BEFORE DELETE ON teacher_commission_rates
        BEGIN SELECT RAISE(ABORT, 'commission rate history cannot be deleted'); END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS trg_commission_rate_no_rewrite
        BEFORE UPDATE ON teacher_commission_rates
        WHEN NEW.teacher_id <> OLD.teacher_id
            OR NEW.commission_basis_points <> OLD.commission_basis_points
            OR NEW.effective_from <> OLD.effective_from
            OR NEW.created_at <> OLD.created_at
            OR NEW.created_by <> OLD.created_by
            OR (OLD.effective_to IS NOT NULL AND NEW.effective_to IS NOT OLD.effective_to)
        BEGIN SELECT RAISE(ABORT, 'commission rate history is append-only'); END""")


def initialize_database() -> None:
    # Import model modules so their tables register before the additive migration runner.
    import app.academic_models as _academic_models  # noqa: F401
    import app.fee_models as _fee_models  # noqa: F401
    import app.finance_models as _finance_models  # noqa: F401
    import app.models as _student_models  # noqa: F401
    from app.migration_service import upgrade_database

    upgrade_database(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_primary_guardian ON student_guardians(student_id) WHERE is_primary = 1"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_current_photo ON student_photos(student_id) WHERE is_current = 1"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_name ON students(first_name, father_name)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_students_phone ON students(phone)"))
        conn.exec_driver_sql("DROP TRIGGER IF EXISTS trg_charge_consistency_insert")
        conn.exec_driver_sql("DROP TRIGGER IF EXISTS trg_charge_consistency_update")
        for statement in _TRIGGERS:
            conn.exec_driver_sql(statement)
        install_financial_guards(conn)
