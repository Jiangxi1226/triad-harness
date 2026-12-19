"""Local uvx shim for Agent Canvas.

Agent Canvas normally calls uvx to resolve and run openhands-agent-server and
openhands-automation. The released pin set (agent-server 1.64.1 + tools 1.64.1 +
browser-use) makes uv's first online resolution extremely slow, so setup.ps1
preinstalls the resolved lock into a venv and this shim routes uvx calls there.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

VENV = Path(__file__).resolve().parents[1] / "venv" / "Scripts"


def tools_dir() -> str | None:
    override = os.environ.get("AGENT_CANVAS_TOOLS")
    if override:
        return override
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "npm/node_modules/@openhands/agent-canvas/tools")
    npm = shutil.which("npm")
    if npm:
        result = subprocess.run([npm, "root", "-g"], capture_output=True, text=True)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if result.returncode == 0 and lines:
            candidates.append(Path(lines[-1]) / "@openhands/agent-canvas/tools")
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


SKIP_WITH_VALUE = {
    "--from",
    "--with",
    "--with-editable",
    "--python",
    "--index",
    "--index-url",
    "--extra-index-url",
    "--find-links",
    "--constraint",
}
SKIP_FLAGS = {"--reinstall", "--refresh", "--isolated", "--offline", "--no-cache"}


def main() -> int:
    args = sys.argv[1:]
    if args in (["--version"], ["-V"]):
        print("uvx 0.13.10 (local shim)")
        return 0

    index = 0
    while index < len(args):
        arg = args[index]
        if arg in SKIP_WITH_VALUE:
            index += 2
            continue
        if any(arg.startswith(option + "=") for option in SKIP_WITH_VALUE):
            index += 1
            continue
        if arg in SKIP_FLAGS:
            index += 1
            continue
        break

    command = args[index:]
    if not command:
        print("uvx shim: no command found", file=sys.stderr)
        return 2

    tool, rest = command[0], command[1:]
    if tool == "agent-server":
        full = [str(VENV / "agent-server.exe")]
        extra = tools_dir()
        if extra:
            full += ["--extra-python-path", extra]
        full += rest
    elif tool == "openhands.automation.app:app":
        full = [str(VENV / "uvicorn.exe"), "openhands.automation.app:app", *rest]
    elif tool == "uvicorn" and rest and rest[0] == "openhands.automation.app:app":
        full = [str(VENV / "uvicorn.exe"), *rest]
    else:
        print(f"uvx shim: unsupported command: {command}", file=sys.stderr)
        return 2

    return subprocess.run(full).returncode


if __name__ == "__main__":
    raise SystemExit(main())
