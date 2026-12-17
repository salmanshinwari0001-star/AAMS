"""Cross-platform best-effort file permission helpers and safe helpers."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute hex SHA-256 digest of a file without loading it all into RAM."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def restrict_file_permissions(path: Path) -> bool:
    """Restrict file access to the current OS user (best effort).

    - On POSIX: sets mode ``0o600``.
    - On Windows: uses ``icacls`` to remove inherited permissions and grant the
      current user full control only. Failures are non-fatal (returns False).
    """
    target = Path(path)
    if not target.exists():
        return False
    if os.name == "nt":
        user = os.environ.get("USERNAME", "").strip()
        if not user:
            return False
        domain = os.environ.get("USERDOMAIN", "").strip()
        principal = f"{domain}\\{user}" if domain else user
        try:
            proc = subprocess.run(
                [
                    "icacls", str(target),
                    "/inheritance:r",
                    "/grant:r", f"{principal}:(F)",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.chmod(target, 0o600)
        return True
    except OSError:
        return False


def restrict_dir_permissions(path: Path) -> bool:
    """Restrict directory access to the current OS user (best effort)."""
    target = Path(path)
    if not target.exists():
        return False
    if os.name == "nt":
        user = os.environ.get("USERNAME", "").strip()
        if not user:
            return False
        domain = os.environ.get("USERDOMAIN", "").strip()
        principal = f"{domain}\\{user}" if domain else user
        try:
            proc = subprocess.run(
                [
                    "icacls", str(target),
                    "/inheritance:r",
                    "/grant:r", f"{principal}:(OI)(CI)(F)",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.chmod(target, 0o700)
        return True
    except OSError:
        return False
