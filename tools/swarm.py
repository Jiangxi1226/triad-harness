"""上层编排的 Agent swarm：同一任务并行跑 N 路，收集每路状态与产物。

  python tools/swarm.py --task "构建 todo CLI 演示项目" --count 4 --runtime openhands

两家 SDK 都没有 swarm 原语；这里用平台 API + 线程池做上层并行，和调研报告的口径一致。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core", ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from api_client import ApiClientError, PlatformClient  # noqa: E402


def _run_one(index: int, args: argparse.Namespace) -> dict[str, Any]:
    try:
        with PlatformClient(args.api_url, args.email, args.password) as client:
            client.login()
            session = client.create_session(args.runtime, f"swarm {index}")
            run = client.create_run(session["id"], f"{args.task}\n\n[swarm {index}]",
                                    args.scenario, args.model_profile_id)
            status = client.wait(run["id"], timeout=args.timeout, auto_approve=args.approve)
            detail = client.get_run(run["id"])
            return {"index": index, "status": status, "run_id": run["id"], "session_id": session["id"],
                    "artifacts": len(detail.get("artifacts") or []),
                    "error": (detail.get("run") or {}).get("error")}
    except (ApiClientError, TimeoutError, OSError) as exc:
        return {"index": index, "status": "error", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="swarm", description="上层编排并行运行")
    parser.add_argument("--task", default="构建 todo CLI 演示项目")
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--runtime", default="openhands", choices=["openhands"])
    parser.add_argument("--scenario", default="main")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--model-profile-id", default=None)
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="admin@example.com")
    parser.add_argument("--password", default="88888888")
    args = parser.parse_args(argv)

    started = time.monotonic()
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.count)) as pool:
        futures = [pool.submit(_run_one, index, args) for index in range(1, max(1, args.count) + 1)]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda item: item["index"])
    summary = {
        "count": args.count,
        "done": sum(1 for item in results if item["status"] == "done"),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "artifacts": sum(int(item.get("artifacts") or 0) for item in results),
    }
    print(json.dumps({"runs": results, "summary": summary}, ensure_ascii=False, indent=2))
    return 0 if summary["done"] == args.count else 1


if __name__ == "__main__":
    sys.exit(main())
