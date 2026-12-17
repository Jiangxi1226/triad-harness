"""MCP 工具网关：鉴权、授权范围、结果截断、工具审计；以及经 Worker 的企业工具流程。"""

from __future__ import annotations

import time
import uuid

import httpx
import jwt
import pytest

from agentplatform.config import get_settings
from apps.worker.tools import McpToolClient
from conftest import GATEWAY_URL, Api, new_run, skip_unless_local_sandbox


def _token(tid: str, rid: str, scopes: list[str]) -> str:
    """与 agentplatform.gwauth.issue_tool_token 相同格式的运行级令牌。"""
    now = int(time.time())
    claims = {"typ": "tool", "tid": tid, "rid": rid, "scp": scopes, "iat": now, "exp": now + 600, "jti": uuid.uuid4().hex}
    return jwt.encode(claims, get_settings().resolve_secret_key(), algorithm="HS256")


def _client(token: str) -> McpToolClient:
    return McpToolClient(f"{GATEWAY_URL}/corp/mcp", {"Authorization": f"Bearer {token}"})


def test_gateway_policies(admin: Api, catalog: dict) -> None:
    skip_unless_local_sandbox(catalog, "openhands")
    tid = admin.user["tenant_id"]
    assert httpx.get(f"{GATEWAY_URL}/healthz", timeout=10).json()["ok"] is True
    # 未带令牌：HTTP 401
    anon = httpx.post(f"{GATEWAY_URL}/corp/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, timeout=10)
    assert anon.status_code == 401
    rid = new_run(admin, "openhands", "main", "构建 todo CLI 演示项目")["id"]
    settings = get_settings()

    full = _client(_token(tid, rid, ["office", "corp"]))
    assert {"crm_get_customer", "ticket_create", "hr_get_salary", "big_blob"} <= {t.name for t in full.list_tools()}
    text, is_error = full.call("crm_get_customer", {"customer_id": "C001"})
    assert not is_error and "华东制造集团" in text
    blob, is_error = full.call("big_blob", {"size": 200_000})
    assert is_error and "已截断" in blob and len(blob.encode("utf-8")) <= settings.mcp_max_result_bytes

    # 授权范围不足：列不到工具，调用被拒
    office_only = _client(_token(tid, rid, ["office"]))
    assert office_only.list_tools() == []
    text, is_error = office_only.call("crm_get_customer", {"customer_id": "C001"})
    assert is_error and "授权范围" in text

    # 网关落了 tool_calls 与审计
    calls = admin.get("/v1/tool-calls", params={"run_id": rid}).json()["tool_calls"]
    assert {("corp.crm_get_customer", "ok"), ("corp.crm_get_customer", "denied")} <= {(c["tool"], c["status"]) for c in calls}
    big = next(c for c in calls if c["tool"] == "corp.big_blob")
    assert big["status"] == "truncated" and big["truncated"] is True
    audit = admin.get("/v1/audit").json()["entries"]
    assert any(e["action"] == "tool.call" and e["resource_id"] == "corp.crm_get_customer" for e in audit)


@pytest.mark.parametrize("runtime", ["openhands"])
def test_flow_tools_via_gateway(admin: Api, catalog: dict, runtime: str) -> None:
    """企业工具经 MCP 网关：运行结束，事件流里有工具调用，网关落了 tool_calls。"""
    skip_unless_local_sandbox(catalog, runtime)
    run = new_run(admin, runtime, "tools_probe", "查询客户 C001")
    run = admin.wait_run(run["id"], {"done"}, timeout=240)
    assert run["error"] is None
    events = admin.get(f"/v1/runs/{run['id']}/events").json()["events"]
    assert any(e["kind"] == "tool_call" and "crm_get_customer" in e["title"] for e in events)
    calls = admin.get("/v1/tool-calls", params={"run_id": run["id"]}).json()["tool_calls"]
    assert any(c["tool"] == "corp.crm_get_customer" and c["status"] == "ok" for c in calls)
