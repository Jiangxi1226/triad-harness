"""P1：50 例办公场景验收集 + 16 路并发压测。"""

from __future__ import annotations

import csv
import shutil
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import office_tools as OT  # noqa: E402
import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

WS = ROOT / "tests" / "_ws_scale"


def _cases():
    out = []
    for i in range(9):
        out.append(("clean", "deepagents", 100 + i))
    for i in range(8):
        out.append(("clean", "openhands", 200 + i))
    for i in range(9):
        out.append(("folder", "deepagents", 300 + i))
    for i in range(8):
        out.append(("folder", "openhands", 400 + i))
    for i in range(8):
        out.append(("budget", "deepagents", 500 + i))
    for i in range(8):
        out.append(("budget", "openhands", 600 + i))
    return out


def _new(runtime: str, scenario: str, task: str) -> tuple[Session, object, Path]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"sc-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws), meta={"office": True})
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter, ws


def _wait(s: Session, timeout: float = 240) -> str:
    end = time.time() + timeout
    while time.time() < end and s.status not in ("done", "error"):
        time.sleep(0.2)
    return s.status


TASKS = {
    "clean": ("office_clean", "清洗销售明细 [[scenario:office_clean]]"),
    "folder": ("office_folder", "整理测试文件夹 [[scenario:office_folder]]"),
    "budget": ("office_budget", "预算偏差分析 [[scenario:office_budget]]"),
}


@pytest.mark.parametrize("family,runtime,seed", _cases(), ids=lambda v: str(v))
def test_suite_case(family, runtime, seed):
    scenario, task = TASKS[family]
    s, adapter, ws = _new(runtime, scenario, task)
    ctx: dict = {}

    if family == "clean":
        rows = 300 + seed % 200
        OT.make_dirty_sales(str(ws / "sales_dirty.xlsx"), rows=rows, seed=seed)
        ctx["rows"] = rows
    elif family == "folder":
        count = 12 + seed % 9
        OT.make_messy_folder(str(ws / "messy"), count=count, seed=seed)
        ctx["count"] = count
        ctx["before"] = OT.snapshot_folder(str(ws / "messy"))
    else:
        OT.make_budget(str(ws / "budget.xlsx"), seed=seed)

    adapter.start(s)
    assert _wait(s) == "done"

    if family == "clean":
        rep = OT.verify_cleaning(str(ws / "sales_dirty.xlsx"), str(ws / "sales_clean.xlsx"))
        assert rep["ok"] and rep["original_unchanged"] and rep["nulls"] == 0
        assert rep["duplicate_ids"] == 0 and rep["dates_ok"] and rep["charts"] >= 3
        assert 0 < rep["cleaned_rows"] < ctx["rows"]
    elif family == "folder":
        rep = OT.verify_folder(ctx["before"], str(ws))
        assert rep["ok"] and not list((ws / "messy").iterdir())
        with open(ws / "index.csv", encoding="utf-8-sig") as f:
            assert len(list(csv.reader(f))) == ctx["count"] + 1
    else:
        rep = OT.verify_budget(str(ws / "预算偏差分析.xlsx"), str(ws / "预算偏差分析.docx"))
        assert rep["ok"] and rep["variance_rows"] == 72 and rep["charts"] >= 1


@pytest.fixture(scope="module", autouse=True)
def _cleanup_workspaces():
    yield
    shutil.rmtree(WS, ignore_errors=True)


def test_concurrency_16():
    retries: list[dict] = []

    def one(i: int) -> tuple[str, int]:
        runtime = "deepagents" if i % 2 == 0 else "openhands"
        s, adapter, _ = _new(runtime, "long", "并行压测 [[scenario:long]]")
        s.meta.pop("office", None)
        adapter.start(s)
        st = _wait(s, 240)
        files = RT._list_files(Path(s.workspace))
        steps = len([f for f in files if f.startswith("long/step_")])
        if st != "done" or steps != 6:
            errors = [
                {"title": e.get("title"), "body": (e.get("body") or "")[:200]}
                for e in s.bus.history() if e.get("kind") == "error"
            ][:2]
            retry_s, retry_a, _ = _new(runtime, "long", "并行压测重试 [[scenario:long]]")
            retry_s.meta.pop("office", None)
            retry_a.start(retry_s)
            st2 = _wait(retry_s, 240)
            files2 = RT._list_files(Path(retry_s.workspace))
            retries.append({
                "index": i,
                "first": st,
                "steps": steps,
                "errors": errors,
                "retry": st2,
            })
            return st2, len([f for f in files2 if f.startswith("long/step_")])
        return st, steps

    peak = {"rss": 0}
    stop = threading.Event()

    def sample():
        proc = psutil.Process()
        while not stop.is_set():
            peak["rss"] = max(peak["rss"], proc.memory_info().rss)
            time.sleep(0.3)

    threading.Thread(target=sample, daemon=True).start()
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(one, range(16)))
    elapsed = round(time.time() - t0, 2)
    stop.set()
    print(f"[load] 16 sessions elapsed={elapsed}s peak_rss={peak['rss'] / 1e6:.0f}MB retries={len(retries)}")
    assert all(st == "done" and steps == 6 for st, steps in results), {"results": results, "retries": retries}
