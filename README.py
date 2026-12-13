"""\
ADEEB MANAGEMENT SYSTEM (AMS)
============================

Offline-first Windows desktop application for the Student Management module.
Python 3.10.9 is the target. The application uses local SQLite storage,
SQLAlchemy 2.x, Pydantic 2.x, Pillow and a PySide6 desktop interface.
Student data stays on the local computer.

CURRENT FEATURES
----------------
* Nine normalized database entities with foreign keys, check constraints and
  partial unique indexes for one primary guardian and one current student photo.
* Student code generation (ADE-YYYY-NNNN), validated create/edit/search and
  soft deactivation; audit entries record student changes.
* Profile photo selection, validation, resize/orientation correction and local
  JPEG storage; historical photos remain recorded.
* Basic PySide6 student register and entry form.

RUN ON WINDOWS
--------------
1. Install Python 3.10.9.
2. Open a terminal in this folder and run:
       python -m venv .venv
       .venv\\Scripts\\activate
       python requirements.py
       python main.py
3. The local database is created at data/ams.db. Set AMS_DATA_DIR to select
   another local data folder. Back up the database and related files together.

TEST
----
Install pytest with `python -m pip install pytest`, then run `python -m pytest -q`.

SCOPE
-----
This is the initial Student CRUD/database foundation. Guardian and enrollment
workflows, backup/restore, voice capture/recognition, local AI extraction and
human approval, reports and Windows EXE packaging remain future work. AI must
not write to student records without human approval. Pashto voice recognition
must be evaluated with real speech before use.
"""
