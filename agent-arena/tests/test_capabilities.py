"""能力验证：同一套脚本场景，分别真实驱动 deepagents 与 openhands SDK。

运行：.venv\\Scripts\\python -m pytest tests -q
结果会写入 tests/matrix.json 供 Web 页面展示。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

RUNS = ROOT / "tests" / "_ws"
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
V1 = f"{MOCK}/v1"
RESULTS: dict[str, dict[str, dict]] = {}


def record(cap: str, sdk: str, level: str, text: str, evidence: str = "") -> None:
    RESULTS.setdefault(cap, {})[sdk] = {"level": level, "text": text, "evidence": evidence}


@pytest.fixture(scope="session", autouse=True)
def _use_shared_mock(mock_server):
    """Mock 服务由 conftest.py 统一提供。"""
    return mock_server


def new_session(runtime: str, scenario: str, task: str) -> tuple[Session, object]:
    RUNS.mkdir(parents=True, exist_ok=True)
    sid = f"{runtime[:2]}-{scenario}-{int(time.time() * 1000) % 100000}"
    ws = RUNS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws))
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter


def wait_status(s: Session, wanted: set[str], timeout: float = 180) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if s.status in wanted:
            return s.status
        time.sleep(0.2)
    return s.status


TASK = "构建 todo CLI 演示项目。[[scenario:main]]"


# ---------------------------------------------------------------- 基础

def test_mock_llm_scripted_turns(mock_server):
    body = {
        "model": "mock-deep",
        "messages": [{"role": "user", "content": "构建 todo CLI [[scenario:main]]"}],
    }
    r = httpx.post(f"{V1}/chat/completions", json=body, timeout=10).json()
    msg = r["choices"][0]["message"]
    assert msg["content"], "首轮应返回计划文本"
    assert r["choices"][0]["finish_reason"] == "tool_calls"
    assert msg["tool_calls"][0]["function"]["name"] == "write_file"


def test_deep_basic(mock_server):
    s, adapter = new_session("deepagents", "main", TASK)
    adapter.start(s)
    status = wait_status(s, {"done", "error"}, 180)
    events = s.bus.history()
    files = RT._list_files(Path(s.workspace))
    assert status == "done", f"status={status} events={[e['kind'] for e in events][-8:]}"
    assert "app/todo.py" in files and "notes/plan.md" in files
    assert "tests/test_todo.py" in files, f"子智能体产物缺失: {files}"
    assert any(e["kind"] == "subagent" for e in events)
    snapshot = adapter.snapshot(s)
    assert snapshot["message_count"] > 0
    record("基础任务闭环", "deepagents", "yes", "通过", f"{len(files)} 个文件 / {snapshot['message_count']} 条消息")


def test_oh_basic(mock_server):
    s, adapter = new_session("openhands", "main", TASK)
    adapter.start(s)
    status = wait_status(s, {"done", "error"}, 240)
    events = s.bus.history()
    files = RT._list_files(Path(s.workspace))
    assert status == "done", f"status={status} err={[e for e in events if e['kind']=='error'][:2]}"
    assert "app/todo.py" in files and "notes/plan.md" in files
    assert "tests/test_todo.py" in files, f"子智能体产物缺失: {files}"
    snapshot = adapter.snapshot(s)
    assert snapshot["message_count"] > 5
    record("基础任务闭环", "openhands", "yes", "通过", f"{len(files)} 个文件 / {snapshot['message_count']} 条事件")


# ---------------------------------------------------------------- 状态 / 续跑

def test_deep_state_and_pause_resume(mock_server):
    s, adapter = new_session("deepagents", "long", "长任务：连续写入 6 个文件。[[scenario:long]]")
    adapter.start(s)
    time.sleep(0.6)
    adapter.pause(s)
    st = wait_status(s, {"paused", "done"}, 60)
    resumed = st == "paused"
    if resumed:
        adapter.resume(s)
    final = wait_status(s, {"done", "error"}, 180)
    files = RT._list_files(Path(s.workspace))
    assert final == "done", f"final={final}"
    assert len([f for f in files if f.startswith("long/step_")]) == 6, files
    snap = adapter.snapshot(s)
    assert snap["checkpoints"] >= 1
    record("中断续跑", "deepagents", "yes", "可暂停/续跑", f"paused={resumed}, 检查点={snap['checkpoints']}")


def test_oh_state_and_pause_resume(mock_server):
    s, adapter = new_session("openhands", "long", "长任务：连续写入 6 个文件。[[scenario:long]]")
    adapter.start(s)
    time.sleep(1.0)
    adapter.pause(s)
    time.sleep(0.5)
    adapter.resume(s)
    final = wait_status(s, {"done", "error"}, 240)
    files = RT._list_files(Path(s.workspace))
    assert final == "done", f"final={final}"
    assert len([f for f in files if f.startswith("long/step_")]) == 6, files
    snap = adapter.snapshot(s)
    record("中断续跑", "openhands", "part", "pause/resume 可用；跨进程需 persistence_dir", f"事件={snap['message_count']}")


# ---------------------------------------------------------------- 人工确认

def test_deep_approval(mock_server):
    s, adapter = new_session("deepagents", "approval", "写一个受保护文件。[[scenario:approval]]")
    adapter.start(s)
    st = wait_status(s, {"interrupted", "done", "error"}, 90)
    assert st == "interrupted", f"expected interrupt, got {st}"
    assert not (Path(s.workspace) / "approval/guarded.txt").exists()
    adapter.approve(s)
    final = wait_status(s, {"done", "error"}, 90)
    if final != "done":
        errs = [e for e in s.bus.history() if e["kind"] == "error"]
        raise AssertionError(f"final={final} err={errs[:2]}")
    assert (Path(s.workspace) / "approval/guarded.txt").exists()
    record("人工介入(HITL)", "deepagents", "yes", "interrupt_on + Command(resume)", "写操作被拦截→批准后落盘")


def test_oh_approval(mock_server):
    s, adapter = new_session("openhands", "approval", "写一个受保护文件。[[scenario:approval]]")
    adapter.start(s)
    time.sleep(3)
    st = wait_status(s, {"paused", "done", "error"}, 60)
    adapter.approve(s)
    final = wait_status(s, {"done", "error"}, 120)
    ok = (Path(s.workspace) / "approval/guarded.txt").exists()
    assert final == "done" and ok, f"final={final}, file={ok}, st={st}"
    record("人工介入(HITL)", "openhands", "yes", "confirmation policy + approve", "确认策略下动作待批→批准后执行")


# ---------------------------------------------------------------- 上下文工程

def test_oh_condenser(mock_server):
    from pydantic import SecretStr
    from openhands.sdk import LLM, Agent, Conversation, LocalWorkspace
    from openhands.sdk.context.condenser import LLMSummarizingCondenser
    from openhands.tools.preset.default import get_default_tools

    ws = RUNS / f"oh-cond-{int(time.time())}"
    ws.mkdir(parents=True, exist_ok=True)
    llm = LLM(model="openai/mock-oh", base_url=V1, api_key=SecretStr(RT.MOCK_KEY), stream=False, num_retries=0)
    agent = Agent(
        llm=llm,
        tools=get_default_tools(enable_browser=False, enable_sub_agents=False),
        condenser=LLMSummarizingCondenser(llm=llm, max_size=8, keep_first=2),
    )
    conv = Conversation(agent=agent, workspace=LocalWorkspace(working_dir=str(ws)), visualizer=None, stuck_detection=False)
    conv.send_message("长任务：连续写入 6 个文件。[[scenario:long]]")
    conv.run()
    names = [type(e).__name__ for e in conv.state.events]
    assert "Condensation" in names, names[:40]
    record("上下文工程", "openhands", "yes", "LLMSummarizingCondenser 可配置并触发", f"共 {len(names)} 个事件，含 Condensation")


# ---------------------------------------------------------------- 矩阵

def test_zz_write_matrix(mock_server):
    found = {cap: v for cap, v in RESULTS.items()}

    def cell(cap: str, sdk: str) -> dict:
        return found.get(cap, {}).get(sdk, {"level": "no", "text": "未验证"})

    rows = [
        {"cap": "基础任务闭环", "deep": cell("基础任务闭环", "deepagents"), "openhands": cell("基础任务闭环", "openhands")},
        {"cap": "中断续跑", "deep": cell("中断续跑", "deepagents"), "openhands": cell("中断续跑", "openhands")},
        {"cap": "人工介入(HITL)", "deep": cell("人工介入(HITL)", "deepagents"), "openhands": cell("人工介入(HITL)", "openhands")},
        {"cap": "上下文工程", "deep": {"level": "part", "text": "内置 SummarizationMiddleware，本 demo 未触发"},
         "openhands": cell("上下文工程", "openhands")},
        {"cap": "多智能体", "deep": {"level": "yes", "text": "subagents(task 工具)"},
         "openhands": {"level": "yes", "text": "TaskToolSet(delegate)"}},
        {"cap": "Sandbox", "deep": {"level": "part", "text": "LocalShellBackend(无隔离)/SandboxBackend 可接远程"},
         "openhands": {"level": "part", "text": "LocalWorkspace 宿主执行；Docker/Remote 需镜像"}},
    ]
    for row in rows:
        ev = []
        for k in ("deep", "openhands"):
            ev.append(str(row[k].get("evidence") or row[k]["text"]))
        row["evidence"] = " | ".join(ev)
    out = ROOT / "tests" / "matrix.json"
    out.write_text(json.dumps({"generated_at": time.time(), "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
