"""生态探针编排器：按顺序执行可用探针并汇总证据。

用法：
  python eco/run_probes.py [--only key1,key2] [--include-blocked]

每个探针独立进程，失败不阻断其它探针；证据写入 artifacts/ecosystem/。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import ECO, OUT, REPO, summary, tail  # noqa: E402

PY = sys.executable
VENVS = REPO / "agent-arena" / "_eco" / "venvs"
NODE = ECO / "node"


def _py(venv: str) -> str:
    if not venv:
        return PY
    if sys.platform.startswith("win"):
        return str(VENVS / venv / "Scripts" / "python.exe")
    return str(VENVS / venv / "bin" / "python")


PROBES = [
    # key, 依赖环境, 命令
    ("mcp_adapter", "mcp_adapter", [ECO / "mcp_adapter_probe.py"]),
    ("agent_server", "agent_server", [ECO / "agent_server_probe.py"]),
    ("langgraph_studio", "studio", [ECO / "studio_probe.py"]),
    ("skills_marketplace", "", [ECO / "skills_probe.py"]),
    ("deepagents_quickstarts", "", [ECO / "quickstart_probe.py"]),
    ("automation", "", [ECO / "automation_probe.py"]),
    ("benchmarks", "", [ECO / "mini_bench.py"]),
    ("runtime_api", "", [ECO / "runtime_api_probe.py"]),
    ("dcode", "", [ECO / "dcode_probe.py"]),
    ("pi_ai", "", ["node", str(NODE / "pi_ai_probe.mjs")]),
    ("pi_agent_core", "", ["node", str(NODE / "pi_agent_core_probe.mjs")]),
    ("pi_tui", "", ["node", str(NODE / "pi_tui_probe.mjs")]),
    ("pi_web_ui", "", ["node", str(NODE / "pi_web_ui_probe.mjs")]),
    ("pi_mcp_extension", "", ["node", str(NODE / "pi_mcp_extension_probe.mjs")]),
    ("pi_mcp", "", ["node", str(NODE / "pi_mcp_native_probe.mjs")]),
    ("pi_skills", "", ["node", str(NODE / "pi_skills_native_probe.mjs")]),
    ("herbertgao_ext", "", ["node", str(NODE / "herbertgao_probe.mjs")]),
    ("deepagentsjs", "", ["node", str(NODE / "deepagentsjs_probe.mjs")]),
    ("pi_durable", "", ["node", str(NODE / "pi_durable_probe.mjs")]),
    ("pi_codes", "", [ECO / "rust_probe" / ("run_wsl.py" if sys.platform.startswith("win") else "run_probe.py")]),
    ("pi_agent_rust", "", [ECO / "rust_agent_probe" / "run_probe.py"]),
]


def run_probe(key: str, venv: str, argv: list) -> dict:
    started = time.time()
    if argv[0] == "node":
        cmd = [str(argv[0]), *map(str, argv[1:])]
        cwd = NODE
    else:
        cmd = [_py(venv), *map(str, argv)]
        cwd = REPO / "agent-arena"
    try:
        result = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1200,
        )
        output = tail((result.stdout or "") + (result.stderr or ""), 3000)
        return {"key": key, "exit": result.returncode, "duration_s": round(time.time() - started, 2), "output": output}
    except Exception as exc:  # noqa: BLE001
        return {"key": key, "exit": -1, "duration_s": round(time.time() - started, 2), "output": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    only = {item for item in args.only.split(",") if item}
    OUT.mkdir(parents=True, exist_ok=True)
    log = []
    for key, venv, argv in PROBES:
        if only and key not in only:
            continue
        if not Path(str(argv[-1] if argv[0] != "node" else argv[1])).exists():
            log.append({"key": key, "exit": 127, "output": "probe script missing"})
            continue
        row = run_probe(key, venv, argv)
        log.append(row)
        print(f"[{key}] exit={row['exit']} {row['duration_s']}s")
    data = summary()
    data["runs"] = log
    (OUT / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: data[k] for k in ("total", "pass", "partial", "blocked")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
