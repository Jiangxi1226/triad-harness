"""OpenHands Agent Server 探针：本地启动类型化服务并检查 OpenAPI。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import NO_PROXY, free_port, tail, wait_http, write  # noqa: E402

KEY = "agent_server"


def main() -> int:
    port = free_port()
    exe = Path(sys.executable).with_name("agent-server.exe")
    cmd = [str(exe)] if exe.exists() else [sys.executable, "-m", "openhands.agent_server"]
    cmd += ["--port", str(port)]
    env = os.environ.copy()
    env.update({"OPENHANDS_SUPPRESS_BANNER": "1", "NO_PROXY": NO_PROXY, "no_proxy": NO_PROXY})
    OUT_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "ecosystem"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    log_path = OUT_DIR / "agent_server.log"
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    try:
        if not wait_http(f"http://127.0.0.1:{port}/openapi.json", 90):
            output = tail(log_path.read_text(encoding="utf-8", errors="replace"))
            write(KEY, "blocked", error="Agent Server 未就绪", port=port, output=output)
            return 1
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=15) as resp:
            spec = __import__("json").loads(resp.read().decode("utf-8"))
        paths = sorted(spec.get("paths", {}))
        probes = {}
        for path in ("/health", "/v1/conversations", "/v1/app-conversations"):
            if path not in spec.get("paths", {}):
                continue
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:
                    probes[path] = resp.status
            except urllib.error.HTTPError as exc:  # noqa: PERF203
                probes[path] = exc.code
            except Exception as exc:  # noqa: BLE001
                probes[path] = f"{type(exc).__name__}"
        write(
            KEY,
            "pass",
            version=spec.get("info", {}).get("version", ""),
            port=port,
            path_count=len(paths),
            paths=paths[:40],
            probes=probes,
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}", port=port)
        return 1
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()
        log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
