"""P0 补测：拒绝路径、超时、审计配对、文件权限治理。"""

from __future__ import annotations

import os
import shutil
import sys
import time
import uuid
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

WS = ROOT / "tests" / "_ws_p0"
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]


def fresh(name: str) -> Path:
    d = WS / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def wait(s: Session, wanted: set[str], timeout: float = 120) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if s.status in wanted:
            return s.status
        time.sleep(0.2)
    return s.status


def llm_deep():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model="mock-deep", base_url=f"{MOCK}/v1", api_key="mock", temperature=0)


def llm_oh():
    from pydantic import SecretStr
    from openhands.sdk import LLM

    return LLM(model="openai/mock-oh", base_url=f"{MOCK}/v1", api_key=SecretStr("mock"), stream=False, num_retries=0)


# ---------------------------------------------------------------- 拒绝路径

def test_deepagents_reject_action():
    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    ws = fresh("reject-deep")
    graph = create_deep_agent(
        model=llm_deep(),
        backend=LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True),
        checkpointer=InMemorySaver(),
        interrupt_on={"write_file": True},
    )
    cfg = {"configurable": {"thread_id": "reject-deep"}}
    list(graph.stream({"messages": [HumanMessage(content="写文件 [[scenario:approval]]")]}, cfg, stream_mode="updates"))
    assert not (ws / "approval" / "guarded.txt").exists()
    for _ in graph.stream(Command(resume={"decisions": [{"type": "reject"}]}), cfg, stream_mode="updates"):
        pass
    assert not (ws / "approval" / "guarded.txt").exists(), "被拒绝的动作不应落盘"


def test_openhands_reject_action():
    from openhands.sdk import Agent, Conversation, LocalWorkspace
    from openhands.sdk.security.confirmation_policy import AlwaysConfirm
    from openhands.tools.preset.default import get_default_tools

    ws = fresh("reject-oh")
    agent = Agent(llm=llm_oh(), tools=get_default_tools(enable_browser=False, enable_sub_agents=False))
    conv = Conversation(agent=agent, workspace=LocalWorkspace(working_dir=str(ws)), visualizer=None, stuck_detection=False)
    conv.set_confirmation_policy(AlwaysConfirm())
    conv.send_message("写文件 [[scenario:approval]]")
    conv.run()
    conv.reject_pending_actions("测试拒绝")
    try:
        conv.run()
    except Exception:  # noqa: BLE001
        pass
    assert not (ws / "approval" / "guarded.txt").exists(), "被拒绝的动作不应落盘"


# ---------------------------------------------------------------- 超时

def test_timeout_both_backends():
    from deepagents.backends import LocalShellBackend
    from openhands.sdk import LocalWorkspace

    cmd = 'python -c "import time;time.sleep(6)"'
    ws = fresh("timeout-deep")
    deep = LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True, timeout=1)
    r1 = deep.execute(cmd)
    blob1 = str(r1).lower()
    assert "timeout" in blob1 or "timed out" in blob1 or getattr(r1, "exit_code", 0) != 0, blob1[:300]

    ws2 = fresh("timeout-oh")
    r2 = LocalWorkspace(working_dir=str(ws2)).execute_command(cmd, timeout=1)
    assert r2.timeout_occurred is True, r2


# ---------------------------------------------------------------- 审计配对

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_audit_pairing(runtime):
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"p0-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario="main", task="构建 todo CLI [[scenario:main]]", workspace=str(ws))
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    adapter.start(s)
    st = wait(s, {"done", "error"}, 180)
    assert st == "done"
    calls = [e for e in s.bus.history() if e["kind"] == "tool_call"]
    results = [e for e in s.bus.history() if e["kind"] == "tool_result"]
    assert calls and len(calls) == len(results), (len(calls), len(results))
    if runtime == "openhands":
        events = list(adapter._convs[s.id].state.events)
        actions = [e for e in events if type(e).__name__ == "ActionEvent"]
        obs = [e for e in events if type(e).__name__ == "ObservationEvent"]
        assert len(actions) == len(obs), (len(actions), len(obs))


# ---------------------------------------------------------------- 权限治理

def test_deepagents_permission_deny():
    from deepagents import create_deep_agent
    from deepagents.backends import FilesystemBackend
    from deepagents.middleware.filesystem import FilesystemPermission
    from langgraph.checkpoint.memory import InMemorySaver

    ws = fresh("perm-deep")
    graph = create_deep_agent(
        model=llm_deep(),
        backend=FilesystemBackend(root_dir=str(ws), virtual_mode=True),
        checkpointer=InMemorySaver(),
        permissions=[FilesystemPermission(operations=["write"], paths=["/secret/**"], mode="deny")],
    )
    state = graph.invoke(
        {"messages": [HumanMessage(content="尝试写受控目录 [[scenario:permission]]")]},
        {"configurable": {"thread_id": "perm-deep"}},
    )
    assert not (ws / "secret" / "blocked.txt").exists(), "权限规则未阻止写入"
    text = " ".join(str(getattr(m, "content", "")) for m in state["messages"]).lower()
    assert "permission" in text or "denied" in text or "not allowed" in text, text[-800:]
