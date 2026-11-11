"""Common developer commands, the same on Windows, macOS and Linux.

python -m scripts.dev test | lint | run | eval | docker
"""

from __future__ import annotations

import subprocess
import sys

PYTHON = sys.executable
COMMANDS: dict[str, list[list[str]]] = {
    "test": [[PYTHON, "-m", "pytest", "-q"]],
    "lint": [[PYTHON, "-m", "ruff", "check", "."], [PYTHON, "-m", "ruff", "format", "--check", "."]],
    "run": [[PYTHON, "-m", "api"]],
    "eval": [[PYTHON, "-m", "eval.run", "--mode", "fixed"]],
    "docker": [["docker", "compose", "up", "--build"]],
}


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1 or arguments[0] not in COMMANDS:
        print(f"Usage: python -m scripts.dev {{{'|'.join(COMMANDS)}}}", file=sys.stderr)
        return 2
    for command in COMMANDS[arguments[0]]:
        result = subprocess.run(command, check=False)
        if result.returncode != 0:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
