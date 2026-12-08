"""pi runtime 冒烟：启动完整 arena，跑 pi 长任务与 MCP 场景。

CI 与本地都可运行；端口用 SMOKE_* 环境变量覆盖，避免冲突。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ARENA = ROOT / "agent-arena"
OUT = Path(os.environ.get("SMOKE_OUT", ROOT / "artifacts" / "pi-runtime"))
APP_PORT = os.environ.get("SMOKE_APP_PORT", "18987")
MOCK_PORT = os.environ.get("SMOKE_MOCK_PORT", "18999")
OFFICE_PORT = os.environ.get("SMOKE_OFFICE_PORT", "18901")
CORP_PORT = os.environ.get("SMOKE_CORP_PORT", "18903")
BASE = f"http://127.0.0.1:{APP_PORT}"


def wait_health(timeout: float = 90) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{BASE}/api/health", timeout=2)
            if r.status_code == 200 and r.json().get("ok"):
                return r.json()
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("arena health timeout")


def create(payload: dict) -> str:
    r = httpx.post(f"{BASE}/api/sessions", json=payload, timeout=30)
    r.raise_for_status()
    return r.json()["id"]


def wait_session(sid: str, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = httpx.get(f"{BASE}/api/sessions/{sid}/events", timeout=10).json()
        if last.get("status") in {"done", "error", "paused", "rejected", "interrupted"}:
            return last
        time.sleep(1)
    return last


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "MOCK_PORT": MOCK_PORT,
            "APP_PORT": APP_PORT,
            "OFFICE_MCP_PORT": OFFICE_PORT,
            "CORP_MCP_PORT": CORP_PORT,
        }
    )
    proc = subprocess.Popen(
        [sys.executable, "app.py"],
        cwd=str(ARENA),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    result: dict = {}
    try:
        result["health"] = wait_health()

        long_sid = create(
            {
                "runtime": "pi",
                "scenario": "long",
                "task": "连续产出 6 个文件",
                "mode": "mock",
                "mcp": False,
                "persist": False,
            }
        )
        long_ev = wait_session(long_sid)
        long_state = httpx.get(f"{BASE}/api/sessions/{long_sid}/state", timeout=10).json()
        result["long"] = {
            "sid": long_sid,
            "status": long_ev.get("status"),
            "events": len(long_ev.get("events") or []),
            "tool_calls": long_state.get("tool_calls"),
            "files": long_state.get("files") or [],
        }
        assert long_ev.get("status") == "done", result["long"]
        assert len(result["long"]["files"]) >= 6, result["long"]

        mcp_sid = create(
            {
                "runtime": "pi",
                "scenario": "mcp",
                "task": "通过企业 MCP 查询客户 C001",
                "mode": "mock",
                "mcp": True,
                "persist": False,
            }
        )
        mcp_ev = wait_session(mcp_sid)
        titles = [
            e.get("title") for e in (mcp_ev.get("events") or [])
            if e.get("kind") == "tool_call"
        ]
        result["mcp"] = {
            "sid": mcp_sid,
            "status": mcp_ev.get("status"),
            "events": len(mcp_ev.get("events") or []),
            "tool_calls": titles,
        }
        assert mcp_ev.get("status") == "done", result["mcp"]
        assert any((t or "").startswith("mcp__corp__") for t in titles), result["mcp"]

        result["status"] = "pass"
    except Exception as exc:  # noqa: BLE001
        result["status"] = "fail"
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        (OUT / "results.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
