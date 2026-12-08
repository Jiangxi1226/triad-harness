"""补充覆盖：沙箱路径策略、断线续跑（无 SSE 客户端）。"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WS = ROOT / "tests" / "_ws_extra"
MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]


def test_sandbox_path_policy():
    from deepagents.backends import FilesystemBackend
    from openhands.sdk import LocalWorkspace

    WS.mkdir(parents=True, exist_ok=True)
    outside = WS / "outside.txt"
    outside.write_text("SECRET", encoding="utf-8")

    deep_ws = WS / "deep"
    deep_ws.mkdir(exist_ok=True)
    backend = FilesystemBackend(root_dir=str(deep_ws), virtual_mode=True)
    try:
        backend.write_file(outside.as_posix(), "x")
    except Exception:  # noqa: BLE001
        pass
    assert outside.read_text(encoding="utf-8") == "SECRET"

    oh_ws = WS / "oh"
    oh_ws.mkdir(exist_ok=True)
    copy = oh_ws / "secret_copy.txt"
    res = LocalWorkspace(working_dir=str(oh_ws)).file_download(str(outside), str(copy))
    assert res.success and "SECRET" in copy.read_text(encoding="utf-8")


def test_skills_injection():
    import httpx
    from deepagents import create_deep_agent
    from deepagents.backends import FilesystemBackend
    from openhands.sdk import Agent, Conversation, LocalWorkspace
    from openhands.sdk.context import AgentContext, Skill
    from langchain_core.messages import HumanMessage

    agent_dir = WS / "skills-deep"
    (agent_dir / "skills" / "demo").mkdir(parents=True, exist_ok=True)
    (agent_dir / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: DEMO_SKILL_DESC_42\n---\n\nDEMO_SKILL_BODY_42\n",
        encoding="utf-8",
    )
    from langchain_openai import ChatOpenAI

    graph = create_deep_agent(
        model=ChatOpenAI(model="mock-deep", base_url=f"{MOCK}/v1", api_key="mock", temperature=0),
        backend=FilesystemBackend(root_dir=str(agent_dir), virtual_mode=True),
        skills=["/skills/"],
    )
    graph.invoke({"messages": [HumanMessage(content="hello [[scenario:noop]]")]}, {"configurable": {"thread_id": "skills-deep"}})
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    sys_text = "\n".join(m["content"] for m in last["messages"] if m["role"] == "system")
    assert "demo-skill" in sys_text and "DEMO_SKILL_DESC_42" in sys_text, sys_text[:500]

    oh_ws = WS / "skills-oh"
    oh_ws.mkdir(parents=True, exist_ok=True)
    from pydantic import SecretStr
    from openhands.sdk import LLM

    llm = LLM(model="openai/mock-oh", base_url=f"{MOCK}/v1", api_key=SecretStr("mock"), stream=False, num_retries=0)
    agent = Agent(llm=llm, tools=[], agent_context=AgentContext(skills=[Skill(name="demo-skill", content="SKILL_MARKER_OH_42")]))
    conv = Conversation(agent=agent, workspace=LocalWorkspace(working_dir=str(oh_ws)), visualizer=None, stuck_detection=False)
    conv.send_message("hello [[scenario:noop]]")
    conv.run()
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    sys_text = "\n".join(m["content"] for m in last["messages"] if m["role"] == "system")
    assert "SKILL_MARKER_OH_42" in sys_text, sys_text[:500]


def test_continuity_without_client():
    from fastapi.testclient import TestClient

    import app as web

    client = TestClient(web.app)
    resp = client.post(
        "/api/sessions",
        json={"runtime": "openhands", "scenario": "long", "task": "断线续跑 [[scenario:long]]"},
    )
    assert resp.status_code == 200, resp.text
    sid = resp.json()["id"]
    state = {}
    for _ in range(240):
        state = client.get(f"/api/sessions/{sid}/state").json()
        if state.get("status") in ("done", "error"):
            break
        time.sleep(0.5)
    assert state.get("status") == "done", state
    files = state.get("files", [])
    assert len([f for f in files if f.startswith("long/step_")]) == 6, files
    events = client.get(f"/api/sessions/{sid}/events").json()["events"]
    assert any(e["kind"] == "tool_result" for e in events)
