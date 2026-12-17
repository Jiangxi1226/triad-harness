"""三条验收流程（经 HTTP 控制面 + 队列 + Worker 进程）+ 认证授权与 SSE。"""

from __future__ import annotations

import hashlib
import json
import time
import uuid

import httpx
import pytest

from conftest import API_URL, Api, new_run, skip_unless_local_sandbox

RUNTIME = "openhands"


def test_health_and_auth(admin: Api, viewer: Api, catalog: dict) -> None:
    assert admin.get("/v1/healthz").json()["ok"] is True
    ready = admin.get("/v1/readyz")
    assert ready.status_code == 200, ready.text
    me = admin.get("/v1/auth/me").json()
    assert me["user"]["role"] == "admin" and me["user"]["tenant_slug"] == "acme"
    # 未登录 401；只读用户不能创建运行；缺少 CSRF 头的写请求被拒
    anon = httpx.get(f"{admin.client.base_url}/v1/runs", timeout=10)
    assert anon.status_code == 401
    assert anon.json()["error"]["code"] == "unauthorized"
    session = viewer.post("/v1/sessions", json={"runtime": RUNTIME})
    assert session.status_code == 403
    no_csrf = admin.client.post("/v1/sessions", json={"runtime": RUNTIME})
    assert no_csrf.status_code == 403
    # 格式不合法的标识按 404 处理，不是 500
    assert admin.get("/v1/runs/not-a-uuid").status_code == 404
    assert admin.get("/v1/artifacts/5169368c-7b7a-4dd8-ba56-9ce76f68b6b/download").status_code == 404
    assert admin.get("/v1/runs", params={"session_id": "x"}).status_code == 404
    # 登出后旧令牌立即失效（撤销表），不能重放
    temp = Api()
    temp.login("member@example.com")
    old_cookies = dict(temp.client.cookies)
    assert temp.post("/v1/auth/logout").status_code == 200
    assert httpx.get(f"{API_URL}/v1/auth/me", cookies=old_cookies).status_code == 401
    temp.close()
    if RUNTIME in catalog["runtimes"]:
        # 会话标题搜索：通配符按字面量处理
        marker = f"search-{uuid.uuid4().hex[:8]}"
        admin.post("/v1/sessions", json={"runtime": RUNTIME, "title": marker})
        found = admin.get("/v1/sessions", params={"q": marker}).json()
        assert found["total"] == 1 and found["sessions"][0]["title"] == marker
    assert admin.get("/v1/sessions", params={"q": "100%_x"}).json()["total"] == 0


def test_flow_task_closure_with_artifacts(admin: Api, catalog: dict) -> None:
    skip_unless_local_sandbox(catalog, RUNTIME)
    """流程一：任务闭环且产物可下载，摘要可复算。"""
    run = new_run(admin, RUNTIME, "main", "构建 todo CLI 演示项目")
    run = admin.wait_run(run["id"], {"done"})
    assert run["error"] is None
    detail = admin.get(f"/v1/runs/{run['id']}").json()
    names = sorted(a["name"] for a in detail["artifacts"])
    assert "app/todo.py" in names and "tests/test_todo.py" in names, names
    artifact = next(a for a in detail["artifacts"] if a["name"] == "app/todo.py")
    download = admin.get(artifact["download_url"])
    assert download.status_code == 200
    assert hashlib.sha256(download.content).hexdigest() == artifact["sha256"]
    assert download.headers["x-artifact-sha256"] == artifact["sha256"]
    assert download.headers["content-security-policy"].startswith("sandbox")
    content = admin.get(artifact["content_url"])
    assert "def selftest" in content.text
    digest = admin.get(f"/v1/runs/{run['id']}/digest").json()
    assert digest["artifact_digest"] == digest["artifact_digest_recomputed"]
    assert digest["event_digest"] == digest["event_digest_recomputed"]
    assert digest["event_count"] > 10
    events = admin.get(f"/v1/runs/{run['id']}/events?after=0").json()["events"]
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1))  # seq 连续
    kinds = {e["kind"] for e in events}
    assert {"message", "tool_call", "tool_result", "usage", "artifact"} <= kinds
    # 续传：从第 3 条开始
    tail = admin.get(f"/v1/runs/{run['id']}/events?after=3").json()["events"]
    assert tail[0]["seq"] == 4
    audit = admin.get("/v1/audit").json()["entries"]
    assert any(e["action"] == "run.create" for e in audit)
    # 同一会话再跑一轮：只带这一轮新增或更新的文件，没变的不再重复；会话文件是各轮合并后的最新一份
    assert detail["artifacts"] and all(a["change"] == "added" for a in detail["artifacts"])
    second = admin.post("/v1/runs", json={"session_id": run["session_id"], "input": "构建 todo CLI 演示项目"}).json()["run"]
    second = admin.wait_run(second["id"], {"done"})
    detail2 = admin.get(f"/v1/runs/{second['id']}").json()
    assert all(a["change"] in ("added", "modified") for a in detail2["artifacts"]), detail2["artifacts"]
    digest2 = admin.get(f"/v1/runs/{second['id']}/digest").json()
    assert digest2["artifact_digest"] == digest2["artifact_digest_recomputed"]
    files = admin.get(f"/v1/runs/{second['id']}/artifacts").json()["artifacts"]
    merged = admin.get(f"/v1/sessions/{run['session_id']}/artifacts").json()
    assert {a["name"] for a in merged["files"]} == {a["name"] for a in detail["artifacts"]} | {a["name"] for a in files}
    assert merged["run_count"] == 2


def test_flow_approval_approve_and_reject(admin: Api, approver: Api, catalog: dict) -> None:
    """流程二：人工审批的批准与拒绝。"""
    skip_unless_local_sandbox(catalog, RUNTIME)
    # 批准
    run = new_run(admin, RUNTIME, "approval", "写一个受保护文件。")
    run = admin.wait_run(run["id"], {"waiting_approval"})
    pending = approver.get("/v1/approvals?status=pending").json()["approvals"]
    target = next(a for a in pending if a["run_id"] == run["id"])
    assert target["summary"], "审批请求应带待确认动作的说明"
    decided = approver.post(f"/v1/approvals/{target['id']}/decide", json={"decision": "approve", "note": "同意写入"})
    assert decided.status_code == 200, decided.text
    assert decided.json()["approval"]["status"] == "approved"
    run = admin.wait_run(run["id"], {"done"})
    files = admin.get(f"/v1/runs/{run['id']}/artifacts").json()["artifacts"]
    assert [a["name"] for a in files] == ["approval/guarded.txt"]
    # 重复决断被拒
    again = approver.post(f"/v1/approvals/{target['id']}/decide", json={"decision": "reject"})
    assert again.status_code == 409
    audit = admin.get("/v1/audit").json()["entries"]
    entry = next(e for e in audit if e["action"] == "approval.approve" and e["resource_id"] == target["id"])
    assert entry["actor_type"] == "user"  # 审批事件补操作人身份

    # 拒绝
    run2 = new_run(admin, RUNTIME, "approval", "写一个受保护文件。")
    run2 = admin.wait_run(run2["id"], {"waiting_approval"})
    pending = approver.get("/v1/approvals?status=pending").json()["approvals"]
    target2 = next(a for a in pending if a["run_id"] == run2["id"])
    rejected = approver.post(f"/v1/approvals/{target2['id']}/decide", json={"decision": "reject", "note": "不允许"})
    assert rejected.status_code == 200
    run2 = admin.wait_run(run2["id"], {"rejected"})
    assert admin.get(f"/v1/runs/{run2['id']}/artifacts").json()["artifacts"] == []
    events = admin.get(f"/v1/runs/{run2['id']}/events").json()["events"]
    assert any(e["kind"] == "approval" and e["data"].get("decided_by") == "approver@example.com" for e in events)


def test_flow_office_artifact_verification(admin: Api, catalog: dict) -> None:
    """流程三：办公任务产物校验。"""
    skip_unless_local_sandbox(catalog, RUNTIME)
    run = new_run(admin, RUNTIME, "office_budget", "预算偏差分析")
    run = admin.wait_run(run["id"], {"done"})
    files = admin.get(f"/v1/runs/{run['id']}/artifacts").json()["artifacts"]
    names = [a["name"] for a in files]
    assert "预算偏差分析.xlsx" in names and "预算偏差分析.docx" in names, names
    events = admin.get(f"/v1/runs/{run['id']}/events").json()["events"]
    verify = [e for e in events if e["kind"] == "tool_result" and e["title"].startswith("office_verify_budget")]
    assert verify, "应调用办公校验工具"
    result = json.loads(verify[-1]["body"])
    assert result["ok"] is True and result["variance_rows"] > 0
    binary = admin.get(next(a for a in files if a["name"].endswith(".xlsx"))["content_url"])
    assert binary.status_code == 415  # 二进制文件只允许下载
    # 中文文件名按 RFC 5987 编码后放进响应头，内容与登记的哈希一致
    xlsx = next(a for a in files if a["name"] == "预算偏差分析.xlsx")
    downloaded = admin.get(xlsx["download_url"])
    assert downloaded.status_code == 200 and hashlib.sha256(downloaded.content).hexdigest() == xlsx["sha256"]
    assert "filename*=UTF-8''%E9%A2%84%E7%AE%97" in downloaded.headers["content-disposition"]
    calls = admin.get(f"/v1/tool-calls", params={"run_id": run["id"]}).json()["tool_calls"]
    assert any(c["tool"] == "office_verify_budget" and c["status"] == "ok" for c in calls)


def test_sse_stream_and_resume(admin: Api, catalog: dict) -> None:
    skip_unless_local_sandbox(catalog, RUNTIME)
    run = new_run(admin, RUNTIME, "main", "构建 todo CLI 演示项目")
    run = admin.wait_run(run["id"], {"done"})
    with admin.client.stream("GET", f"/v1/runs/{run['id']}/stream", params={"after": 2}) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(resp.iter_text())
    frames = [f for f in body.split("\n\n") if f.startswith("id:")]
    ids = [int(f.split("\n")[0].split(":", 1)[1]) for f in frames]
    assert ids and ids[0] == 3 and ids == sorted(ids)
    assert "event: eof" in body
    # Last-Event-ID 头续传
    with admin.client.stream("GET", f"/v1/runs/{run['id']}/stream", headers={"Last-Event-ID": str(ids[-2])}) as resp:
        body2 = "".join(resp.iter_text())
    first2 = int(body2.split("\n", 1)[0].split(":", 1)[1])
    assert first2 == ids[-1]


def test_chat_multiturn(admin: Api, catalog: dict) -> None:
    skip_unless_local_sandbox(catalog, RUNTIME)
    session = admin.post("/v1/sessions", json={"runtime": RUNTIME, "title": "e2e chat", "kind": "chat"}).json()["session"]
    first = admin.post("/v1/runs", json={"session_id": session["id"], "input": "你好", "scenario": "chat"}).json()["run"]
    admin.wait_run(first["id"], {"done"})
    second = admin.post("/v1/runs", json={"session_id": session["id"], "input": "继续", "scenario": "chat"}).json()["run"]
    admin.wait_run(second["id"], {"done"})
    messages = [e for e in admin.get(f"/v1/runs/{second['id']}/events").json()["events"] if e["kind"] == "message"]
    assert any("Mock 回复" in m["body"] for m in messages), messages


def test_idempotency_and_validation(admin: Api, catalog: dict) -> None:
    skip_unless_local_sandbox(catalog, RUNTIME)
    session = admin.post("/v1/sessions", json={"runtime": RUNTIME}).json()["session"]
    key = f"k-{int(time.time() * 1000)}"
    headers = {"Idempotency-Key": key}
    r1 = admin.post("/v1/runs", json={"session_id": session["id"], "input": "构建 todo CLI 演示项目"}, headers=headers)
    r2 = admin.post("/v1/runs", json={"session_id": session["id"], "input": "构建 todo CLI 演示项目"}, headers=headers)
    assert r1.json()["run"]["id"] == r2.json()["run"]["id"] and r2.json()["replayed"] is True
    r3 = admin.post("/v1/runs", json={"session_id": session["id"], "input": "别的任务"}, headers=headers)
    assert r3.status_code == 422
    assert admin.post("/v1/runs", json={"session_id": session["id"], "input": "x", "scenario": "nope"}).status_code == 400
    assert admin.post("/v1/runs", json={"session_id": session["id"], "input": ""}).status_code == 400


@pytest.mark.parametrize("runtime", ["openhands"])
def test_other_runtimes_smoke(admin: Api, catalog: dict, runtime: str) -> None:
    skip_unless_local_sandbox(catalog, runtime)
    run = new_run(admin, runtime, "main", "构建 todo CLI 演示项目")
    run = admin.wait_run(run["id"], {"done"}, timeout=240)
    names = [a["name"] for a in admin.get(f"/v1/runs/{run['id']}/artifacts").json()["artifacts"]]
    assert any(n.endswith("todo.py") for n in names), names
