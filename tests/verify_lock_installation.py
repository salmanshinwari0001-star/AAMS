"""Verify the installed environment matches the hash-locked requirement files (Prompt 5/6).

Usage:
    python tests/verify_lock_installation.py requirements/ai.lock requirements/dev.lock

Exits non-zero when a locked package is missing or its installed version differs.
Safe to run in CI right after ``pip install --require-hashes`` and ``pip check``.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def parse_lock(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "--hash")):
            continue
        if "==" not in line:
            raise SystemExit(f"{path}: unpinned requirement {line!r}")
        requirement = line.rstrip(" \\")
        marker = None
        if ";" in requirement:
            requirement, marker = (part.strip() for part in requirement.split(";", 1))
        package, version = requirement.split("==", 1)
        if marker:
            from packaging.markers import Marker

            if not Marker(marker).evaluate():
                continue  # environment marker does not apply to this interpreter/OS
        pins[_normalise(package)] = version.strip()
    return pins


def installed_versions() -> dict[str, str]:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "freeze", "--all"],
        capture_output=True, text=True, check=True,
    )
    versions: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "==" in line and " @ " not in line:
            package, version = line.split("==", 1)
            versions[_normalise(package)] = version.strip()
    return versions


def main(argv: list[str]) -> int:
    if not argv:
        print("Usage: python tests/verify_lock_installation.py <lock> [<lock> ...]")
        return 2
    installed = installed_versions()
    expected: dict[str, str] = {}
    for arg in argv:
        path = Path(arg)
        if not path.is_absolute():
            path = ROOT / arg
        expected.update(parse_lock(path))
    missing = sorted(p for p in expected if p not in installed)
    mismatched = sorted(
        (p, expected[p], installed[p]) for p in expected
        if p in installed and installed[p] != expected[p]
    )
    if missing:
        print("Locked packages missing from environment:", ", ".join(missing))
    for package, want, have in mismatched:
        print(f"Version mismatch: {package} locked {want}, installed {have}")
    if missing or mismatched:
        return 1
    print(f"Installed environment matches {len(expected)} locked packages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
