# ruff: noqa: UP017 -- timezone.utc retained for Python 3.10 compatibility.
"""Forward-only, additive SQLite schema migrations.

Never use metadata.create_all as an update mechanism for existing columns. Each
new schema change must be a numbered migration and tested against a DB copy.
"""
from datetime import datetime, timezone

from sqlalchemy import Engine, text

from app.database import Base

CURRENT_SCHEMA_VERSION = 14


def _migration_1_initial_metadata(connection) -> None:
    # Safe for fresh databases and additive for existing ones: existing tables
    # are not altered or dropped. Column changes require a later explicit migration.
    Base.metadata.create_all(connection)


def _migration_2_teacher_commission(connection) -> None:
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(teachers)")}
    if "commission_basis_points" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE teachers ADD COLUMN commission_basis_points INTEGER "
            "CHECK (commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000)"
        )


def _migration_3_fee_assignment_enrollment(connection) -> None:
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_fee_assignments)")}
    if "enrollment_id" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE student_fee_assignments ADD COLUMN enrollment_id INTEGER "
            "REFERENCES student_enrollments(enrollment_id) ON DELETE RESTRICT"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_fee_assignment_enrollment "
        "ON student_fee_assignments(enrollment_id)"
    )


def _migration_4_enrollment_fee_uniqueness(connection) -> None:
    connection.exec_driver_sql("DROP INDEX IF EXISTS uq_active_fee_assignment")
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_legacy_fee_assignment "
        "ON student_fee_assignments(student_id, academic_year_id) "
        "WHERE is_active=1 AND enrollment_id IS NULL"
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_active_enrollment_fee_assignment "
        "ON student_fee_assignments(enrollment_id, academic_year_id) "
        "WHERE is_active=1 AND enrollment_id IS NOT NULL"
    )


def _migration_5_program_course_offering(connection) -> None:
    new_tables = [
        Base.metadata.tables[name]
        for name in (
            "program_categories", "classrooms", "offering_schedules",
            "offering_teacher_assignments", "offering_fee_plans",
        )
    ]
    Base.metadata.create_all(connection, tables=new_tables)

    additions = {
        "programs": {
            "program_code": "VARCHAR(40)",
            "category_id": "INTEGER REFERENCES program_categories(category_id) ON DELETE RESTRICT",
        },
        "courses": {
            "duration_value": "INTEGER",
            "duration_unit": "VARCHAR(8)",
            "learning_objectives": "TEXT",
        },
        "class_offerings": {
            "section_name": "VARCHAR(100)",
            "batch_name": "VARCHAR(100)",
            "start_date": "VARCHAR(10)",
            "end_date": "VARCHAR(10)",
        },
        "student_enrollments": {
            "class_id": "INTEGER REFERENCES class_offerings(class_id) ON DELETE RESTRICT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
        for name, sql_type in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")

    connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_program_code ON programs(program_code) WHERE program_code IS NOT NULL")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_program_category ON programs(category_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_enrollments_class_id ON student_enrollments(class_id)")

    for code, name in (
        ("LANGUAGE", "Language"), ("WRITING", "Writing"), ("RELIGIOUS", "Religious Education"),
        ("COMPUTER", "Computer"), ("SKILLS", "Skills"),
    ):
        connection.execute(text(
            "INSERT OR IGNORE INTO program_categories(code,name,is_active) VALUES (:code,:name,1)"
        ), {"code": code, "name": name})
    seeds = (
        ("ENGLISH", "English Learning", "LANGUAGE"),
        ("ARABIC", "Arabic Learning", "LANGUAGE"),
        ("DICTATION", "Dictation / Spelling (املاء)", "WRITING"),
        ("COMPOSITION", "Composition (انشاء)", "WRITING"),
        ("RELIGIOUS", "Religious Education", "RELIGIOUS"),
        ("COMPUTER", "Computer Learning", "COMPUTER"),
        ("CALLIGRAPHY", "Calligraphy / Handwriting", "WRITING"),
        ("PUBLIC_SPEAKING", "Public Speaking", "SKILLS"),
    )
    for code, name, category_code in seeds:
        category_id = connection.execute(text("SELECT category_id FROM program_categories WHERE code=:code"), {"code": category_code}).scalar_one()
        existing_id = connection.execute(text("SELECT program_id FROM programs WHERE lower(trim(program_name))=lower(:name) ORDER BY program_id LIMIT 1"), {"name": name}).scalar_one_or_none()
        if existing_id is not None:
            connection.execute(text("UPDATE programs SET program_code=COALESCE(program_code,:code), category_id=COALESCE(category_id,:category) WHERE program_id=:id"), {"code": code, "category": category_id, "id": existing_id})
        else:
            connection.execute(text("INSERT INTO programs(program_code,category_id,program_name,is_active) VALUES (:code,:category,:name,1)"), {"code": code, "category": category_id, "name": name})
    connection.execute(text("UPDATE programs SET program_code='PRG-' || printf('%06d',program_id) WHERE program_code IS NULL OR trim(program_code)=''"))


def _migration_6_fee_plan_versions(connection) -> None:
    Base.metadata.create_all(connection, tables=[Base.metadata.tables["fee_plan_families"]])
    additions = {
        "fee_plans": {
            "family_id": "INTEGER REFERENCES fee_plan_families(family_id) ON DELETE RESTRICT",
            "version_no": "INTEGER NOT NULL DEFAULT 1",
            "effective_from": "DATE",
            "effective_to": "DATE",
            "approved_by": "VARCHAR(100)",
        },
        "student_fee_assignments": {
            "billing_start_date": "DATE",
            "billing_end_date": "DATE",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
        for name, sql_type in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
    plans = connection.execute(text("SELECT id,name,academic_year_id FROM fee_plans WHERE family_id IS NULL ORDER BY id")).all()
    for plan_id, name, year_id in plans:
        code = f"LEGACY-{plan_id:06d}"
        connection.execute(text("INSERT INTO fee_plan_families(family_code,family_name,is_active,created_at) VALUES (:code,:name,1,CURRENT_TIMESTAMP)"), {"code": code, "name": name})
        family_id = connection.execute(text("SELECT family_id FROM fee_plan_families WHERE family_code=:code"), {"code": code}).scalar_one()
        connection.execute(text("UPDATE fee_plans SET family_id=:family,version_no=1,effective_from=(SELECT start_date FROM academic_years WHERE id=:year),effective_to=(SELECT end_date FROM academic_years WHERE id=:year) WHERE id=:id"), {"family": family_id, "year": year_id, "id": plan_id})
    connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_plan_family_version ON fee_plans(family_id,version_no) WHERE family_id IS NOT NULL")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_fee_plan_effective_dates ON fee_plans(effective_from,effective_to)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_fee_assignment_billing_dates ON student_fee_assignments(billing_start_date,billing_end_date)")


def _migration_7_period_closing_controls(connection) -> None:
    """Add monthly closing generations, reopen history and correction ledger."""
    Base.metadata.create_all(connection, tables=[
        Base.metadata.tables[name]
        for name in ("financial_period_reopens", "financial_close_snapshots", "financial_corrections")
    ])
    additions = {
        "financial_periods": {
            "reopen_count": "INTEGER NOT NULL DEFAULT 0",
            "closed_at": "TEXT",
            "reopened_at": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
        for name, sql_type in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
    # Backfill existing close evidence into generation-1 snapshots and close timestamps.
    connection.exec_driver_sql(
        "UPDATE financial_periods SET closed_at = (SELECT c.closed_at FROM financial_closes c "
        "WHERE c.period_id = financial_periods.period_id) "
        "WHERE status = 'CLOSED' AND closed_at IS NULL "
        "AND EXISTS (SELECT 1 FROM financial_closes c WHERE c.period_id = financial_periods.period_id)"
    )
    legacy_closes = connection.execute(text(
        "SELECT c.period_id, c.admin_id, c.closed_at, c.fee_income_minor, c.refunds_minor, "
        "c.other_income_minor, c.expenses_minor, c.salary_minor, c.receivable_minor, c.payable_minor, "
        "c.cash_minor, c.bank_minor, c.profit_loss_minor, c.source_hash, c.notes "
        "FROM financial_closes c WHERE NOT EXISTS (SELECT 1 FROM financial_close_snapshots s "
        "WHERE s.period_id = c.period_id AND s.generation = 1)"
    )).all()
    for row in legacy_closes:
        connection.execute(text(
            "INSERT INTO financial_close_snapshots(period_id, generation, admin_id, closed_at, "
            "fee_income_minor, refunds_minor, other_income_minor, expenses_minor, salary_minor, "
            "receivable_minor, payable_minor, cash_minor, bank_minor, profit_loss_minor, source_hash, notes) "
            "VALUES (:period_id, 1, :admin_id, :closed_at, :fee_income_minor, :refunds_minor, "
            ":other_income_minor, :expenses_minor, :salary_minor, :receivable_minor, :payable_minor, "
            ":cash_minor, :bank_minor, :profit_loss_minor, :source_hash, :notes)"
        ), dict(row._mapping))


def _migration_8_app_settings(connection) -> None:
    """Add the key/value settings table used for saved language and theme."""
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS app_settings ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )


def _add_columns(connection, table: str, columns: dict[str, str]) -> None:
    """Add missing columns to an existing table without touching existing rows."""
    existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
    for name, sql_type in columns.items():
        if name not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


def _rebuild_teacher_salary_tables(connection) -> None:
    """Widen teacher_salaries/salary_payments CHECK constraints by a safe copy.

    SQLite cannot alter a CHECK constraint in place, so both tables are copied
    into new tables inside the same migration transaction. The new
    salary_payments table is created pointing at the new salary table name
    before the old tables are dropped, so foreign-key enforcement stays active
    for the whole migration (no PRAGMA foreign_keys toggle is required).
    Triggers are re-created afterwards by install_financial_guards().
    """
    connection.exec_driver_sql("DROP TABLE IF EXISTS teacher_salaries_new")
    connection.exec_driver_sql("DROP TABLE IF EXISTS salary_payments_new")
    salary_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(teacher_salaries)")}
    payment_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(salary_payments)")}
    salary_sql = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='teacher_salaries'"
    ).scalar()
    payment_sql = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='salary_payments'"
    ).scalar()
    if (salary_sql and "PARTIALLY_PAID" in salary_sql and "void_reason" in salary_sql
            and payment_sql and "void_reason" in payment_sql):
        # Already created with the current schema (fresh databases): nothing to copy.
        return

    connection.exec_driver_sql("""
        CREATE TABLE teacher_salaries_new (
            salary_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            period_id INTEGER NOT NULL,
            commission_basis_points INTEGER NOT NULL,
            gross_commission_minor INTEGER NOT NULL,
            fine_minor INTEGER NOT NULL,
            adjustment_minor INTEGER NOT NULL,
            net_salary_minor INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL,
            calculated_at VARCHAR NOT NULL,
            approved_by_admin_id INTEGER,
            approved_at VARCHAR,
            void_reason TEXT,
            voided_at VARCHAR,
            voided_by VARCHAR(120),
            PRIMARY KEY (salary_id),
            CONSTRAINT ck_salary_rate CHECK (commission_basis_points BETWEEN 0 AND 10000),
            CONSTRAINT ck_salary_amounts CHECK (gross_commission_minor >= 0 AND fine_minor >= 0 AND net_salary_minor >= 0),
            CONSTRAINT ck_salary_status CHECK (status IN ('DRAFT','APPROVED','PARTIALLY_PAID','PAID','VOID')),
            CONSTRAINT uq_salary_teacher_period UNIQUE (teacher_id, period_id),
            FOREIGN KEY(teacher_id) REFERENCES teachers (teacher_id) ON DELETE RESTRICT,
            FOREIGN KEY(period_id) REFERENCES financial_periods (period_id) ON DELETE RESTRICT,
            FOREIGN KEY(approved_by_admin_id) REFERENCES administrator_accounts (admin_id) ON DELETE RESTRICT
        )
    """)
    salary_copy_columns = sorted(salary_columns)
    connection.exec_driver_sql(
        f"INSERT INTO teacher_salaries_new ({', '.join(salary_copy_columns)}) "
        f"SELECT {', '.join(salary_copy_columns)} FROM teacher_salaries"
    )

    connection.exec_driver_sql("""
        CREATE TABLE salary_payments_new (
            salary_payment_id INTEGER NOT NULL,
            salary_id INTEGER NOT NULL,
            account_id INTEGER NOT NULL,
            receipt_no VARCHAR(40) NOT NULL,
            amount_minor INTEGER NOT NULL,
            paid_at VARCHAR NOT NULL,
            payment_method VARCHAR(20) NOT NULL,
            status VARCHAR(10) NOT NULL,
            created_at VARCHAR NOT NULL,
            void_reason TEXT,
            voided_at VARCHAR,
            voided_by VARCHAR(120),
            PRIMARY KEY (salary_payment_id),
            CONSTRAINT ck_salary_payment_amount CHECK (amount_minor > 0),
            CONSTRAINT ck_salary_payment_status CHECK (status IN ('CONFIRMED','VOID')),
            FOREIGN KEY(salary_id) REFERENCES teacher_salaries_new (salary_id) ON DELETE RESTRICT,
            FOREIGN KEY(account_id) REFERENCES financial_accounts (account_id) ON DELETE RESTRICT,
            UNIQUE (receipt_no)
        )
    """)
    payment_copy_columns = sorted(payment_columns)
    connection.exec_driver_sql(
        f"INSERT INTO salary_payments_new ({', '.join(payment_copy_columns)}) "
        f"SELECT {', '.join(payment_copy_columns)} FROM salary_payments"
    )
    connection.exec_driver_sql("DROP TABLE salary_payments")
    connection.exec_driver_sql("DROP TABLE teacher_salaries")
    connection.exec_driver_sql("ALTER TABLE teacher_salaries_new RENAME TO teacher_salaries")
    connection.exec_driver_sql("ALTER TABLE salary_payments_new RENAME TO salary_payments")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_salary_payment_salary ON salary_payments(salary_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_salary_period_status ON teacher_salaries(period_id, status)")


def _migration_9_teacher_management(connection) -> None:
    """Teacher management module: profiles, commission history, payroll detail.

    Additive for existing data: new columns are nullable, new tables are created
    from the ORM metadata, and the salary tables are copied into tables with the
    widened status CHECK so existing rows and foreign keys are preserved.
    """
    new_tables = [
        Base.metadata.tables[name]
        for name in (
            "teacher_commission_rates", "teacher_qualifications",
            "teacher_documents", "teacher_leaves",
        )
    ]
    Base.metadata.create_all(connection, tables=new_tables)

    _add_columns(connection, "teachers", {
        "gender": "VARCHAR(20)",
        "date_of_birth": "VARCHAR(10)",
        "email": "VARCHAR(254)",
        "national_id": "VARCHAR(40)",
        "province": "VARCHAR(100)",
        "district": "VARCHAR(100)",
        "education_level": "VARCHAR(100)",
        "employment_type": "VARCHAR(20)",
        "emergency_contact_name": "VARCHAR(120)",
        "emergency_contact_phone": "VARCHAR(40)",
        "notes": "TEXT",
    })
    _add_columns(connection, "offering_teacher_assignments", {
        "commission_basis_points": "INTEGER CHECK (commission_basis_points IS NULL OR commission_basis_points BETWEEN 0 AND 10000)",
    })

    _rebuild_teacher_salary_tables(connection)
    Base.metadata.create_all(connection, tables=[
        Base.metadata.tables[name]
        for name in ("teacher_salary_lines", "teacher_salary_adjustments")
    ])
    # Backfill the effective-dated commission history from the legacy single
    # column so every teacher with a saved percentage has an explicit rate row.
    teachers = connection.execute(text(
        "SELECT teacher_id, commission_basis_points, joining_date, created_at FROM teachers "
        "WHERE commission_basis_points IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM teacher_commission_rates r WHERE r.teacher_id = teachers.teacher_id)"
    )).all()
    for teacher_id, basis_points, joining_date, created_at in teachers:
        effective_from = joining_date or (created_at or "")[:10] or "2000-01-01"
        connection.execute(text(
            "INSERT INTO teacher_commission_rates(teacher_id, commission_basis_points, "
            "effective_from, reason, created_at, created_by) "
            "VALUES (:teacher_id, :bps, :effective_from, :reason, :created_at, :created_by)"
        ), {
            "teacher_id": teacher_id, "bps": basis_points, "effective_from": effective_from,
            "reason": "Imported from the teacher profile", "created_at": created_at or effective_from,
            "created_by": "Migration 9",
        })


def _migration_10_student_leaves(connection) -> None:
    """Add student leave request table (mirrors teacher_leaves) without altering existing tables."""
    import app.academic_models  # noqa: F401

    Base.metadata.create_all(connection, tables=[Base.metadata.tables["student_leaves"]])


def _migration_11_security_and_backup_hardening(connection) -> None:
    """Add administrator session metadata, structured audit columns and backup_history."""
    import app.academic_models
    import app.models  # noqa: F401

    _add_columns(connection, "administrator_accounts", {
        "is_active": "INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))",
        "last_login_at": "TEXT",
        "session_timeout_minutes": "INTEGER NOT NULL DEFAULT 15 CHECK (session_timeout_minutes BETWEEN 1 AND 240)",
    })
    _add_columns(connection, "student_audit_logs", {
        "administrator_id": "INTEGER REFERENCES administrator_accounts(admin_id) ON DELETE RESTRICT",
        "action_type": "VARCHAR(80)",
        "entity_type": "VARCHAR(80)",
        "entity_id": "VARCHAR(64)",
        "description": "TEXT",
        "reason": "TEXT",
        "result": "VARCHAR(20)",
        "source_module": "VARCHAR(80)",
        "correlation_id": "VARCHAR(64)",
    })
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_audit_admin_date ON student_audit_logs(administrator_id, action_date)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_audit_action_type ON student_audit_logs(action_type)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_audit_entity ON student_audit_logs(entity_type, entity_id)"
    )
    Base.metadata.create_all(connection, tables=[Base.metadata.tables["backup_history"]])


def _migration_12_teacher_payroll_hardening(connection) -> None:
    """Add teacher photo/salary_type, salary refund_deduction_minor and legacy assignment FK."""
    _add_columns(connection, "teachers", {
        "photo_path": "TEXT",
        "salary_type": "VARCHAR(20) NOT NULL DEFAULT 'COMMISSION' CHECK (salary_type IN ('COMMISSION','FIXED','HYBRID'))",
    })
    _add_columns(connection, "teacher_salaries", {
        "refund_deduction_minor": "INTEGER NOT NULL DEFAULT 0 CHECK (refund_deduction_minor >= 0)",
    })
    _add_columns(connection, "teacher_salary_lines", {
        "legacy_assignment_id": "INTEGER REFERENCES teacher_assignments(assignment_id) ON DELETE RESTRICT",
    })
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_salary_lines_legacy_assignment "
        "ON teacher_salary_lines(legacy_assignment_id)"
    )


def _rebuild_financial_periods_table(connection) -> None:
    """Widen financial_periods.status CHECK to include APPROVED and add approval columns."""
    period_sql = connection.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='financial_periods'")
    ).scalar_one_or_none()
    if period_sql and "'APPROVED'" in period_sql and "approved_by_admin_id" in period_sql:
        return
    cols = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(financial_periods)")}
    # Preserve existing trigger definitions referencing financial_periods so they survive rebuild.
    saved_triggers = [
        row[0]
        for row in connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='financial_periods' AND sql IS NOT NULL")
        ).all()
    ]
    fk_was_on = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
    if fk_was_on:
        connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
    try:
        connection.exec_driver_sql("""
            CREATE TABLE financial_periods_new (
                period_id INTEGER NOT NULL,
                period_start VARCHAR(10) NOT NULL,
                period_end VARCHAR(10) NOT NULL,
                status VARCHAR(10) NOT NULL,
                approved_by_admin_id INTEGER,
                approved_at VARCHAR,
                reopen_count INTEGER DEFAULT 0 NOT NULL,
                closed_at VARCHAR,
                reopened_at VARCHAR,
                PRIMARY KEY (period_id),
                CONSTRAINT ck_financial_period_dates CHECK (period_end >= period_start),
                CONSTRAINT ck_financial_period_status CHECK (status IN ('OPEN','REVIEW','APPROVED','CLOSED')),
                CONSTRAINT ck_financial_period_reopen_count CHECK (reopen_count >= 0),
                CONSTRAINT uq_financial_period_dates UNIQUE (period_start, period_end),
                FOREIGN KEY(approved_by_admin_id) REFERENCES administrator_accounts (admin_id) ON DELETE RESTRICT
            )
        """)
        copy_cols = sorted(c for c in cols if c in {
            "period_id", "period_start", "period_end", "status",
            "reopen_count", "closed_at", "reopened_at",
            "approved_by_admin_id", "approved_at",
        })
        connection.exec_driver_sql(
            f"INSERT INTO financial_periods_new ({', '.join(copy_cols)}) "
            f"SELECT {', '.join(copy_cols)} FROM financial_periods"
        )
        connection.exec_driver_sql("DROP TABLE financial_periods")
        connection.exec_driver_sql("ALTER TABLE financial_periods_new RENAME TO financial_periods")
        for trig_sql in saved_triggers:
            connection.exec_driver_sql(trig_sql)
    finally:
        if fk_was_on:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")


def _rebuild_fee_adjustments_table(connection) -> None:
    """Widen fee_adjustments.adjustment_type CHECK to include SCHOLARSHIP."""
    adj_sql = connection.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='fee_adjustments'")
    ).scalar_one_or_none()
    if adj_sql and "'SCHOLARSHIP'" in adj_sql:
        return
    saved_triggers = [
        row[0]
        for row in connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='fee_adjustments' AND sql IS NOT NULL")
        ).all()
    ]
    connection.exec_driver_sql("""
        CREATE TABLE fee_adjustments_new (
            id INTEGER NOT NULL,
            student_fee_assignment_id INTEGER NOT NULL,
            monthly_fee_charge_id INTEGER,
            adjustment_type VARCHAR(20) NOT NULL,
            amount NUMERIC(12, 2) NOT NULL,
            reason TEXT NOT NULL,
            approved_by VARCHAR(80),
            created_at DATETIME NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT ck_adjustment_amount CHECK (amount >= 0 AND amount <= 9999999999.99),
            CONSTRAINT ck_adjustment_type CHECK (adjustment_type IN ('DISCOUNT','WAIVER','SCHOLARSHIP','CORRECTION')),
            FOREIGN KEY(student_fee_assignment_id) REFERENCES student_fee_assignments (id),
            FOREIGN KEY(monthly_fee_charge_id) REFERENCES monthly_fee_charges (id)
        )
    """)
    connection.exec_driver_sql(
        "INSERT INTO fee_adjustments_new (id, student_fee_assignment_id, monthly_fee_charge_id, "
        "adjustment_type, amount, reason, approved_by, created_at) "
        "SELECT id, student_fee_assignment_id, monthly_fee_charge_id, "
        "adjustment_type, amount, reason, approved_by, created_at FROM fee_adjustments"
    )
    connection.exec_driver_sql("DROP TABLE fee_adjustments")
    connection.exec_driver_sql("ALTER TABLE fee_adjustments_new RENAME TO fee_adjustments")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_adjustments_assignment ON fee_adjustments(student_fee_assignment_id)"
    )
    for trig_sql in saved_triggers:
        connection.exec_driver_sql(trig_sql)


def _migration_13_complete_fees_and_finance(connection) -> None:
    """Phase 3: payment account_id + ref uniqueness, SCHOLARSHIP adjustment type, APPROVED period status."""
    _add_columns(connection, "payments", {
        "account_id": "INTEGER REFERENCES financial_accounts(account_id) ON DELETE RESTRICT",
    })
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_method_reference "
        "ON payments(payment_method, reference_no) "
        "WHERE reference_no IS NOT NULL AND trim(reference_no) <> '' AND is_void = 0"
    )
    _rebuild_financial_periods_table(connection)
    _rebuild_fee_adjustments_table(connection)


def _rebuild_student_enrollments_table(connection) -> None:
    """Rebuild student_enrollments to widen status CHECK ('Transferred') and add academic_year/transfer cols."""
    cols = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_enrollments)")}
    if {"academic_year_id", "transferred_from_enrollment_id", "notes", "updated_at"} <= cols:
        sql = connection.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='student_enrollments'"
        )).scalar_one_or_none() or ""
        if "Transferred" in sql:
            return
    saved_triggers = [
        row[0] for row in connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='student_enrollments' AND sql IS NOT NULL"
        ).all()
    ]
    connection.exec_driver_sql("DROP TABLE IF EXISTS student_enrollments_new")
    connection.exec_driver_sql("""
        CREATE TABLE student_enrollments_new (
            enrollment_id INTEGER NOT NULL PRIMARY KEY,
            student_id INTEGER NOT NULL,
            program_id INTEGER NOT NULL,
            class_id INTEGER,
            academic_year_id INTEGER,
            transferred_from_enrollment_id INTEGER,
            start_date VARCHAR NOT NULL,
            end_date VARCHAR,
            enrollment_status VARCHAR NOT NULL DEFAULT 'Active',
            notes TEXT,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR,
            CONSTRAINT ck_enrollment_status CHECK (enrollment_status IN ('Active','Completed','Withdrawn','Transferred')),
            CONSTRAINT ck_enrollment_dates CHECK (end_date IS NULL OR end_date >= start_date),
            FOREIGN KEY(student_id) REFERENCES students (student_id),
            FOREIGN KEY(program_id) REFERENCES programs (program_id),
            FOREIGN KEY(class_id) REFERENCES class_offerings (class_id) ON DELETE RESTRICT,
            FOREIGN KEY(academic_year_id) REFERENCES academic_years (id) ON DELETE RESTRICT,
            FOREIGN KEY(transferred_from_enrollment_id) REFERENCES student_enrollments (enrollment_id) ON DELETE RESTRICT
        )
    """)
    connection.exec_driver_sql(
        "INSERT INTO student_enrollments_new "
        "(enrollment_id, student_id, program_id, class_id, start_date, end_date, enrollment_status, created_at) "
        "SELECT enrollment_id, student_id, program_id, class_id, start_date, end_date, enrollment_status, created_at "
        "FROM student_enrollments"
    )
    connection.exec_driver_sql("DROP TABLE student_enrollments")
    connection.exec_driver_sql("ALTER TABLE student_enrollments_new RENAME TO student_enrollments")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_enrollments_student ON student_enrollments(student_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_enrollments_program ON student_enrollments(program_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_enrollments_class ON student_enrollments(class_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_enrollments_academic_year ON student_enrollments(academic_year_id)")
    for trig_sql in saved_triggers:
        connection.exec_driver_sql(trig_sql)


def _rebuild_student_attendance_table(connection) -> None:
    """Rebuild student_attendance to allow EXCUSED status, source ('MANUAL'|'QR'), and correction metadata."""
    cols = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_attendance)")}
    if {"source", "recorded_by_admin_id", "recorded_by", "correction_reason", "updated_at"} <= cols:
        sql = connection.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='student_attendance'"
        )).scalar_one_or_none() or ""
        if "EXCUSED" in sql:
            return
    saved_triggers = [
        row[0] for row in connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='student_attendance' AND sql IS NOT NULL"
        ).all()
    ]
    connection.exec_driver_sql("DROP TABLE IF EXISTS student_attendance_new")
    connection.exec_driver_sql("""
        CREATE TABLE student_attendance_new (
            attendance_id INTEGER NOT NULL PRIMARY KEY,
            enrollment_id INTEGER NOT NULL,
            attendance_date VARCHAR(10) NOT NULL,
            status VARCHAR(24) NOT NULL,
            remarks TEXT,
            source VARCHAR(12) NOT NULL DEFAULT 'MANUAL',
            recorded_by_admin_id INTEGER,
            recorded_by VARCHAR(120),
            correction_reason TEXT,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR,
            CONSTRAINT ck_student_attendance_status CHECK (status IN ('PRESENT','ABSENT','LATE','EXCUSED','APPROVED_LEAVE','UNAPPROVED_ABSENCE')),
            CONSTRAINT ck_student_attendance_source CHECK (source IN ('MANUAL','QR')),
            CONSTRAINT uq_student_attendance_day UNIQUE (enrollment_id, attendance_date),
            FOREIGN KEY(enrollment_id) REFERENCES student_enrollments (enrollment_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
            FOREIGN KEY(recorded_by_admin_id) REFERENCES administrator_accounts (admin_id) ON DELETE RESTRICT
        )
    """)
    connection.exec_driver_sql(
        "INSERT INTO student_attendance_new "
        "(attendance_id, enrollment_id, attendance_date, status, remarks, source, created_at) "
        "SELECT attendance_id, enrollment_id, attendance_date, status, remarks, 'MANUAL', created_at "
        "FROM student_attendance"
    )
    connection.exec_driver_sql("DROP TABLE student_attendance")
    connection.exec_driver_sql("ALTER TABLE student_attendance_new RENAME TO student_attendance")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_student_attendance_date ON student_attendance(attendance_date)")
    for trig_sql in saved_triggers:
        connection.exec_driver_sql(trig_sql)


def _migration_14_academic_exams_certificates_qr(connection) -> None:
    """Phase 4: academic enrollment lifecycle, EXCUSED/QR attendance, exams, grading, certificates, QR tokens."""
    import app.exam_models  # noqa: F401

    _rebuild_student_enrollments_table(connection)
    _rebuild_student_attendance_table(connection)
    _add_columns(connection, "teacher_attendance", {
        "offering_id": "INTEGER REFERENCES class_offerings(class_id) ON DELETE RESTRICT",
        "recorded_by_admin_id": "INTEGER REFERENCES administrator_accounts(admin_id) ON DELETE RESTRICT",
        "recorded_by": "VARCHAR(120)",
        "correction_reason": "TEXT",
        "updated_at": "VARCHAR",
    })
    Base.metadata.create_all(connection)


MIGRATIONS = {
    1: _migration_1_initial_metadata,
    2: _migration_2_teacher_commission,
    3: _migration_3_fee_assignment_enrollment,
    4: _migration_4_enrollment_fee_uniqueness,
    5: _migration_5_program_course_offering,
    6: _migration_6_fee_plan_versions,
    7: _migration_7_period_closing_controls,
    8: _migration_8_app_settings,
    9: _migration_9_teacher_management,
    10: _migration_10_student_leaves,
    11: _migration_11_security_and_backup_hardening,
    12: _migration_12_teacher_payroll_hardening,
    13: _migration_13_complete_fees_and_finance,
    14: _migration_14_academic_exams_certificates_qr,
}


def upgrade_database(engine: Engine, target_version: int = CURRENT_SCHEMA_VERSION) -> int:
    # Register every model table before the initial schema migration, including
    # when callers use this migration API directly on a brand-new database.
    import app.academic_models
    import app.exam_models
    import app.fee_models
    import app.finance_models
    import app.models  # noqa: F401

    if target_version < 0 or target_version > CURRENT_SCHEMA_VERSION:
        raise ValueError("Unsupported schema migration target.")
    with engine.connect() as raw_conn:
        fk_was_on = raw_conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        # SQLite ignores PRAGMA foreign_keys=OFF inside an active transaction, so set it with autobegin committed.
        raw_conn.commit()
        if fk_was_on:
            raw_conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
            raw_conn.commit()
        try:
            with raw_conn.begin():
                raw_conn.execute(text(
                    "CREATE TABLE IF NOT EXISTS schema_migration_versions ("
                    "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
                ))
                current = raw_conn.execute(text(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migration_versions"
                )).scalar_one()
                if current > CURRENT_SCHEMA_VERSION:
                    raise RuntimeError("Database schema is newer than this application.")
                for version in range(current + 1, target_version + 1):
                    migration = MIGRATIONS.get(version)
                    if migration is None:
                        raise RuntimeError(f"Missing schema migration {version}.")
                    migration(raw_conn)
                    raw_conn.execute(
                        text("INSERT INTO schema_migration_versions(version, applied_at) VALUES (:v, :at)"),
                        {"v": version, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                    )
                return max(target_version, current)
        finally:
            if fk_was_on:
                raw_conn.exec_driver_sql("PRAGMA foreign_keys = ON")
