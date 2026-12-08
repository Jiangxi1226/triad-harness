"""LangGraph Studio 探针：启动 langgraph dev，检查健康与 runs/wait 调用。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import ECO, NO_PROXY, http_json, tail, wait_http, write  # noqa: E402

KEY = "langgraph_studio"
STUDIO = ECO / "studio"


def _exe() -> Path:
    return Path(sys.executable).with_name("langgraph.exe")


def main() -> int:
    from eco.common import free_port

    port = free_port()
    cmd = [str(_exe()), "dev", "--config", "langgraph.json", "--port", str(port), "--no-browser", "--no-reload"]
    env = os.environ.copy()
    env.update({"NO_PROXY": NO_PROXY, "no_proxy": NO_PROXY, "LANGGRAPH_SKIP_BROWSER": "1"})
    log_path = STUDIO.parent.parent / "artifacts" / "ecosystem" / "langgraph_studio.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=str(STUDIO),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    try:
        if not wait_http(f"http://127.0.0.1:{port}/ok", 120):
            output = tail(log_path.read_text(encoding="utf-8", errors="replace"), 2000)
            write(KEY, "blocked", error="langgraph dev 未就绪", port=port, output=output)
            return 1
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=15) as resp:
            spec = json.loads(resp.read().decode("utf-8"))
        paths = sorted(spec.get("paths", {}))
        reply = ""
        for attempt in range(3):
            try:
                run = http_json(
                    f"http://127.0.0.1:{port}/runs/wait",
                    {"assistant_id": "arena_echo", "input": {"text": "hello"}},
                    timeout=90,
                )
                reply = json.dumps(run, ensure_ascii=False, default=str)[:1200]
                if "studio:hello" in reply:
                    break
            except Exception as exc:  # noqa: BLE001
                reply = f"{type(exc).__name__}: {exc}"
                time.sleep(2)
        ok = "studio:hello" in reply
        write(
            KEY,
            "pass" if ok else "partial",
            port=port,
            path_count=len(paths),
            paths=paths[:30],
            run_reply=reply,
        )
        return 0 if ok else 1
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
