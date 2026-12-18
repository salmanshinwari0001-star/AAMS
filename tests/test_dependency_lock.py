"""Dependency pin/lock integrity (Prompt 5).

Verifies that:
* every top-level pin is exact (==),
* every lock file pins an exact version and ships sha256 hashes,
* the lock closure includes each top-level pin at the same version,
* the test/runtime closures are separated (dev vs prod),
* the supported interpreter is documented and the runtime guard rejects old Python.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS_DIR = ROOT / "requirements"


def _pins_from_txt(name: str) -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in (ROOT / name).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "-r ")):
            continue
        assert "==" in line, f"{name}: not an exact pin: {line!r}"
        assert not any(op in line for op in (">=", "<=", "~=", "!=")), f"{name}: range pin: {line!r}"
        package, version = line.split("==", 1)
        base = package.split("[", 1)[0].strip().lower().replace("_", "-")
        pins[base] = version.strip()
    return pins


def _lock_entries(path: Path) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    current = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("--hash="):
            assert current is not None, f"{path.name}: hash without a package"
            entries[current]["hashes"].append(line.rstrip(" \\").split("=", 1)[1])
            continue
        assert "==" in line, f"{path.name}: unpinned entry {line!r}"
        requirement = line.rstrip(" \\")
        marker = None
        if ";" in requirement:
            requirement, marker = (part.strip() for part in requirement.split(";", 1))
        package, version = requirement.split("==", 1)
        current = package.strip().lower().replace("_", "-")
        entries[current] = {"version": version.strip(), "marker": marker, "hashes": []}
    return entries


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt", "requirements-ai.txt",
                                  "requirements-build.txt", "requirements-voice.txt"])
def test_top_level_requirements_are_exactly_pinned(name):
    pins = _pins_from_txt(name)
    assert pins, f"{name} has no pins"
    for package, version in pins.items():
        assert re.fullmatch(r"[0-9]+(\.[0-9]+)*([a-zA-Z0-9.+-]*)?", version), f"{package}: bad version {version}"


@pytest.mark.parametrize("lock_name", ["runtime.lock", "dev.lock", "ai.lock", "build.lock",
                                       "voice.lock", "all.lock"])
def test_lock_files_pin_exact_versions_with_sha256_hashes(lock_name):
    path = REQUIREMENTS_DIR / lock_name
    assert path.is_file(), f"missing lock file {lock_name}"
    entries = _lock_entries(path)
    assert len(entries) >= 11, f"{lock_name} closure looks too small"
    for package, entry in entries.items():
        assert re.fullmatch(r"[0-9]+(\.[0-9]+)*([a-zA-Z0-9.+-]*)?", entry["version"]), package
        assert entry["hashes"], f"{lock_name}: {package} has no hash"
        assert all(h.startswith("sha256:") and len(h) == 71 for h in entry["hashes"]), package
        assert len(set(entry["hashes"])) == len(entry["hashes"]), f"{lock_name}: duplicate hashes for {package}"


def test_runtime_lock_matches_runtime_pins_and_includes_transitive_closure():
    pins = _pins_from_txt("requirements.txt")
    entries = _lock_entries(REQUIREMENTS_DIR / "runtime.lock")
    for package, version in pins.items():
        assert package in entries, f"runtime.lock is missing top-level pin {package}"
        assert entries[package]["version"] == version, f"{package} version drift"
    # The closure must be larger than the top-level pins (transitive deps locked too).
    assert len(entries) > len(pins)
    # Windows PySide6 support packages are part of the locked closure.
    for required in ("pyside6", "pyside6-essentials", "pyside6-addons", "pyside6-webengine",
                     "pyside6-pdf", "shiboken6", "sqlalchemy", "pydantic-core", "pillow"):
        assert required in entries, f"runtime.lock missing {required}"


def test_dev_lock_equals_runtime_plus_test_tools_and_is_separate_from_prod():
    runtime = _lock_entries(REQUIREMENTS_DIR / "runtime.lock")
    dev = _lock_entries(REQUIREMENTS_DIR / "dev.lock")
    assert set(runtime) <= set(dev), "dev lock must contain the runtime closure"
    assert {"pytest", "ruff"} <= set(dev) - set(runtime)
    # Test tools must never leak into the production runtime lock.
    assert not ({"pytest", "ruff"} & set(runtime))
    for package in runtime:
        assert runtime[package]["version"] == dev[package]["version"], f"drift for {package}"


def test_dev_lock_contains_the_exact_locked_versions_installed_by_ci():
    """CI installs requirements/dev.lock; its pins are the ones the suite runs with."""
    dev = _lock_entries(REQUIREMENTS_DIR / "dev.lock")
    for package, version in (("sqlalchemy", "2.1.10"), ("pyside6", "6.12.1"),
                             ("pydantic", "2.14.4"), ("pillow", "11.3.0"),
                             ("pytest", "9.2.0"), ("ruff", "0.17.8")):
        assert dev[package]["version"] == version


def test_ai_voice_build_locks_extend_runtime_with_optional_extras():
    runtime = _lock_entries(REQUIREMENTS_DIR / "runtime.lock")
    for lock_name, marker in (("ai.lock", "smolagents"), ("voice.lock", "faster-whisper"),
                              ("build.lock", "pyinstaller")):
        entries = _lock_entries(REQUIREMENTS_DIR / lock_name)
        assert set(runtime) <= set(entries), f"{lock_name} missing runtime closure"
        assert marker in entries, f"{lock_name} missing {marker}"
        for package in runtime:
            assert entries[package]["version"] == runtime[package]["version"], f"{lock_name}: drift {package}"


def test_supported_python_version_is_documented_and_guarded():
    text = (ROOT / "requirements.py").read_text(encoding="utf-8")
    assert "3.11.9" in text
    assert "REQUIRED_PYTHON = (3, 11)" in text
    # Every lock header documents the supported interpreter.
    for lock_name in ("runtime.lock", "dev.lock", "all.lock"):
        head = (REQUIREMENTS_DIR / lock_name).read_text(encoding="utf-8")[:400]
        assert "3.11.9" in head, f"{lock_name} header does not document the Python version"


def test_requirements_script_pins_exact_versions():
    text = (ROOT / "requirements.py").read_text(encoding="utf-8")
    for mismatch in (">=", "<=", "~="):
        # Header docstring/comment text may mention the lock command; pin lists must be exact.
        for block in ("RUNTIME_PACKAGES", "AI_PACKAGES", "BUILD_PACKAGES", "TEST_PACKAGES",
                      "VOICE_PACKAGES"):
            start = text.index(block)
            snippet = text[start:text.index("]", start)]
            assert mismatch not in snippet, f"{block} still uses a version range"
    for pin in ("SQLAlchemy==2.1.10", "PySide6==6.12.1", "pydantic==2.14.4", "pillow==11.3.0",
                "smolagents[openai]==1.26.1", "pyinstaller==6.22.3", "pytest==9.2.0", "ruff==0.17.8"):
        assert pin in text


def test_requirements_script_pins_are_identical_to_txt_files():
    """requirements.py and requirements*.txt must never drift apart."""
    import requirements as req

    def norm(pins):
        return {p.split("==")[0].lower().replace("_", "-"): p.split("==")[1] for p in pins}

    assert norm(req.RUNTIME_PACKAGES) == _pins_from_txt("requirements.txt")
    for script_pins, txt_name in ((req.AI_PACKAGES, "requirements-ai.txt"),
                                  (req.BUILD_PACKAGES, "requirements-build.txt"),
                                  (req.TEST_PACKAGES, "requirements-dev.txt"),
                                  (req.VOICE_PACKAGES, "requirements-voice.txt")):
        txt = _pins_from_txt(txt_name)
        for pin in script_pins:
            pkg, ver = pin.split("==", 1)
            base = pkg.split("[")[0].lower().replace("_", "-")
            assert txt.get(base) == ver, f"{txt_name}: {base} mismatch ({txt.get(base)} != {ver})"


def test_lock_files_cover_windows_only_conditional_dependencies():
    """Windows evaluates sys_platform/platform_system markers Linux never sees.

    Every lock must pin the Windows-only transitive dependencies behind a
    ``sys_platform == "win32"`` marker so ``--require-hashes`` installs succeed
    on both platforms from the same file.
    """
    expected = {
        "dev.lock": {"colorama"},
        "ai.lock": {"colorama"},
        "voice.lock": {"colorama", "comtypes", "pypiwin32", "pywin32"},
        "build.lock": {"pefile", "pywin32-ctypes"},
        "all.lock": {"colorama", "pefile", "pywin32-ctypes"},
    }
    win_marker = 'sys_platform == "win32"'
    for lock_name, packages in expected.items():
        entries = _lock_entries(REQUIREMENTS_DIR / lock_name)
        for package in packages:
            assert package in entries, f"{lock_name} is missing Windows-only dependency {package}"
            assert entries[package]["marker"] == win_marker, (
                f"{lock_name}: {package} must carry the win32 environment marker"
            )
            assert entries[package]["hashes"], f"{lock_name}: {package} has no hashes"
    # setuptools is required by pyinstaller on every platform (not Windows-only).
    for lock_name in ("build.lock", "all.lock"):
        assert _lock_entries(REQUIREMENTS_DIR / lock_name)["setuptools"]["marker"] is None
    # Runtime-only lock has no platform-conditional entries.
    runtime = _lock_entries(REQUIREMENTS_DIR / "runtime.lock")
    assert all(entry["marker"] is None for entry in runtime.values())


def test_python_version_guard_rejects_old_interpreters(monkeypatch):
    import sys

    import requirements as req

    monkeypatch.setattr(sys, "version_info", (3, 10, 9, "final", 0))
    with pytest.raises(SystemExit, match="3\\.11"):
        req.check_python_version()
    monkeypatch.setattr(sys, "version_info", (3, 11, 9, "final", 0))
    req.check_python_version()  # accepted
