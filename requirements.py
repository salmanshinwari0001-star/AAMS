"""Install runtime requirements; pass --build or --voice to add optional packages."""
import subprocess
import sys

RUNTIME_PACKAGES = [
    "SQLAlchemy>=2.0,<3.0",
    "PySide6>=6.6,<7.0",
    "pydantic>=2.0,<3.0",
    "Pillow>=10.0,<12.0",
]
BUILD_PACKAGES = ["PyInstaller>=6.0,<7.0"]
VOICE_PACKAGES = [
    "sounddevice>=0.5.1",
    "soundfile>=0.13.1",
    "faster-whisper>=1.1.0",
    "ollama>=0.4.7",
]

if __name__ == "__main__":
    options = set(sys.argv[1:])
    packages = RUNTIME_PACKAGES[:]
    if "--build" in options:
        packages += BUILD_PACKAGES
    if "--voice" in options:
        packages += VOICE_PACKAGES
    subprocess.check_call([sys.executable, "-m", "pip", "install", *packages])
