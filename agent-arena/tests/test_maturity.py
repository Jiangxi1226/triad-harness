"""能力成熟度 L3：压缩后关键约束保真、断点续跑不重复副作用。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import HumanMessage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
WS = ROOT / "tests" / "_ws_maturity"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


def fresh(name: str) -> Path:
    d = WS / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def record(name: str, data: dict) -> None:
    (RESULTS / f"maturity_{name}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def llm_deep():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model="mock-deep", base_url=f"{MOCK}/v1", api_key="mock",
        temperature=0, max_retries=0,
    )


def llm_oh():
    from openhands.sdk import LLM
    from pydantic import SecretStr

    return LLM(
        model="openai/mock-oh", base_url=f"{MOCK}/v1", api_key=SecretStr("mock"),
        stream=False, num_retries=0,
    )


def last_request_blob() -> str:
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    return "\n".join(m.get("content", "") for m in last.get("messages") or [])


@pytest.fixture(autouse=True)
def _reset():
    try:
        httpx.post(f"{MOCK}/_reset", timeout=5)
    except Exception:  # noqa: BLE001
        pass
    yield


# ---------------------------------------------------------------- 压缩保真

def test_deep_compaction_preserves_constraint():
    """直接验证 SDK 的压缩产物：关键约束必须进入摘要与新消息。"""
    from deepagents.backends import LocalShellBackend
    from deepagents.middleware.summarization import SummarizationMiddleware

    ws = fresh("compact-deep")
    backend = LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True)
    summ = SummarizationMiddleware(model=llm_deep(), backend=backend)
    src = [
        HumanMessage(
            content=(
                "关键约束 KEY_CONSTRAINT_42：必须保留 app/todo.py 与 tests/，"
                "不得删除用户原始数据，不得改写 sales_dirty.xlsx。"
            )
        )
    ]
    summary = summ._create_summary(src)
    new_messages = summ._build_new_messages_with_path(
        summary, "/conversation_history/session_probe.md"
    )
    blob = "\n".join(str(getattr(m, "content", "")) for m in new_messages)
    data = {
        "runtime": "deepagents",
        "summary_len": len(summary),
        "constraint_in_summary": "KEY_CONSTRAINT_42" in summary,
        "constraint_in_new_messages": "KEY_CONSTRAINT_42" in blob,
        "history_path_referenced": "/conversation_history/session_probe.md" in blob,
    }
    record("compaction_deep", data)
    assert data["constraint_in_summary"], summary
    assert data["constraint_in_new_messages"], blob
    assert data["history_path_referenced"], blob


def test_oh_compaction_preserves_constraint():
    from openhands.sdk import Agent, Conversation, LocalWorkspace
    from openhands.sdk.context.condenser import LLMSummarizingCondenser
    from openhands.tools.preset.default import get_default_tools

    ws = fresh("compact-oh")
    llm = llm_oh()
    agent = Agent(
        llm=llm,
        tools=get_default_tools(enable_browser=False, enable_sub_agents=False),
        condenser=LLMSummarizingCondenser(llm=llm, max_size=8, keep_first=2),
    )
    conv = Conversation(
        agent=agent, workspace=LocalWorkspace(working_dir=str(ws)),
        visualizer=None, stuck_detection=False,
    )
    conv.send_message(f"长任务：连续写入 6 个文件。[[scenario:long]] [[ws:{ws.as_posix()}]]")
    conv.run()
    names = [type(e).__name__ for e in conv.state.events]
    summaries = [
        str(getattr(e, "summary", ""))
        for e in conv.state.events
        if type(e).__name__ == "Condensation"
    ]
    blob = "\n".join(summaries)
    files = RT._list_files(ws)
    steps = len([f for f in files if f.startswith("long/step_")])
    data = {
        "runtime": "openhands",
        "condensed": "Condensation" in names,
        "events": len(names),
        "condensations": len(summaries),
        "steps": steps,
        "constraint_in_summary": "KEY_CONSTRAINT_42" in blob,
        "summaries": [s[:160] for s in summaries[:3]],
    }
    record("compaction_oh", data)
    assert data["condensed"], names[:40]
    assert data["constraint_in_summary"], blob[-1200:]
    assert steps == 6, files


# ---------------------------------------------------------------- 续跑幂等

def _wait(s: Session, wanted: set[str], timeout: float) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if s.status in wanted:
            return s.status
        time.sleep(0.05)
    return s.status


def _saw_append_a(s: Session) -> bool:
    return any(
        e["kind"] == "tool_result" and "APPEND_A" in e.get("body", "")
        for e in s.bus.history()
    )


@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_resume_no_duplicate_append(runtime):
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"m-append-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(
        id=sid, runtime=runtime, scenario="append",
        task="断点幂等测试 [[scenario:append]]", workspace=str(ws),
    )
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    adapter.start(s)

    paused = False
    deadline = time.time() + 20
    while time.time() < deadline and s.status not in {"done", "error"}:
        if _saw_append_a(s):
            adapter.pause(s)
            if _wait(s, {"paused", "done", "error"}, 5) == "paused":
                paused = True
            break
        time.sleep(0.02)

    lines_at_pause = []
    log = ws / "append.log"
    if log.exists():
        lines_at_pause = [x for x in log.read_text(encoding="utf-8").splitlines() if x]

    if paused:
        adapter.resume(s)
    final = _wait(s, {"done", "error"}, 120)
    lines = []
    if log.exists():
        lines = [x for x in log.read_text(encoding="utf-8").splitlines() if x]

    data = {
        "runtime": runtime,
        "paused": paused,
        "status": final,
        "lines_at_pause": lines_at_pause,
        "final_lines": lines,
        "duplicated": len(lines) != len(set(lines)),
    }
    record(f"append_{runtime}", data)
    assert final == "done", data
    assert lines == ["A", "B", "C"], data
