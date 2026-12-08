"""容器隔离探针：在本机 Docker 或 WSL Docker 中执行隔离任务。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import write  # noqa: E402

KEY = "runtime_api"
DOCKER_WIN = Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")


def _local_docker() -> str | None:
    for candidate in (str(DOCKER_WIN), shutil.which("docker")):
        if candidate and Path(candidate).exists():
            try:
                result = subprocess.run([candidate, "info"], capture_output=True, text=True, timeout=20)
                if result.returncode == 0:
                    return candidate
            except Exception:  # noqa: BLE001
                pass
    return None


def _wsl_docker() -> bool:
    if os.name != "nt":
        return False
    try:
        result = subprocess.run(
            ["wsl", "-d", "Ubuntu", "-e", "bash", "-lc", "docker info >/dev/null 2>&1 && echo OK"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        return "OK" in (result.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def probe_local(docker: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        (ws / "input.txt").write_text("arena-runtime-input", encoding="utf-8")
        result = subprocess.run(
            [
                docker, "run", "--rm", "--network", "none",
                "-v", f"{ws}:/workspace", "-w", "/workspace",
                "python:3.13-slim",
                "python", "-c",
                "import pathlib; print('INPUT=' + pathlib.Path('input.txt').read_text()); print('SANDBOX_OK')",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        out = (result.stdout or "") + (result.stderr or "")
        return {
            "transport": "local-docker",
            "returncode": result.returncode,
            "output": out[-1200:],
            "ok": "SANDBOX_OK" in out and "arena-runtime-input" in out,
        }


def probe_wsl() -> dict:
    script = (
        "set -e; D=$(mktemp -d); echo arena-runtime-input > $D/input.txt; "
        "docker run --rm --network none -v $D:/workspace -w /workspace python:3.13-slim "
        "python -c \"import pathlib; print('INPUT=' + pathlib.Path('input.txt').read_text()); print('SANDBOX_OK')\"; "
        "rm -rf $D"
    )
    result = subprocess.run(
        ["wsl", "-d", "Ubuntu", "-e", "bash", "-lc", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    out = (result.stdout or "") + (result.stderr or "")
    return {
        "transport": "wsl-docker",
        "returncode": result.returncode,
        "output": out[-1200:],
        "ok": "SANDBOX_OK" in out and "arena-runtime-input" in out,
    }


def main() -> int:
    docker = _local_docker()
    try:
        if docker:
            data = probe_local(docker)
        elif _wsl_docker():
            data = probe_wsl()
        else:
            write(KEY, "blocked", error="本机与 WSL Docker 均不可用")
            return 1
        write(
            KEY,
            "pass" if data["ok"] else "blocked",
            capability="isolated-container-execution",
            network="none",
            **data,
        )
        return 0 if data["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
