"""生态探针公共工具：证据落盘、空闲端口、HTTP 等待与命令执行。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]  # agent-arena
REPO = ROOT.parent
ECO = ROOT / "eco"
NODE = ECO / "node"
OUT = Path(os.environ.get("ECO_OUT", str(REPO / "artifacts" / "ecosystem")))

NO_PROXY = "127.0.0.1,localhost"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_http(url: str, timeout: float = 30.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
    return False


def http_json(url: str, payload: dict | None = None, timeout: float = 15.0) -> Any:
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw) if raw else {}


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 180, env: dict | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged.update({"NO_PROXY": NO_PROXY, "no_proxy": NO_PROXY, "PYTHONIOENCODING": "utf-8"})
    if env:
        merged.update(env)
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=merged,
    )


def write(key: str, status: str, **data: Any) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    payload = {"key": key, "status": status, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **data}
    (OUT / f"{key}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def summary() -> dict:
    rows: list[dict] = []
    if OUT.exists():
        for path in sorted(OUT.glob("*.json")):
            if path.name == "summary.json":
                continue
            try:
                rows.append(json.loads(path.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                pass
    result = {
        "total": len(rows),
        "pass": sum(1 for row in rows if row.get("status") == "pass"),
        "partial": sum(1 for row in rows if row.get("status") == "partial"),
        "blocked": sum(1 for row in rows if row.get("status") == "blocked"),
        "probes": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def tail(text: str, limit: int = 1200) -> str:
    return text if len(text) <= limit else text[-limit:]
