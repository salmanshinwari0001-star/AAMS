"""Project dependencies and optional installer helper.

Run `python requirements.py` from the project folder to install runtime packages.
"""
import subprocess
import sys

PACKAGES = [
    "SQLAlchemy>=2.0,<3.0",
    "PySide6>=6.6,<7.0",
    "pydantic>=2.0,<3.0",
    "Pillow>=10.0,<12.0",
]

if __name__ == "__main__":
    subprocess.check_call([sys.executable, "-m", "pip", "install", *PACKAGES])
