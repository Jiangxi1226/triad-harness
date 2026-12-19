"""三框架对比基准：同一任务、同一 API、同一模型出口，收集耗时、用量、工具调用与产物。

  python tools/benchmark.py --runtimes openhands --repeat 1

结果写 JSON + Markdown；同时把调研报告里的框架差异原样带进结果，避免统一 Harness 后看不出区别。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core", ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from api_client import ApiClientError, PlatformClient  # noqa: E402
from agentplatform.runtime_profiles import runtime_profiles  # noqa: E402

TERMINAL_OK = {"done"}


def _usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    usage = [event for event in events if event.get("kind") == "usage"]
    prompt = sum(int((event.get("data") or {}).get("prompt_tokens") or 0) for event in usage)
    completion = sum(int((event.get("data") or {}).get("completion_tokens") or 0) for event in usage)
    cost = sum(float((event.get("data") or {}).get("cost_usd") or 0) for event in usage)
    return {"llm_requests": len(usage), "prompt_tokens": prompt, "completion_tokens": completion,
            "total_tokens": prompt + completion, "cost_usd": round(cost, 6)}


def _run_one(client: PlatformClient, runtime: str, task: str, scenario: str, index: int,
             timeout: float, approve: bool, model_profile_id: str | None,
             harness_transport: str) -> dict[str, Any]:
    session = client.create_session(runtime, f"benchmark {runtime} #{index}")
    started = time.time()
    started_monotonic = time.monotonic()
    events: list[dict[str, Any]] = []
    error: str | None = None
    status = "error"
    try:
        run = client.create_run(session["id"], task, scenario, model_profile_id)
        status = client.wait(run["id"], on_event=events.append, timeout=timeout, auto_approve=approve)
        detail = client.get_run(run["id"])
    except (ApiClientError, TimeoutError, OSError) as exc:
        error = str(exc)
        run = {"id": None}
        detail = {"run": None, "artifacts": []}
    wall = time.monotonic() - started_monotonic
    usage = _usage(events)
    first_message = next((event for event in events if event.get("kind") == "message"), None)
    return {
        "runtime": runtime,
        "repeat": index,
        "status": status,
        "error": error or (detail.get("run") or {}).get("error"),
        "run_id": run.get("id"),
        "session_id": session["id"],
        "wall_seconds": round(wall, 3),
        "first_message_seconds": round(float(first_message["ts"]) - started, 3) if first_message else None,
        "event_count": len(events),
        "tool_calls": sum(1 for event in events if event.get("kind") == "tool_call"),
        "approvals": sum(1 for event in events if event.get("kind") == "interrupt"),
        "artifacts": len(detail.get("artifacts") or []),
        **usage,
        # OpenHands 经 MCP 网关调用 harness 工具
        "harness_transport": "mcp",
    }


def _summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for runtime in dict.fromkeys(run["runtime"] for run in runs):
        items = [run for run in runs if run["runtime"] == runtime]
        done = [run for run in items if run["status"] in TERMINAL_OK]
        result[runtime] = {
            "runs": len(items),
            "success": len(done),
            "success_rate": round(len(done) / len(items), 3) if items else 0,
            "mean_wall_seconds": round(statistics.fmean([run["wall_seconds"] for run in items]), 3) if items else None,
            "mean_total_tokens": round(statistics.fmean([run["total_tokens"] for run in items]), 1) if items else None,
            "mean_cost_usd": round(statistics.fmean([run["cost_usd"] for run in items]), 6) if items else None,
            "mean_tool_calls": round(statistics.fmean([run["tool_calls"] for run in items]), 2) if items else None,
            "mean_artifacts": round(statistics.fmean([run["artifacts"] for run in items]), 2) if items else None,
        }
    return result


def _markdown(data: dict[str, Any]) -> str:
    summary = data["summary"]
    profiles = (data.get("catalog") or {}).get("runtime_profiles", {}).get("runtimes", {})
    lines = [
        "# 三框架运行对比",
        "",
        f"- 生成时间：{data['generated_at']}",
        f"- 任务：{data['task']}",
        f"- 场景：{data['scenario']}",
        f"- 模型模式：{(data.get('catalog') or {}).get('llm_mode', '-')}",
        f"- 沙箱：{(data.get('catalog') or {}).get('sandbox', {}).get('backend', '-')}",
        f"- harness 传输层：{(data.get('catalog') or {}).get('harness', {}).get('tool_transport', 'natural')}",
        "",
        "## 指标",
        "",
        "| 运行时 | 次数 | 成功 | 平均耗时(s) | 平均 token | 平均费用(USD) | 平均工具调用 | 平均产物 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for runtime, item in summary.items():
        lines.append(
            f"| {runtime} | {item['runs']} | {item['success']}/{item['runs']} | {item['mean_wall_seconds']} | "
            f"{item['mean_total_tokens']} | {item['mean_cost_usd']} | {item['mean_tool_calls']} | {item['mean_artifacts']} |"
        )
    if profiles:
        lines += [
            "",
            "## 调研口径差异（保留项）",
            "",
            "| 维度 | " + " | ".join(profiles[key]["label"] for key in profiles) + " |",
            "|---|" + "---|" * len(profiles),
        ]
        rows = [
            ("定位", lambda p: p["positioning"]),
            ("编排", lambda p: p["orchestration"]),
            ("原生状态/恢复", lambda p: p["state_recovery"]["native"]),
            ("MCP", lambda p: ("原生" if p["mcp"]["native"] else "适配") + "：" + p["mcp"]["platform"]),
            ("沙箱", lambda p: " / ".join(p["sandbox"])),
            ("主要代价", lambda p: "；".join(p["costs"])),
            ("工具错误语义", lambda p: p["fault_behavior"].get("tool_error", "-")),
            ("LLM 5xx / 429", lambda p: p["fault_behavior"].get("llm_5xx_429", "-")),
            ("本地工作区隔离", lambda p: p["evidence"]["workspace_isolation"]),
            ("tool_call/result 配对", lambda p: p["evidence"]["tool_call_result_pairing"]),
            ("6 文件输入 token", lambda p: str(p["evidence"]["input_tokens_6_files"])),
        ]
        for label, getter in rows:
            lines.append("| " + label + " | " + " | ".join(getter(profiles[key]) for key in profiles) + " |")
        lines += ["", "来源：" + data["catalog"]["runtime_profiles"]["report"]]
    lines += ["", "## 说明", "",
              "- `harness_transport`：OpenHands 经 MCP 网关调用 harness 工具。",
              "- 本结果包含平台统一 Harness 带来的能力；框架原生差异见上表，不应混为同一项能力。"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="benchmark", description="三框架运行对比")
    parser.add_argument("--runtimes", default="openhands")
    parser.add_argument("--task", default="构建 todo CLI 演示项目")
    parser.add_argument("--scenario", default="main")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--model-profile-id", default=None)
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="admin@example.com")
    parser.add_argument("--password", default="88888888")
    parser.add_argument("--output", default="")
    args = parser.parse_args(argv)

    runtimes = [item.strip() for item in args.runtimes.split(",") if item.strip()]
    runs: list[dict[str, Any]] = []
    catalog: dict[str, Any] = {}
    with PlatformClient(args.api_url, args.email, args.password) as client:
        client.login()
        try:
            catalog = client.catalog()
        except Exception:  # noqa: BLE001 - 目录只用于记录差异，拿不到不影响跑任务
            catalog = {"runtime_profiles": runtime_profiles()}
        for runtime in runtimes:
            for index in range(1, max(1, args.repeat) + 1):
                print(f"[benchmark] {runtime} #{index}", flush=True)
                runs.append(_run_one(client, runtime, args.task, args.scenario, index,
                                     args.timeout, args.approve, args.model_profile_id,
                                     (catalog.get("harness") or {}).get("tool_transport", "natural")))

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": args.task,
        "scenario": args.scenario,
        "catalog": catalog,
        "runs": runs,
        "summary": _summarize(runs),
    }
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output = Path(args.output) if args.output else ROOT / "artifacts" / f"benchmark-{stamp}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown = output.with_suffix(".md")
    markdown.write_text(_markdown(data), encoding="utf-8")
    print(json.dumps({"json": str(output), "markdown": str(markdown), "summary": data["summary"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
