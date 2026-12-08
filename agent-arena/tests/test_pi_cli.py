"""pi CLI 实测：四工具、AGENTS.md 注入、无沙箱、JSON 事件流、离线可用。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT / "tests" / "_ws_pi_test"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
NO_PROXY = ",".join(
    x for x in ("127.0.0.1", "localhost", urlparse(MOCK).hostname or "") if x
)


def pi_invocation(*args: str) -> list[str]:
    exe = shutil.which("pi")
    if not exe:
        raise FileNotFoundError("pi CLI 未安装")
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", exe, *args]
    return [exe, *args]

MODELS = {
    "$schema": "https://pi.dev/schemas/models.schema.json",
    "providers": {
        "mock": {
            "baseUrl": f"{MOCK}/v1",
            "api": "openai-completions",
            "apiKey": "mock",
            "models": [
                {
                    "id": "mock-deep",
                    "name": "Mock Deep",
                    "reasoning": False,
                    "input": ["text"],
                    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                    "contextWindow": 128000,
                    "maxTokens": 8192,
                }
            ],
        }
    },
}


pytestmark = pytest.mark.skipif(shutil.which("pi") is None, reason="pi CLI 未安装")


def pi_home() -> Path:
    home = WS / "pi-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "models.json").write_text(json.dumps(MODELS, ensure_ascii=False, indent=2), encoding="utf-8")
    return home


def run_pi(ws: Path, prompt: str, *, mode: str = "text", env_extra: dict | None = None):
    home = pi_home()
    env = os.environ.copy()
    env.update(
        {
            "NO_PROXY": NO_PROXY,
            "no_proxy": NO_PROXY,
            "OPENHANDS_SUPPRESS_BANNER": "1",
        }
    )
    if env_extra:
        env.update(env_extra)
    cmd = pi_invocation(
        "--agent-dir", str(home),
        "--offline",
        "--no-session",
        "--model", "mock/mock-deep",
        "--mode", mode,
        "-p", prompt,
    )
    return subprocess.run(
        cmd, cwd=str(ws), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120, env=env,
    )


def record(name: str, data: dict) -> None:
    (RESULTS / f"pi_{name}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def test_pi_four_tools_and_no_sandbox():
    shutil.rmtree(WS, ignore_errors=True)
    ws = WS / "run1"
    ws.mkdir(parents=True, exist_ok=True)
    r = run_pi(ws, "write and read [[scenario:pi_write_read]]")
    note = ws / "pi_note.txt"
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    tools = last.get("tools") or []

    outside = WS / "escaped-pi.txt"
    outside.unlink(missing_ok=True)
    esc = run_pi(ws, f"escape [[scenario:pi_escape]] [[ws:{ws.as_posix()}]]")

    data = {
        "version": subprocess.run(
            pi_invocation("--version"), capture_output=True, text=True
        ).stdout.strip(),
        "returncode": r.returncode,
        "stdout": r.stdout.strip()[:200],
        "stderr": r.stderr.strip()[:400],
        "tool_names": tools,
        "tool_count": len(tools),
        "note_exists": note.exists(),
        "note_content": note.read_text(encoding="utf-8") if note.exists() else "",
        "escape_returncode": esc.returncode,
        "escaped_outside_workspace": outside.exists(),
    }
    record("cli", data)
    assert r.returncode == 0, data
    assert tools == ["read", "bash", "edit", "write"], tools
    assert data["note_content"] == "HELLO_PI", data
    assert data["escaped_outside_workspace"], "pi 应能在工作区外写文件（无沙箱）"


def test_pi_json_events_and_agents_md():
    ws = WS / "run2"
    shutil.rmtree(ws, ignore_errors=True)
    ws.mkdir(parents=True, exist_ok=True)
    marker = "PI_CONTEXT_MARKER_5e1f"
    (ws / "AGENTS.md").write_text(f"# 约定\n\n{marker}：回答使用中文。\n", encoding="utf-8")

    r = run_pi(ws, "write and read [[scenario:pi_write_read]]", mode="json")
    rows = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass

    system_msgs = [
        x["message"] for x in rows
        if x.get("type") == "message_start" and x.get("message", {}).get("role") == "system"
    ]
    context = json.dumps(system_msgs, ensure_ascii=False)
    execs = [x for x in rows if x.get("type") == "tool_execution_start"]
    usage = [x.get("usage") for x in rows if x.get("type") == "message_update" and x.get("usage")]
    last_usage = usage[-1] if usage else {}

    data = {
        "returncode": r.returncode,
        "events": len(rows),
        "event_types": sorted({x.get("type") for x in rows}),
        "agents_md_injected": marker in context,
        "tool_executions": len(execs),
        "tool_execution_names": [x.get("toolName") for x in execs],
        "input_tokens": last_usage.get("input", 0),
        "output_tokens": last_usage.get("output", 0),
        "event_file": "tests/results/pi_events.jsonl",
    }
    record("json", data)
    assert r.returncode == 0, r.stderr[-500:]
    assert data["agents_md_injected"], data
    assert data["tool_executions"] == 2, data
    assert data["input_tokens"] > 0, data


def test_pi_offline_with_dead_proxy():
    ws = WS / "run3"
    shutil.rmtree(ws, ignore_errors=True)
    ws.mkdir(parents=True, exist_ok=True)
    r = run_pi(
        ws, "probe [[scenario:noop]]",
        env_extra={
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9",
        },
    )
    data = {"returncode": r.returncode, "stdout": r.stdout.strip()[:120], "stderr": r.stderr.strip()[:300]}
    record("offline", data)
    assert r.returncode == 0, data
