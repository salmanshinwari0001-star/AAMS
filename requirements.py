"""Install runtime requirements; pass --ai, --build, --voice or --test to add optional packages."""
import subprocess
import sys

RUNTIME_PACKAGES = [
    "SQLAlchemy>=2.0,<3.0",
    "PySide6>=6.6,<7.0",
    "pydantic>=2.0,<3.0",
    "Pillow>=10.0,<12.0",
]
AI_PACKAGES = [
    "smolagents[openai]>=1.14,<2.0",
]
BUILD_PACKAGES = ["PyInstaller>=6.0,<7.0"]
TEST_PACKAGES = ["pytest>=8.0", "ruff>=0.6"]
VOICE_PACKAGES = [
    "sounddevice>=0.5.1",
    "soundfile>=0.13.1",
    "faster-whisper>=1.1.0",
    "ollama>=0.4.7",
    "pyttsx3>=2.90",
]

if __name__ == "__main__":
    options = set(sys.argv[1:])
    packages = RUNTIME_PACKAGES[:]
    if "--ai" in options:
        packages += AI_PACKAGES
    if "--build" in options:
        packages += BUILD_PACKAGES
    if "--voice" in options:
        packages += VOICE_PACKAGES
    if "--test" in options:
        packages += TEST_PACKAGES
    subprocess.check_call([sys.executable, "-m", "pip", "install", *packages])
