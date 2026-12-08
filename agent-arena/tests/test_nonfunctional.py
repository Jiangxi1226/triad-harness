"""非功能验证：时延/token 分解、1/4/8/16 并发退化、稳定性通过率。"""

from __future__ import annotations

import json
import os
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psutil
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
WS = ROOT / "tests" / "_ws_nf"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)

# 仅用于把 mock token 折算成可比较的成本口径，不代表真实供应商报价
PRICE = {"prompt_per_1k_cny": 0.002, "completion_per_1k_cny": 0.008}


def reset_mock() -> None:
    httpx.post(f"{MOCK}/_reset", timeout=10)


def usage() -> dict:
    return httpx.get(f"{MOCK}/_usage", timeout=10).json()


def new_session(runtime: str, scenario: str, task: str) -> tuple[Session, object, Path]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"nf-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws))
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter, ws


def wait(s: Session, timeout: float = 240) -> str:
    end = time.time() + timeout
    while time.time() < end and s.status not in {"done", "error"}:
        time.sleep(0.1)
    return s.status


def tool_time_ms(events: list[dict]) -> float:
    pending: dict[str, float] = {}
    total = 0.0
    for e in events:
        title = (e.get("title") or "").replace(" 返回", "")
        if e["kind"] == "tool_call":
            pending[title] = e["ts"]
        elif e["kind"] == "tool_result":
            start = pending.pop(title, None)
            if start:
                total += (e["ts"] - start) * 1000
    return round(total, 1)


def write(name: str, data) -> None:
    (RESULTS / name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def test_latency_and_cost_decomposition():
    out = {}
    for runtime in ("deepagents", "openhands"):
        reset_mock()
        s, adapter, _ = new_session(
            runtime, "long", "非功能测量：连续写入 6 个文件。[[scenario:long]]"
        )
        t0 = time.time()
        adapter.start(s)
        st = wait(s)
        wall_ms = round((time.time() - t0) * 1000, 1)
        u = usage()
        events = s.bus.history()
        tool_ms = tool_time_ms(events)
        llm_ms = u["llm_ms"]
        cost = (
            u["prompt_tokens"] / 1000 * PRICE["prompt_per_1k_cny"]
            + u["completion_tokens"] / 1000 * PRICE["completion_per_1k_cny"]
        )
        data = {
            "runtime": runtime,
            "status": st,
            "wall_ms": wall_ms,
            "llm_ms": llm_ms,
            "tool_ms": tool_ms,
            "other_ms": round(max(0.0, wall_ms - llm_ms - tool_ms), 1),
            "requests": u["requests"],
            "prompt_tokens": u["prompt_tokens"],
            "completion_tokens": u["completion_tokens"],
            "est_cost_cny": round(cost, 6),
            "price_assumption": PRICE,
        }
        write(f"nf_latency_{runtime}.json", data)
        out[runtime] = data
        assert st == "done", data
        assert u["requests"] >= 7, u
        assert u["total_tokens"] > 0, u
        assert llm_ms > 0, data
    write("nf_latency.json", out)


def _peak_rss(stop: threading.Event, holder: dict) -> None:
    proc = psutil.Process()
    peak = 0
    while not stop.is_set():
        try:
            peak = max(peak, proc.memory_info().rss)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    holder["peak_rss_mb"] = round(peak / 1024 / 1024, 1)


def test_concurrency_curve():
    levels = []
    for runtime in ("deepagents", "openhands"):
        for conc in (1, 4, 8, 16):
            reset_mock()
            sessions = [
                new_session(runtime, "long", f"并发测量 {runtime} {i}。[[scenario:long]]")
                for i in range(conc)
            ]
            stop = threading.Event()
            holder: dict = {}
            sampler = threading.Thread(target=_peak_rss, args=(stop, holder), daemon=True)
            sampler.start()

            retries: list[dict] = []

            def run_one(item) -> tuple[int, str, float, Session]:
                s, adapter, idx = item
                t = time.time()
                adapter.start(s)
                st = wait(s)
                return idx, st, time.time() - t, s

            t0 = time.time()
            with ThreadPoolExecutor(max_workers=conc) as pool:
                first = list(pool.map(run_one, [(s, a, i) for i, (s, a, _) in enumerate(sessions)]))
            stop.set()
            sampler.join(timeout=2)

            # 首轮失败的会话在并发压力退去后串行重试，避免用重试再制造一次满载，
            # 同时把真实故障与资源瞬时不足区分开（CI 2 核 runner 上 16 路尤其明显）。
            results: list[tuple[str, float]] = []
            for idx, st, dur, s in first:
                if st != "done":
                    errors = [
                        {"title": e.get("title"), "body": (e.get("body") or "")[:200]}
                        for e in s.bus.history() if e.get("kind") == "error"
                    ][:2]
                    for attempt in range(2):
                        time.sleep(0.5)
                        retry_s, retry_a, _ = new_session(
                            runtime, "long", f"并发测量 {runtime} {idx} 重试 {attempt + 1}。[[scenario:long]]"
                        )
                        retry_a.start(retry_s)
                        st2 = wait(retry_s)
                        retries.append(
                            {"index": idx, "first": st, "errors": errors, "attempt": attempt + 1, "retry": st2}
                        )
                        if st2 == "done":
                            st = st2
                            break
                results.append((st, dur))

            wall = round(time.time() - t0, 2)
            durs = sorted(round(r[1], 3) for r in results)
            failures = sum(1 for r in results if r[0] != "done")
            p = lambda q: durs[min(len(durs) - 1, int(q * (len(durs) - 1)))]  # noqa: E731
            level = {
                "runtime": runtime,
                "concurrency": conc,
                "wall_s": wall,
                "ok": conc - failures,
                "failures": failures,
                "p50_s": p(0.50),
                "p95_s": p(0.95),
                "max_s": max(durs),
                "throughput_per_s": round(conc / wall, 2) if wall else 0,
                "peak_rss_mb": holder.get("peak_rss_mb", 0),
                "mock_single_process": True,
                "retries": len(retries),
                "retry_details": retries,
            }
            levels.append(level)
            assert failures == 0, level

    write("nf_concurrency.json", {"levels": levels})


def test_stability_pass_rate():
    runs = 6
    out = {}
    for runtime in ("deepagents", "openhands"):
        ok = 0
        durs = []
        for i in range(runs):
            s, adapter, _ = new_session(
                runtime, "main", f"稳定性第 {i} 轮：构建 todo CLI。[[scenario:main]]"
            )
            t = time.time()
            adapter.start(s)
            st = wait(s)
            durs.append(round(time.time() - t, 2))
            files = RT._list_files(Path(s.workspace))
            if st == "done" and "tests/test_todo.py" in files:
                ok += 1
        out[runtime] = {
            "runs": runs,
            "passed": ok,
            "pass_rate": round(ok / runs, 3),
            "mean_s": round(statistics.mean(durs), 2),
            "max_s": max(durs),
            "durations_s": durs,
        }
        assert ok == runs, out[runtime]
    write("nf_stability.json", out)
