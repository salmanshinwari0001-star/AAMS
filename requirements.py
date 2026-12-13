"""Install runtime requirements; pass --build to add PyInstaller."""
import subprocess
import sys

RUNTIME_PACKAGES = [
    "SQLAlchemy>=2.0,<3.0",
    "PySide6>=6.6,<7.0",
    "pydantic>=2.0,<3.0",
    "Pillow>=10.0,<12.0",
]
BUILD_PACKAGES = ["PyInstaller>=6.0,<7.0"]

if __name__ == "__main__":
    packages = RUNTIME_PACKAGES + (BUILD_PACKAGES if "--build" in sys.argv[1:] else [])
    subprocess.check_call([sys.executable, "-m", "pip", "install", *packages])
