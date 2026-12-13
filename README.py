"""\
ADEEB MANAGEMENT SYSTEM (AMS)
============================

Offline-first Windows student and fee management application. Target: Python
3.10.9. Core storage is SQLite; ORM is SQLAlchemy 2.x; GUI is PySide6.

INSTALL AND RUN
---------------
    python -m venv .venv
    .venv\\Scripts\\activate
    python requirements.py
    python main.py

The application stores its database under data/ams.db by default. Set
AMS_DATA_DIR to use a different local data folder. Student photos are normalized
and stored under data/photos/students. Keep the database and associated files
in the same backup/restore set. Never commit live student or payment records.

STUDENT MANAGEMENT AVAILABLE
----------------------------
* Student add, edit, search, soft-deactivate; generated ADE-YYYY-NNNN codes.
* Pydantic validation, audit log, photo choose/preview/local processing.
* Guardian records and student/guardian links, one primary guardian per student.
* Programs/plans and student enrollments with date/status validation.
* Local data backup/restore helper includes the SQLite DB, photos and audio.

FEE MANAGEMENT AVAILABLE
------------------------
* Academic years, fee plans and monthly/one-time fee components.
* Student fee-plan assignment, idempotent monthly charge generation, optional
  single-monthly-component override, payment allocation, receipt number, partial
  payments, approved charge-specific discount/waiver/correction, voided payment,
  calculated fee status and monthly ledger summaries.
* Fee window is opened from the Student register. Status is calculated from
  charges, discounts and non-void allocations rather than stored as mutable data.
* Fees use Decimal/Numeric storage. An unallocated part of a received payment is
  retained as a payment record but a credit/refund policy is not yet implemented.

TEST
----
    python -m pip install pytest
    python -m pytest -q

LIMITATIONS / NOT YET COMPLETE
------------------------------
The service and desktop coverage is still a first usable release, not a
production or institution-approved final system. Fee month names and the
calendar mapping are currently Gregorian month numbers (1–12); the institution
must configure/approve its ten-month calendar. Multi-component monthly
overrides are rejected to prevent applying a single override to every component.
Adjustments require a specific charge and approver name; user accounts and role
permissions are not implemented. Unallocated payment credits/refunds, fee
reports/export, receipt printing, schema migrations for existing databases,
full backup rollback hardening, voice recognition, local AI model integration,
AI human-review workflow, and Windows EXE packaging remain future work.
Pashto speech accuracy requires offline model selection and real-user tests.
Validate backups on a separate copy before relying on them for production data.
"""
