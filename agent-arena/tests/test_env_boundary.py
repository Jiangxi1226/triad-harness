"""企业环境边界：审计配对、静态数据明文、无外联、HITL 审计身份。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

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
WS = ROOT / "tests" / "_ws_env"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


def fresh(name: str) -> Path:
    d = WS / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def record(name: str, data: dict) -> None:
    (RESULTS / f"env_{name}.json").write_text(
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


def new_session(runtime: str, scenario: str, task: str) -> tuple[Session, object]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"env-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws))
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter


def wait(s: Session, wanted: set[str], timeout: float = 180) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if s.status in wanted:
            return s.status
        time.sleep(0.1)
    return s.status


# ---------------------------------------------------------------- 审计配对

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_event_audit_pairing(runtime):
    s, adapter = new_session(runtime, "long", "审计配对：连续写入 6 个文件。[[scenario:long]]")
    adapter.start(s)
    st = wait(s, {"done", "error"})
    events = s.bus.history()
    seqs = [e["seq"] for e in events]
    calls = [e for e in events if e["kind"] == "tool_call"]
    results = [e for e in events if e["kind"] == "tool_result"]

    paired = 0
    for c in calls:
        name = (c.get("title") or "").replace(" 返回", "")
        if any(
            (r.get("title") or "").replace(" 返回", "") == name and r["seq"] > c["seq"]
            for r in results
        ):
            paired += 1

    out = RESULTS / f"audit_{runtime}.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    data = {
        "runtime": runtime,
        "status": st,
        "events": len(events),
        "tool_calls": len(calls),
        "tool_results": len(results),
        "paired": paired,
        "pair_ratio": round(paired / len(calls), 3) if calls else 0,
        "seq_monotonic": seqs == sorted(seqs),
        "all_have_ts": all(e.get("ts") for e in events),
        "exported": str(out.relative_to(ROOT)).replace("\\", "/"),
    }
    record(f"audit_{runtime}", data)
    assert st == "done", data
    assert data["seq_monotonic"], data
    assert data["pair_ratio"] >= 0.95, data


# ---------------------------------------------------------------- 静态数据

def test_at_rest_plaintext_deepagents():
    import sqlite3

    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend
    from langgraph.checkpoint.sqlite import SqliteSaver

    ws = fresh("plain-deep")
    db = ws / "checkpoints.sqlite"
    marker = "CONFIDENTIAL_MARKER_DEEP_9f3a"
    conn = sqlite3.connect(db, check_same_thread=False)
    graph = create_deep_agent(
        model=llm_deep(),
        backend=LocalShellBackend(root_dir=str(ws), virtual_mode=True, inherit_env=True),
        checkpointer=SqliteSaver(conn),
    )
    graph.invoke(
        {"messages": [HumanMessage(content=f"{marker} 机密需求 [[scenario:noop]]")]},
        {"configurable": {"thread_id": "plain-deep"}},
    )
    conn.close()
    blob = db.read_bytes()
    found = marker.encode("utf-8") in blob
    data = {
        "runtime": "deepagents",
        "checkpoint_file": str(db.relative_to(ROOT)).replace("\\", "/"),
        "bytes": len(blob),
        "plaintext_marker": found,
        "encrypted": False,
    }
    record("plaintext_deep", data)
    assert found, "检查点中未找到明文标记"


def test_at_rest_plaintext_openhands():
    from openhands.sdk import Agent, Conversation, LocalWorkspace

    ws = fresh("plain-oh")
    persist = fresh("plain-oh-persist")
    marker = "CONFIDENTIAL_MARKER_OH_7c2b"
    conv = Conversation(
        agent=Agent(llm=llm_oh(), tools=[]),
        workspace=LocalWorkspace(working_dir=str(ws)),
        persistence_dir=str(persist),
        visualizer=None,
        stuck_detection=False,
    )
    conv.send_message(f"{marker} 机密需求 [[scenario:noop]]")
    conv.run()

    hits = []
    for p in persist.rglob("*"):
        if p.is_file():
            try:
                if marker.encode("utf-8") in p.read_bytes():
                    hits.append(str(p.relative_to(persist)).replace("\\", "/"))
            except Exception:  # noqa: BLE001
                pass
    data = {
        "runtime": "openhands",
        "persist_files": len([p for p in persist.rglob("*") if p.is_file()]),
        "plaintext_hits": hits[:5],
        "plaintext_marker": bool(hits),
        "encrypted": False,
    }
    record("plaintext_oh", data)
    assert hits, "持久化目录中未找到明文标记"


# ---------------------------------------------------------------- 无外联

def test_no_external_network(monkeypatch):
    blocked: list[str] = []
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def is_local(host) -> bool:
        h = str(host)
        # Mock 是测试替身，独立部署时（compose 服务名）也不算外联
        mock_host = (urlparse(MOCK).hostname or "").lower()
        return h in {"127.0.0.1", "::1", "localhost", mock_host} or h.startswith("127.")

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if is_local(host):
            return real_connect(self, address)
        blocked.append(str(address))
        raise OSError(f"outbound blocked: {address}")

    def guarded_create(address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if is_local(host):
            return real_create(address, *args, **kwargs)
        blocked.append(str(address))
        raise OSError(f"outbound blocked: {address}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create)

    results = {}
    for runtime in ("deepagents", "openhands"):
        s, adapter = new_session(runtime, "long", "离线边界：连续写入 6 个文件。[[scenario:long]]")
        adapter.start(s)
        st = wait(s, {"done", "error"})
        results[runtime] = {"status": st, "files": len(RT._list_files(Path(s.workspace)))}

    data = {"blocked_outbound": blocked[:10], "blocked_count": len(blocked), "runs": results}
    record("offline", data)
    assert all(v["status"] == "done" for v in results.values()), data
    assert blocked == [], data


# ---------------------------------------------------------------- HITL 审计

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_hitl_event_identity(runtime):
    s, adapter = new_session(runtime, "approval", "写一个受保护文件。[[scenario:approval]]")
    adapter.start(s)
    st = wait(s, {"interrupted", "paused", "done", "error"}, 90)
    events = s.bus.history()
    hitl = [e for e in events if e["kind"] in {"interrupt"} or "confirm" in json.dumps(e).lower()]
    blob = json.dumps(hitl, ensure_ascii=False)
    data = {
        "runtime": runtime,
        "status": st,
        "hitl_events": len(hitl),
        "has_actor_field": any(
            k in blob.lower() for k in ('"actor"', '"user"', '"approved_by"', '"operator"')
        ),
        "sample": blob[:400],
    }
    record(f"hitl_{runtime}", data)
    assert st in {"interrupted", "paused", "done"}, data
