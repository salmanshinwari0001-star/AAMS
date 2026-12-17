"""Run a CI subprocess and mirror a short failure excerpt into a GitHub annotation."""
from __future__ import annotations

import subprocess
import sys
from collections import deque


def _escape_workflow_command(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main() -> int:
    command = sys.argv[1:]
    if not command:
        print("Usage: python ci_run_with_summary.py COMMAND [ARG ...]", file=sys.stderr)
        return 2

    tail: deque[str] = deque(maxlen=100)
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end="", flush=True)
        tail.append(line)
    return_code = process.wait()
    if return_code:
        excerpt = "".join(tail)[-10_000:]
        print(
            "::error title=CI subprocess failure::" + _escape_workflow_command(excerpt),
            flush=True,
        )
        return 128 - return_code if return_code < 0 else return_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
