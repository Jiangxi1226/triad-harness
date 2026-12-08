"""Mini benchmark：用 Arena 场景对 Deep Agents / OpenHands 做小规模任务评测。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco._mock import start_mock, stop_mock  # noqa: E402
from eco.common import free_port, write  # noqa: E402

KEY = "benchmarks"


def wait(session, timeout: float = 180) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if session.status in {"done", "error", "paused", "rejected"}:
            return session.status
        time.sleep(0.1)
    return session.status


def main() -> int:
    port = free_port()
    os.environ["MOCK_BASE"] = f"http://127.0.0.1:{port}/v1"
    server = start_mock(port)
    results = []
    try:
        import runtimes as RT
        from core import Session

        tasks = [
            ("main", "构建 todo CLI。[[scenario:main]]", ["app/todo.py", "notes/plan.md"]),
            ("append", "断点幂等测试。[[scenario:append]]", ["append.log"]),
        ]
        for runtime in ("deepagents", "openhands"):
            adapter = RT.build(runtime)
            for scenario, task, expected in tasks:
                ws = Path(__file__).resolve().parents[2] / "artifacts" / "ecosystem" / "bench_ws" / f"{runtime}-{scenario}"
                ws.mkdir(parents=True, exist_ok=True)
                for old in ws.rglob("*"):
                    if old.is_file():
                        old.unlink()
                session = Session(
                    id=f"bench-{runtime}-{scenario}-{int(time.time())}",
                    runtime=runtime,
                    scenario=scenario,
                    task=task,
                    workspace=str(ws),
                )
                started = time.time()
                adapter.start(session)
                status = wait(session)
                files = sorted(str(p.relative_to(ws)).replace("\\", "/") for p in ws.rglob("*") if p.is_file())
                missing = [name for name in expected if name not in files]
                content_ok = True
                if scenario == "append":
                    log = ws / "append.log"
                    content_ok = log.exists() and [x for x in log.read_text(encoding="utf-8").splitlines() if x] == ["A", "B", "C"]
                passed = status == "done" and not missing and content_ok
                results.append(
                    {
                        "runtime": runtime,
                        "scenario": scenario,
                        "status": status,
                        "passed": passed,
                        "missing": missing,
                        "files": files,
                        "duration_s": round(time.time() - started, 2),
                    }
                )
        passed = sum(1 for row in results if row["passed"])
        write(
            KEY,
            "pass" if passed == len(results) else "partial",
            suite="arena-mini-bench",
            total=len(results),
            passed=passed,
            results=results,
        )
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0 if passed == len(results) else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        stop_mock(server)


if __name__ == "__main__":
    raise SystemExit(main())
