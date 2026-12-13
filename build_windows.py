"""Build a Windows onedir application with PyInstaller.

Run from a Windows venv after: python requirements.py --build
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def main():
    if sys.platform != "win32":
        raise SystemExit("Build this target on Windows; native Windows wheels and Qt plugins are required.")
    pyinstaller = shutil.which("pyinstaller")
    if not pyinstaller:
        raise SystemExit("PyInstaller is missing. Run: python requirements.py --build")
    command = [
        pyinstaller, "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "AMS", "--collect-all", "PySide6",
        "--collect-all", "sqlalchemy", "--hidden-import", "sqlalchemy.dialects.sqlite",
        str(ROOT / "main.py"),
    ]
    subprocess.check_call(command, cwd=ROOT)
    print(f"Build complete: {ROOT / 'dist' / 'AMS' / 'AMS.exe'}")

if __name__ == "__main__":
    main()
