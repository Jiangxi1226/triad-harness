"""账号与访问控制：登录失败审计、成员管理（改角色、移除、最后一名管理员保护、停用账号）、产物访问审计。"""

from __future__ import annotations

import uuid

import httpx

from conftest import API_URL, Api, new_run, skip_unless_local_sandbox

MEMBER_PASSWORD = "88888888"


def _new_member(admin, role: str) -> dict:  # noqa: ANN001
    email = f"sec-{uuid.uuid4().hex[:10]}@example.com"
    resp = admin.post("/v1/members", json={"email": email, "role": role, "display_name": "安全用例", "password": MEMBER_PASSWORD})
    assert resp.status_code == 201, resp.text
    return resp.json()["member"]


def _login(email: str, password: str) -> httpx.Response:
    return httpx.post(f"{API_URL}/v1/auth/login", json={"email": email, "password": password})


def _deactivate(admin, user_id: str) -> None:  # noqa: ANN001
    """平台没有删除用户的接口：用例建出的账号在结束时停用，避免开发库里越积越多可登录的测试账号。"""
    assert admin.patch(f"/v1/admin/users/{user_id}", json={"is_active": False}).status_code == 200


def test_login_failure_is_audited_without_password(admin) -> None:  # noqa: ANN001
    member = _new_member(admin, "viewer")
    email = member["email"]
    for _ in range(5):
        assert _login(email, "wrong-password").status_code == 401
    assert _login(email, MEMBER_PASSWORD).status_code == 200  # 连续失败不会锁定账号
    entries = admin.get("/v1/audit?limit=20").json()["entries"]
    assert [e["action"] for e in entries].count("auth.login_failed") == 5
    assert "wrong-password" not in str([e["detail"] for e in entries])  # 审计里不留口令
    _deactivate(admin, member["user_id"])


def test_member_role_change_and_removal(admin, viewer) -> None:  # noqa: ANN001
    member = _new_member(admin, "viewer")
    user_id = member["user_id"]
    session = Api()
    session.login(member["email"], MEMBER_PASSWORD)
    assert session.get("/v1/approvals").status_code == 403  # viewer 不能读审批

    assert viewer.patch(f"/v1/members/{user_id}", json={"role": "member"}).status_code == 403
    assert admin.patch(f"/v1/members/{user_id}", json={"role": "no-such-role"}).status_code == 400
    assert admin.patch(f"/v1/members/{user_id}", json={"role": "approver"}).json()["member"]["role"] == "approver"
    assert session.get("/v1/approvals").status_code == 200  # 角色变更立刻生效

    me = admin.get("/v1/auth/me").json()["user"]["user_id"]
    assert admin.patch(f"/v1/members/{me}", json={"role": "viewer"}).status_code == 409  # 最后一名管理员不能降级
    assert admin.delete(f"/v1/members/{me}").status_code == 409  # 也不能移除

    assert admin.delete(f"/v1/members/{user_id}").status_code == 200
    assert session.get("/v1/approvals").status_code == 401  # 移除后立即失去访问权
    assert admin.delete(f"/v1/members/{user_id}").status_code == 404


def test_deactivated_user_loses_sessions_and_cannot_log_in(admin) -> None:  # noqa: ANN001
    member = _new_member(admin, "member")
    session = Api()
    session.login(member["email"], MEMBER_PASSWORD)
    assert session.get("/v1/sessions").status_code == 200

    me = admin.get("/v1/auth/me").json()["user"]["user_id"]
    assert admin.patch(f"/v1/admin/users/{me}", json={"is_active": False}).status_code == 409  # 不能停用自己
    assert admin.patch(f"/v1/admin/users/{member['user_id']}", json={"is_active": "no"}).status_code == 400
    assert admin.patch(f"/v1/admin/users/{member['user_id']}", json={"is_active": False}).status_code == 200
    assert session.get("/v1/sessions").status_code == 401
    assert _login(member["email"], MEMBER_PASSWORD).status_code == 401

    assert admin.patch(f"/v1/admin/users/{member['user_id']}", json={"is_active": True}).status_code == 200
    session.login(member["email"], MEMBER_PASSWORD)
    assert session.get("/v1/sessions").status_code == 200
    _deactivate(admin, member["user_id"])


def test_artifact_download_and_preview_are_audited(admin, catalog) -> None:  # noqa: ANN001
    skip_unless_local_sandbox(catalog, "openhands")
    run = new_run(admin, "openhands", "main", "构建 todo CLI 演示项目")
    admin.wait_run(run["id"], {"done"})
    artifacts = admin.get(f"/v1/runs/{run['id']}").json()["artifacts"]
    assert artifacts
    artifact = artifacts[0]
    assert admin.get(artifact["download_url"]).status_code == 200
    assert admin.get(artifact["content_url"]).status_code in (200, 415)
    actions = [e["action"] for e in admin.get("/v1/audit?limit=30").json()["entries"]]
    assert "artifact.download" in actions and "artifact.read" in actions


def test_accounts_are_isolated(admin, approver, catalog) -> None:  # noqa: ANN001
    """每个账号只看自己的会话、运行、产物、用量与调用记录；管理员可以看全部成员；审批人能看带审批的运行与整个组织的用量。"""
    skip_unless_local_sandbox(catalog, "openhands")
    run = new_run(admin, "openhands", "main", "构建 todo CLI 演示项目")
    run = admin.wait_run(run["id"], {"done"})
    artifact = admin.get(f"/v1/runs/{run['id']}").json()["artifacts"][0]
    member = Api()
    member.login("member@example.com")
    own = member.post("/v1/sessions", json={"runtime": "openhands", "title": "member 自己的会话"}).json()["session"]

    # 成员看不到管理员的会话、运行、产物，也不能在里面发起运行
    assert all(item["id"] != run["session_id"] for item in member.get("/v1/sessions").json()["sessions"])
    for path in (f"/v1/sessions/{run['session_id']}", f"/v1/sessions/{run['session_id']}/artifacts", f"/v1/runs/{run['id']}",
                 f"/v1/runs/{run['id']}/events?after=0", f"/v1/runs/{run['id']}/artifacts", artifact["download_url"]):
        assert member.get(path).status_code == 404, path
    assert member.post("/v1/runs", json={"session_id": run["session_id"], "input": "x"}).status_code == 404
    assert member.get("/v1/tool-calls", params={"run_id": run["id"]}).status_code == 404
    assert member.get("/v1/usage").json()["scope"] == "me" and member.get("/v1/usage").json()["budget"] is None
    for path in ("/v1/usage?scope=all", "/v1/overview?scope=all", "/v1/tool-calls?scope=all", "/v1/sessions?scope=all", "/v1/automations?scope=all"):
        assert member.get(path).status_code == 403, path
    assert member.get(f"/v1/sessions/{own['id']}").status_code == 200  # 自己的照常可用

    # 审批人：整个组织的用量能看，全部成员的工具调用不能看，没有审批的他人运行看不到
    assert approver.get("/v1/usage?scope=all").json()["scope"] == "all"
    assert approver.get("/v1/tool-calls?scope=all").status_code == 403
    assert approver.get(f"/v1/runs/{run['id']}").status_code == 404
    approval_run = new_run(admin, "openhands", "approval", "写一个受保护文件。")
    admin.wait_run(approval_run["id"], {"waiting_approval"})
    assert approver.get(f"/v1/runs/{approval_run['id']}").status_code == 200
    assert approver.get(f"/v1/tool-calls", params={"run_id": approval_run["id"]}).status_code == 200

    # 管理员：默认看自己的，可以切到全部成员
    mine = admin.get("/v1/sessions").json()
    assert all(item["owner_id"] == admin.user["user_id"] for item in mine["sessions"]) and mine["scope"] == "me"
    assert any(item["id"] == own["id"] for item in admin.get("/v1/sessions", params={"scope": "all"}).json()["sessions"])
    assert admin.get(f"/v1/sessions/{own['id']}").status_code == 200
    assert admin.get("/v1/tool-calls", params={"scope": "all"}).json()["scope"] == "all"


def test_pending_upload_can_be_removed(admin, catalog) -> None:  # noqa: ANN001
    """已导入未发送的文件可以删除；同一内容的两条记录共用一个对象，删掉一条不能影响另一条；已经随运行发出的不能删。"""
    skip_unless_local_sandbox(catalog, "openhands")
    session = admin.post("/v1/sessions", json={"runtime": "openhands", "kind": "chat"}).json()["session"]
    uploads = [admin.post(f"/v1/sessions/{session['id']}/files", files={"file": ("notes.txt", b"hello", "text/plain")}) for _ in range(2)]
    assert [item.status_code for item in uploads] == [201, 201]
    first, second = (item.json()["file"]["id"] for item in uploads)
    assert admin.delete(f"/v1/sessions/{session['id']}/files/{first}").status_code == 200
    assert admin.delete(f"/v1/sessions/{session['id']}/files/{first}").status_code == 404
    assert [item["id"] for item in admin.get(f"/v1/sessions/{session['id']}/files").json()["files"]] == [second]
    run = admin.post("/v1/runs", json={"session_id": session["id"], "input": "你好", "scenario": "chat"}).json()["run"]
    admin.wait_run(run["id"], {"done"})  # 留下的那条记录还能正常读到对象
    assert admin.delete(f"/v1/sessions/{session['id']}/files/{second}").status_code == 409
