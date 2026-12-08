"""办公任务实测：T2 清洗、T5 文件整理、预算偏差；含 MCP / 模块接入。"""

from __future__ import annotations

import csv
import shutil
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import office_tools as OT  # noqa: E402
import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

WS = ROOT / "tests" / "_ws_office"


def run_task(runtime: str, scenario: str, task: str, assets) -> tuple[Session, list[dict]]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"of-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    assets(ws)
    s = Session(
        id=sid,
        runtime=runtime,
        scenario=scenario,
        task=task,
        workspace=str(ws),
        meta={"office": True},
    )
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    adapter.start(s)
    end = time.time() + 240
    while time.time() < end and s.status not in ("done", "error"):
        time.sleep(0.2)
    assert s.status == "done", f"{runtime} status={s.status} err={[e for e in s.bus.history() if e['kind']=='error'][:2]}"
    return s, s.bus.history()


def used_tool(events: list[dict], needle: str) -> bool:
    return any(e["kind"] == "tool_call" and needle in (e.get("title") or "") for e in events)


# ---------------------------------------------------------------- T2 清洗

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_office_clean_sales(runtime):
    def assets(ws: Path):
        OT.make_dirty_sales(str(ws / "sales_dirty.xlsx"))

    s, events = run_task(runtime, "office_clean", "清洗销售明细 [[scenario:office_clean]]", assets)
    ws = Path(s.workspace)
    rep = OT.verify_cleaning(str(ws / "sales_dirty.xlsx"), str(ws / "sales_clean.xlsx"))
    assert rep["ok"], rep
    assert rep["original_unchanged"] is True, rep
    assert rep["nulls"] == 0, rep
    assert rep["duplicate_ids"] == 0, rep
    assert rep["dates_ok"] is True, rep
    assert rep["charts"] >= 3, rep
    assert 0 < rep["cleaned_rows"] < 500, rep
    assert used_tool(events, "profile_xlsx"), [e["title"] for e in events if e["kind"] == "tool_call"]


# ---------------------------------------------------------------- T5 整理

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_office_folder(runtime):
    before: dict[str, str] = {}

    def assets(ws: Path):
        OT.make_messy_folder(str(ws / "messy"))
        before.update(OT.snapshot_folder(str(ws / "messy")))

    s, events = run_task(runtime, "office_folder", "整理测试文件夹 [[scenario:office_folder]]", assets)
    ws = Path(s.workspace)
    after = OT.verify_folder(before, str(ws))
    assert after["ok"], after
    assert len(list((ws / "messy").iterdir())) == 0, "源目录应已清空（文件被移动而非删除）"
    with open(ws / "index.csv", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert len(rows) == 21 and rows[0][0] == "原名", (len(rows), rows[:2])
    stray = [p.name for p in ws.iterdir() if p.is_file() and p.name != "index.csv"]
    assert not stray, stray


# ---------------------------------------------------------------- 预算偏差

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_office_budget(runtime):
    def assets(ws: Path):
        OT.make_budget(str(ws / "budget.xlsx"))

    s, events = run_task(runtime, "office_budget", "预算偏差分析 [[scenario:office_budget]]", assets)
    ws = Path(s.workspace)
    rep = OT.verify_budget(str(ws / "预算偏差分析.xlsx"), str(ws / "预算偏差分析.docx"))
    assert rep["ok"], rep
    assert rep["variance_rows"] == 72, rep
    assert rep["charts"] >= 1, rep
    assert rep["docx_paragraphs"] >= 5, rep
    assert used_tool(events, "verify_budget"), [e["title"] for e in events if e["kind"] == "tool_call"]


@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_office_pptx(runtime):
    def assets(ws: Path):
        OT.make_budget(str(ws / "budget.xlsx"))

    s, events = run_task(runtime, "office_pptx", "制作预算汇报 PPT [[scenario:office_pptx]]", assets)
    rep = OT.profile_pptx(str(Path(s.workspace) / "预算汇报.pptx"))
    assert rep["slides"] == 6, rep
    assert rep["charts"] >= 1, rep
    assert rep["notes"] >= 6, rep
    assert used_tool(events, "profile_pptx"), [e["title"] for e in events if e["kind"] == "tool_call"]
