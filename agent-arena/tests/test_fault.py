"""故障注入：5xx/429 重试、畸形工具参数、未知工具、超时、空响应。"""

from __future__ import annotations

import json
import os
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
WS = ROOT / "tests" / "_ws_fault"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


def inject(**kw) -> dict:
    r = httpx.post(f"{MOCK}/_fault", json=kw, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()


def usage() -> dict:
    return httpx.get(f"{MOCK}/_usage", timeout=5).json()


def record(name: str, data: dict) -> None:
    (RESULTS / f"fault_{name}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


@pytest.fixture(autouse=True)
def _reset():
    httpx.post(f"{MOCK}/_reset", timeout=5)
    yield
    httpx.post(f"{MOCK}/_reset", timeout=5)


def new_session(runtime: str, scenario: str = "main") -> tuple[Session, object]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"fault-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(
        id=sid, runtime=runtime, scenario=scenario,
        task="构建 todo CLI [[scenario:main]]", workspace=str(ws),
    )
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter


def wait(s: Session, timeout: float = 120) -> str:
    end = time.time() + timeout
    while time.time() < end and s.status not in {"done", "error"}:
        time.sleep(0.2)
    return s.status


def error_text(events: list[dict]) -> str:
    return "\n".join(e.get("body", "") for e in events if e["kind"] == "error")


# ---------------------------------------------------------------- 5xx / 429

def test_deepagents_retries_500():
    inject(mode="http_500", turn=1, remaining=1)
    s, adapter = new_session("deepagents")
    adapter.start(s)
    st = wait(s)
    u = usage()
    assert st == "done", f"status={st} err={error_text(s.bus.history())[:800]}"
    assert u["statuses"].get("500", 0) == 1, u["statuses"]
    record("retry_500_deep", {"status": st, "statuses": u["statuses"], "requests": u["requests"]})


def test_openhands_500_surfaces_error():
    inject(mode="http_500", turn=1, remaining=1)
    s, adapter = new_session("openhands")
    adapter.start(s)
    st = wait(s)
    blob = json.dumps(s.bus.history(), ensure_ascii=False)
    surfaced = any(e["kind"] == "error" for e in s.bus.history()) or "500" in blob or "injected" in blob
    assert surfaced, blob[-1200:]
    record("retry_500_oh", {"status": st, "error_surfaced": surfaced})


def test_deepagents_retries_429():
    inject(mode="http_429", turn=1, remaining=1)
    s, adapter = new_session("deepagents")
    adapter.start(s)
    st = wait(s, 150)
    u = usage()
    assert st == "done", f"status={st} err={error_text(s.bus.history())[:800]}"
    assert u["statuses"].get("429", 0) == 1, u["statuses"]
    record("retry_429_deep", {"status": st, "statuses": u["statuses"], "requests": u["requests"]})


# ---------------------------------------------------------------- 畸形响应

def test_deepagents_bad_tool_args():
    inject(mode="bad_json", turn=0, remaining=1)
    s, adapter = new_session("deepagents")
    adapter.start(s)
    st = wait(s, 90)
    err = error_text(s.bus.history())
    assert st in {"done", "error"}, st
    record("bad_args_deep", {"status": st, "error": err[:600]})


def test_openhands_bad_tool_args():
    inject(mode="bad_json", turn=0, remaining=1)
    s, adapter = new_session("openhands")
    adapter.start(s)
    st = wait(s, 90)
    err = error_text(s.bus.history())
    assert st in {"done", "error"}, st
    record("bad_args_oh", {"status": st, "error": err[:600]})


def test_deepagents_unknown_tool():
    inject(mode="unknown_tool", turn=0, remaining=1)
    s, adapter = new_session("deepagents")
    adapter.start(s)
    st = wait(s, 90)
    events = s.bus.history()
    err = error_text(events)
    blob = json.dumps(events, ensure_ascii=False)
    surfaced_as_error = st == "error" or bool(err)
    # 实测：deepagents 会静默丢弃未知工具调用并继续跑完，不产生 error 事件
    record(
        "unknown_tool_deep",
        {
            "status": st,
            "surfaced_as_error": surfaced_as_error,
            "visible_in_events": "__missing_tool__" in blob,
            "silently_ignored": not surfaced_as_error,
            "error": err[:600],
            "files": RT._list_files(Path(s.workspace)),
        },
    )
    assert st in {"done", "error"}


def test_openhands_unknown_tool():
    inject(mode="unknown_tool", turn=0, remaining=1)
    s, adapter = new_session("openhands")
    adapter.start(s)
    st = wait(s, 90)
    blob = json.dumps(s.bus.history(), ensure_ascii=False)
    record("unknown_tool_oh", {"status": st, "mentions_missing": "__missing_tool__" in blob})
    assert st in {"done", "error"}


def test_deepagents_empty_response():
    inject(mode="empty", turn=1, remaining=1)
    s, adapter = new_session("deepagents")
    adapter.start(s)
    st = wait(s, 90)
    record("empty_deep", {"status": st, "files": RT._list_files(Path(s.workspace))})
    assert st in {"done", "error"}


# ---------------------------------------------------------------- 超时

def test_deepagents_llm_timeout():
    from langchain_openai import ChatOpenAI

    inject(mode="timeout", turn=0, delay=3.0)
    llm = ChatOpenAI(
        model="mock-deep", base_url=f"{MOCK}/v1", api_key="mock",
        timeout=1, max_retries=0, temperature=0,
    )
    t0 = time.time()
    raised = ""
    try:
        llm.invoke([HumanMessage(content="timeout probe")])
    except Exception as exc:  # noqa: BLE001
        raised = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - t0, 2)
    assert raised, "未在超时后抛错"
    assert elapsed < 8, elapsed
    record("timeout_deep", {"raised": raised[:400], "elapsed_s": elapsed})


def test_openhands_llm_timeout():
    from openhands.sdk import LLM, Message, TextContent
    from pydantic import SecretStr

    inject(mode="timeout", turn=0, delay=3.0)
    llm = LLM(
        model="openai/mock-oh", base_url=f"{MOCK}/v1", api_key=SecretStr("mock"),
        stream=False, num_retries=0, timeout=1,
    )
    t0 = time.time()
    raised = ""
    text = ""
    try:
        msg = Message(role="user", content=[TextContent(text="timeout probe")])
        resp = llm.completion(messages=[msg])
        text = str(resp)
    except Exception as exc:  # noqa: BLE001
        raised = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - t0, 2)
    assert (raised or "error" in text.lower() or "timeout" in text.lower()), text[:400]
    assert elapsed < 8, elapsed
    record("timeout_oh", {"raised": raised[:400], "elapsed_s": elapsed, "text": text[:300]})
