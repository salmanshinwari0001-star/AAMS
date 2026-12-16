"""Build a Windows onedir application with PyInstaller.

Run from a Windows venv after: python requirements.py --build [--ai]
"""
import importlib.util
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
    ]
    if importlib.util.find_spec("smolagents") is not None:
        command += ["--collect-all", "smolagents"]
    if importlib.util.find_spec("pyttsx3") is not None:
        command += ["--hidden-import", "pyttsx3.drivers", "--hidden-import", "pyttsx3.drivers.sapi5"]
    command.append(str(ROOT / "main.py"))
    subprocess.check_call(command, cwd=ROOT)
    print(f"Build complete: {ROOT / 'dist' / 'AMS' / 'AMS.exe'}")


if __name__ == "__main__":
    main()
