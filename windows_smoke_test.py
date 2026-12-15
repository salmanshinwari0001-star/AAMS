"""Basic Windows-only import, SQLite schema and hidden-GUI smoke test."""
import sys


def main():
    if sys.platform != "win32":
        raise SystemExit("Run this smoke test on Windows 10/11 in the target Python environment.")
    from PySide6.QtWidgets import QApplication

    from app.database import engine, initialize_database
    from app.ui.main_window import MainWindow
    initialize_database()
    with engine.connect() as connection:
        result=connection.exec_driver_sql("PRAGMA integrity_check").scalar_one()
        if result != "ok": raise SystemExit(f"SQLite integrity check failed: {result}")
        tables={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        required={"students","student_guardians","student_enrollments","student_photos","academic_years","fee_plans","fee_components","student_fee_assignments","monthly_fee_charges","payments","payment_allocations","fee_adjustments","financial_periods","financial_close_snapshots","financial_period_reopens","financial_corrections","administrator_accounts","app_settings"}
        missing=required-tables
        if missing: raise SystemExit(f"Missing schema tables: {sorted(missing)}")
    app=QApplication([])
    window=MainWindow(); window.show(); app.processEvents(); window.close()
    print("Windows smoke test passed: imports, SQLite schema, integrity, and main window.")

if __name__ == "__main__":
    main()
