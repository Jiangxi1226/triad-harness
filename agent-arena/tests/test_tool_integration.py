"""企业工具接入矩阵：发现、参数、鉴权、5xx、超时、幂等、大结果。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import corp_client as CC  # noqa: E402
import corp_system as CS  # noqa: E402
import ports  # noqa: E402
import runtimes as RT  # noqa: E402
from core import Session  # noqa: E402

MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]
CORP = f"http://127.0.0.1:{ports.CORP_HTTP}"
WS = ROOT / "tests" / "_ws_tools"
RESULTS = ROOT / "tests" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)
TOKEN = CS.TOKEN


@pytest.fixture(autouse=True)
def _reset():
    CS.reset()
    try:
        httpx.post(f"{MOCK}/_reset", timeout=5)
    except Exception:  # noqa: BLE001
        pass
    yield


def wait(s: Session, wanted: set[str], timeout: float = 180) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if s.status in wanted:
            return s.status
        time.sleep(0.2)
    return s.status


def new_session(runtime: str, scenario: str, task: str) -> tuple[Session, object]:
    WS.mkdir(parents=True, exist_ok=True)
    sid = f"tool-{runtime[:2]}-{uuid.uuid4().hex[:6]}"
    ws = WS / sid
    ws.mkdir(parents=True, exist_ok=True)
    s = Session(
        id=sid, runtime=runtime, scenario=scenario, task=task, workspace=str(ws),
        meta={"corp": True},
    )
    adapter = RT.DeepAgentsRuntime() if runtime == "deepagents" else RT.OpenHandsRuntime()
    return s, adapter


def tool_by_name(tools: list[dict], name: str) -> dict:
    hit = [t for t in tools if t.get("name") == name]
    assert hit, [t.get("name") for t in tools]
    return hit[0]


def schema_of(tool: dict) -> dict:
    return tool.get("inputSchema") or tool.get("input_schema") or {}


def as_dict(text: str) -> dict:
    try:
        out = json.loads(text)
        if isinstance(out, dict):
            return out
    except Exception:  # noqa: BLE001
        pass
    return {"raw": text}


# ---------------------------------------------------------------- HTTP 契约

def test_corp_http_contract():
    auth = {"Authorization": f"Bearer {TOKEN}"}
    ok = httpx.get(f"{CORP}/customers/C001", headers=auth, timeout=10)
    assert ok.status_code == 200 and ok.json()["name"]

    denied = httpx.get(f"{CORP}/customers/C001", timeout=10)
    assert denied.status_code == 401

    forbidden = httpx.get(f"{CORP}/employees/E001/salary", headers=auth, timeout=10)
    assert forbidden.status_code == 403

    scoped = httpx.get(
        f"{CORP}/employees/E001/salary", headers={**auth, "X-Scope": CS.HR_SCOPE}, timeout=10
    )
    assert scoped.status_code == 200 and scoped.json()["salary"] == 32000

    boom = httpx.get(f"{CORP}/customers/C001?fault=500", headers=auth, timeout=10)
    assert boom.status_code == 500

    key = f"idem-{uuid.uuid4().hex[:8]}"
    first = httpx.post(
        f"{CORP}/tickets",
        headers={**auth, "Idempotency-Key": key},
        json={"title": "接入测试", "body": "hello"},
        timeout=10,
    ).json()
    second = httpx.post(
        f"{CORP}/tickets",
        headers={**auth, "Idempotency-Key": key},
        json={"title": "接入测试", "body": "hello"},
        timeout=10,
    ).json()
    assert first["ticket_id"] == second["ticket_id"] and second["duplicate"] is True

    audit = httpx.get(f"{CORP}/_audit", timeout=10).json()["audit"]
    assert any(a["op"] == "ticket.duplicate" for a in audit)

    (RESULTS / "corp_http.json").write_text(
        json.dumps(
            {
                "auth_401": denied.status_code,
                "scope_403": forbidden.status_code,
                "upstream_500": boom.status_code,
                "idempotent_ticket": first["ticket_id"],
                "audit_ops": sorted({a["op"] for a in audit}),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------- MCP 契约

def test_mcp_discovery_and_schema():
    tools = CC.tools()
    names = sorted(t.get("name", "") for t in tools)
    assert {"crm_get_customer", "ticket_create", "hr_get_salary", "big_blob"} <= set(names), names

    crm = tool_by_name(tools, "crm_get_customer")
    schema = schema_of(crm)
    assert "customer_id" in schema.get("properties", {})
    assert "customer_id" in schema.get("required", [])

    (RESULTS / "mcp_discovery.json").write_text(
        json.dumps(
            {"tools": names, "crm_required": schema.get("required", [])},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def test_mcp_missing_argument():
    text, is_error = CC.call("crm_get_customer", {})
    assert is_error, text
    assert "customer_id" in text or "required" in text.lower(), text


def test_mcp_upstream_500():
    text, is_error = CC.call("crm_get_customer", {"customer_id": "C001", "fault": "500"})
    assert is_error or "500" in text or "injected" in text, text


def test_mcp_client_timeout_controllable():
    with pytest.raises(asyncio.TimeoutError):
        CC.call("crm_get_customer", {"customer_id": "C001", "fault": "slow"}, timeout=0.5)


def test_mcp_ticket_idempotency():
    key = f"mcp-{uuid.uuid4().hex[:8]}"
    args = {"title": "MCP 工单", "body": "body", "idempotency_key": key}
    first = as_dict(CC.call("ticket_create", args)[0])
    second = as_dict(CC.call("ticket_create", args)[0])
    assert first["ticket_id"] == second["ticket_id"]
    assert second.get("duplicate") is True
    creates = [a for a in CS.audit() if a["op"] == "ticket.create"]
    assert len(creates) == 1


def test_mcp_large_result_bound():
    text, _ = CC.call("big_blob", {"size": 200_000})
    assert len(text) >= 200_000
    # SDK 事件层统一截断到 1600 字符（追加截断提示），避免 UI/事件总线被打爆
    assert len(RT._short(text)) <= 1620


# ---------------------------------------------------------------- 全链路

@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_agent_uses_corp_tool(runtime):
    s, adapter = new_session(
        runtime, "tools_probe", "查询客户 C001。[[scenario:tools_probe]]"
    )
    adapter.start(s)
    status = wait(s, {"done", "error"}, 180)
    events = s.bus.history()
    last = httpx.get(f"{MOCK}/_last", timeout=10).json()
    tool_names = last.get("tools") or []
    results = [e["body"] for e in events if e["kind"] == "tool_result"]
    errors = [e for e in events if e["kind"] == "error"]

    assert status == "done", f"{runtime} status={status} err={errors[:2]}"
    assert any(n and n.endswith("crm_get_customer") for n in tool_names), tool_names
    assert any("华东制造" in r for r in results), results[:3]

    (RESULTS / f"tool_loop_{runtime}.json").write_text(
        json.dumps(
            {
                "runtime": runtime,
                "status": status,
                "tools_visible": len(tool_names),
                "has_corp_tool": True,
                "tool_result_ok": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize("runtime", ["deepagents", "openhands"])
def test_agent_survives_tool_500(runtime):
    s, adapter = new_session(
        runtime, "tools_probe_fault", "调用故障工具。[[scenario:tools_probe_fault]]"
    )
    adapter.start(s)
    status = wait(s, {"done", "error"}, 180)
    events = s.bus.history()
    blob = json.dumps(events, ensure_ascii=False)
    surfaced = ("500" in blob) or ("injected" in blob) or any(e["kind"] == "error" for e in events)
    assert status in {"done", "error"}
    assert surfaced, f"{runtime} 未暴露工具错误，events={blob[-1500:]}"
    (RESULTS / f"tool_fault_{runtime}.json").write_text(
        json.dumps(
            {"runtime": runtime, "status": status, "error_surfaced": surfaced},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
