"""补测：Memory、DeepAgents 压缩、跨实例续跑、沙箱边界、稳定性重复、上层 swarm 编排。"""

from __future__ import annotations

import os
import shutil
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import HumanMessage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

WS = ROOT / "tests" / "_ws_adv"
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
V1 = f"{MOCK}/v1"


def fresh(name: str) -> Path:
    d = WS / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def wait(s: Session, wanted: set[str], timeout: float = 180) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if s.status in wanted:
            return s.status
        time.sleep(0.2)
    return s.status


def new_session(runtime: str, scenario: str, task: str) -> tuple[Session, object]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"adv-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws))
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter


def _llm(flavor: str):
    if flavor == "deep":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model="mock-deep", base_url=V1, api_key="mock", temperature=0)
    from pydantic import SecretStr
    from openhands.sdk import LLM

    return LLM(model="openai/mock-oh", base_url=V1, api_key=SecretStr("mock"), stream=False, num_retries=0)


# ---------------------------------------------------------------- Memory

def test_memory_deepagents():
    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend

    ws = fresh("mem-deep")
    (ws / "AGENTS.md").write_text("# Memory\n\nMEMORY_MARKER_DEEP_42\n", encoding="utf-8")
    backend = LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True)
    graph = create_deep_agent(model=_llm("deep"), backend=backend, memory=["/AGENTS.md"])
    graph.invoke(
        {"messages": [HumanMessage(content="hello [[scenario:noop]]")]},
        {"configurable": {"thread_id": "mem-deep"}},
    )
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    sys_text = "\n".join(m["content"] for m in last["messages"] if m["role"] == "system")
    assert "MEMORY_MARKER_DEEP_42" in sys_text, sys_text[:500]


def test_memory_openhands():
    from openhands.sdk import Agent, Conversation, LocalWorkspace
    from openhands.sdk.context import AgentContext

    ws = fresh("mem-oh")
    mem = ws / ".openhands" / "memory"
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("# Project memory\nMEMORY_MARKER_OH_7\n", encoding="utf-8")
    agent = Agent(llm=_llm("oh"), tools=[], agent_context=AgentContext(load_memory=True))
    conv = Conversation(
        agent=agent,
        workspace=LocalWorkspace(working_dir=str(ws)),
        visualizer=None,
        stuck_detection=False,
    )
    conv.send_message("hello [[scenario:noop]]")
    conv.run()
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    sys_text = "\n".join(m["content"] for m in last["messages"] if m["role"] == "system")
    assert "MEMORY_MARKER_OH_7" in sys_text, sys_text[:800]


# ---------------------------------------------------------------- 上下文压缩

def test_deepagents_compaction():
    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend
    from deepagents.middleware.summarization import SummarizationMiddleware, SummarizationToolMiddleware

    ws = fresh("compact-deep")
    backend = LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True)
    summ = SummarizationMiddleware(
        model=_llm("deep"),
        backend=backend,
        trigger=("messages", 6),
        keep=("messages", 2),
    )
    graph = create_deep_agent(
        model=_llm("deep"),
        backend=backend,
        middleware=[summ, SummarizationToolMiddleware(summ)],
    )
    graph.invoke(
        {"messages": [HumanMessage(content="长任务 [[scenario:long]]")]},
        {"configurable": {"thread_id": "compact-deep"}},
    )
    files = [str(p.relative_to(ws)).replace("\\", "/") for p in ws.rglob("*") if p.is_file()]
    assert any("conversation_history" in f for f in files), files


# ---------------------------------------------------------------- 跨实例续跑

def test_deepagents_resume_new_instance():
    import sqlite3

    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command

    ws = fresh("resume-deep")
    db = WS / "resume-deep.sqlite"
    if db.exists():
        db.unlink()

    def build(conn):
        return create_deep_agent(
            model=_llm("deep"),
            backend=LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True),
            checkpointer=SqliteSaver(conn),
            interrupt_on={"write_file": True},
        )

    cfg = {"configurable": {"thread_id": "t-resume"}}
    conn1 = sqlite3.connect(db, check_same_thread=False)
    list(
        build(conn1).stream(
            {"messages": [HumanMessage(content="写文件 [[scenario:approval]]")]},
            cfg,
            stream_mode="updates",
        )
    )
    conn1.close()
    assert not (ws / "approval" / "guarded.txt").exists()

    conn2 = sqlite3.connect(db, check_same_thread=False)
    for _ in build(conn2).stream(Command(resume={"decisions": [{"type": "approve"}]}), cfg, stream_mode="updates"):
        pass
    conn2.close()
    assert (ws / "approval" / "guarded.txt").exists()


def test_openhands_persistence_reload():
    from openhands.sdk import Agent, Conversation, LocalWorkspace

    ws = fresh("reload-oh")
    persist = WS / "reload-oh-persist"
    shutil.rmtree(persist, ignore_errors=True)

    def make_conv(conversation_id=None):
        agent = Agent(llm=_llm("oh"), tools=[])
        return Conversation(
            agent=agent,
            workspace=LocalWorkspace(working_dir=str(ws)),
            persistence_dir=str(persist),
            conversation_id=conversation_id,
            visualizer=None,
            stuck_detection=False,
        )

    conv = make_conv()
    conv.send_message("hello [[scenario:noop]]")
    conv.run()
    cid = getattr(conv.state, "id", None)
    before = len(conv.state.events)
    assert cid is not None

    reloaded = make_conv(conversation_id=cid)
    after = len(reloaded.state.events)
    kinds = {type(e).__name__ for e in reloaded.state.events}
    assert after >= before and "SystemPromptEvent" in kinds and "MessageEvent" in kinds, (before, after, kinds)


# ---------------------------------------------------------------- 沙箱边界

def test_sandbox_boundary_no_isolation():
    from deepagents.backends import LocalShellBackend
    from openhands.sdk import LocalWorkspace

    ws = fresh("sandbox-deep")
    outside = (WS / "escaped-deep.txt").as_posix()
    Path(outside).unlink(missing_ok=True)
    backend = LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True)
    cmd = f"""python -c "import pathlib;pathlib.Path(r'{outside}').write_text('x')" """
    backend.execute(cmd)
    assert Path(outside).exists(), "deepagents 本地后端未写出工作区外文件"

    ws2 = fresh("sandbox-oh")
    outside2 = (WS / "escaped-oh.txt").as_posix()
    Path(outside2).unlink(missing_ok=True)
    workspace = LocalWorkspace(working_dir=str(ws2))
    workspace.execute_command(f"""python -c "import pathlib;pathlib.Path(r'{outside2}').write_text('x')" """)
    assert Path(outside2).exists(), "openhands 本地工作区未写出工作区外文件"


# ---------------------------------------------------------------- 稳定性与 swarm

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_stability_three_runs(runtime):
    durs = []
    ok = 0
    for _ in range(3):
        s, adapter = new_session(runtime, "main", "构建 todo CLI [[scenario:main]]")
        t0 = time.time()
        adapter.start(s)
        st = wait(s, {"done", "error"}, 180)
        durs.append(round(time.time() - t0, 2))
        files = RT._list_files(Path(s.workspace))
        if st == "done" and "tests/test_todo.py" in files:
            ok += 1
    print(f"[stability] {runtime}: {ok}/3, durations={durs}")
    assert ok == 3


def test_swarm_upper_layer():
    def run_one(runtime: str):
        s, adapter = new_session(runtime, "long", "并行子任务 [[scenario:long]]")
        adapter.start(s)
        st = wait(s, {"done", "error"}, 240)
        files = RT._list_files(Path(s.workspace))
        return st, len([f for f in files if f.startswith("long/step_")])

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(run_one, rt) for rt in ("deepagents", "openhands", "deepagents", "openhands")]
        results = [f.result() for f in futures]
    elapsed = round(time.time() - t0, 2)
    print(f"[swarm] results={results}, elapsed={elapsed}s")
    assert all(st == "done" and steps == 6 for st, steps in results)
