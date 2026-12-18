"""Install runtime requirements; pass --ai, --build, --voice or --test to add optional packages.

Every top-level package is pinned to an exact version (matching ``requirements*.txt``)
and the full transitive closure with sha256 hashes lives in ``requirements/*.lock``.
Supported interpreter: CPython 3.11.9 (Windows 10/11 x64; also verified on Linux x64).
For reproducible, hash-verified installs use the lock files directly, e.g.:

    python -m pip install --require-hashes -r requirements/dev.lock
"""
import subprocess
import sys

REQUIRED_PYTHON = (3, 11)
SUPPORTED_PYTHON_TEXT = "3.11.9"

RUNTIME_PACKAGES = [
    "SQLAlchemy==2.1.10",
    "PySide6==6.12.1",
    "pydantic==2.14.4",
    "pillow==11.3.0",
]
AI_PACKAGES = [
    "smolagents[openai]==1.26.1",
]
BUILD_PACKAGES = ["pyinstaller==6.22.3"]
TEST_PACKAGES = ["pytest==9.2.0", "ruff==0.17.8"]
VOICE_PACKAGES = [
    "sounddevice==0.5.6",
    "soundfile==0.14.0",
    "faster-whisper==1.2.1",
    "ollama==0.6.5",
    "pyttsx3==2.99",
]


def check_python_version() -> None:
    if sys.version_info[:2] < REQUIRED_PYTHON:
        raise SystemExit(
            f"AAMS requires Python {SUPPORTED_PYTHON_TEXT} (3.11+); "
            f"this interpreter is {sys.version.split()[0]}. "
            "Pinned SQLAlchemy 2.1 and its closure require Python 3.11 or newer."
        )


if __name__ == "__main__":
    check_python_version()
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
