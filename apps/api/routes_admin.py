"""审计、用量、工具调用、成员、预算、运维状态、健康检查。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from agentplatform import repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.db import db_session, tenant_scope, get_admin_engine, get_engine
from agentplatform.models import Approval, Run, Session, Tenant, ToolCall, Workspace
from agentplatform.rbac import ROLE_POLICIES, permitted
from agentplatform.security import hash_password
from agentplatform.storage import build_store

from .deps import ApiError, Principal, authorize, can_view_owned, client_ip, owner_scope, require_user, uuid_or_404

router = APIRouter(prefix="/v1", tags=["admin"])

ACTIVE_RUNS = ("queued", "running", "waiting_approval")


def _mine(model, owner_id: str | None, tenant_id: uuid.UUID) -> list[Any]:  # noqa: ANN001
    """按账号隔离的过滤条件：给了 owner_id 就只看这个人的记录。"""
    conditions: list[Any] = [model.tenant_id == tenant_id]
    if owner_id:
        conditions.append(model.owner_id == uuid.UUID(owner_id))
    return conditions


@router.get("/audit")
def list_audit(limit: int = 100, before_id: int | None = None, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "audit", "read")
    with db_session() as db:
        rows = repo.list_audit(db, principal.tenant_id, limit=min(limit, 500), before_id=before_id)
    return {"entries": [
        {"id": r.id, "ts": r.ts.isoformat() if r.ts else None, "actor_id": r.actor_id, "actor_type": r.actor_type,
         "action": r.action, "resource_type": r.resource_type, "resource_id": r.resource_id, "ip": r.ip,
         "detail": r.detail or {}}
        for r in rows
    ]}


@router.get("/overview")
def overview(days: int = 30, scope: str = "me", principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """首页概览：近 N 天每天的运行量与结束状态、进行中的运行、待处理审批、会话数、各运行时占比。

    运行与会话默认只统计当前账号自己的（管理员可以加 scope=all）；待处理审批是大家共用的收件箱，始终统计整个组织的。
    """
    authorize(principal, "runs", "read")
    tid = uuid.UUID(principal.tenant_id)
    owner_id = owner_scope(principal, scope)
    since = datetime.now(timezone.utc) - timedelta(days=min(max(days, 1), 365))
    can_read_approvals = permitted(principal.memberships, "approvals", "read")
    with db_session() as db:
        day_col = func.date(Run.created_at)
        by_day = db.execute(
            select(day_col, Run.status, func.count()).where(*_mine(Run, owner_id, tid), Run.created_at >= since).group_by(day_col, Run.status)
        ).all()
        active = db.execute(select(func.count()).select_from(Run).where(*_mine(Run, owner_id, tid), Run.status.in_(ACTIVE_RUNS))).scalar_one()
        sessions = db.execute(
            select(func.count()).select_from(Session).where(*_mine(Session, owner_id, tid), Session.archived_at.is_(None))
        ).scalar_one()
        pending = (
            db.execute(select(func.count()).select_from(Approval).where(Approval.tenant_id == tid, Approval.status == "pending")).scalar_one()
            if can_read_approvals else None
        )
    days_out: dict[str, dict[str, int]] = {}
    for day, status, count in by_day:
        days_out.setdefault(str(day), {})[status] = int(count)
    return {
        "days": [{"day": day, "total": sum(statuses.values()), "by_status": statuses} for day, statuses in sorted(days_out.items())],
        "active_runs": int(active), "sessions": int(sessions), "pending_approvals": pending,
        "scope": "me" if owner_id else "all",
    }


@router.get("/usage")
def usage(days: int = 30, scope: str = "me", principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """用量统计：每个账号默认只看自己的；审批人与管理员可以加 scope=all 看整个组织的。

    预算是组织共用的一份，本月已用与剩余始终按整个组织算，并且只返回给能读预算的角色。
    """
    authorize(principal, "runs", "read")
    owner_id = owner_scope(principal, scope, all_perm=("usage", "read"))
    with tenant_scope(principal.tenant_id), db_session() as db:
        summary = repo.usage_summary(db, principal.tenant_id, days=min(days, 365), owner_id=owner_id)
        budget = repo.get_budget(db, principal.tenant_id) if permitted(principal.memberships, "budget", "read") else None
    if budget is not None:
        summary["budget"] = {"monthly_limit_usd": float(budget.monthly_limit_usd), "hard_stop": budget.hard_stop}
        summary["remaining_usd"] = float(budget.monthly_limit_usd) - summary["month_cost_usd"]
    else:
        summary["budget"] = None
        summary["remaining_usd"] = None
    return summary


@router.get("/tool-calls")
def tool_calls(run_id: str | None = None, scope: str = "me", limit: int = 200, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """工具调用记录：按运行查时，能看这次运行的人就能看它的调用；不指定运行时默认只看自己的，管理员可以加 scope=all。"""
    authorize(principal, "runs", "read")
    owner_id = principal.user_id
    with db_session() as db:
        stmt = select(ToolCall).where(ToolCall.tenant_id == uuid.UUID(principal.tenant_id))
        if run_id:
            rid = str(uuid_or_404(run_id, "运行"))
            run = repo.get_run(db, principal.tenant_id, rid)
            if run is None or not can_view_owned(principal, db, owner_id=run.owner_id, run_id=rid):
                raise ApiError(404, "not_found", "运行不存在")
            stmt = stmt.where(ToolCall.run_id == uuid.UUID(rid))
        else:
            owner_id = owner_scope(principal, scope)
            if owner_id:
                stmt = stmt.where(ToolCall.owner_id == uuid.UUID(owner_id))
        rows = db.execute(stmt.order_by(ToolCall.ts.desc()).limit(min(limit, 1000))).scalars().all()
    return {"tool_calls": [
        {"id": str(r.id), "run_id": str(r.run_id) if r.run_id else None, "session_id": str(r.session_id) if r.session_id else None,
         "owner_id": str(r.owner_id) if r.owner_id else None, "tool": r.tool, "args": r.args or {},
         "status": r.status, "duration_ms": r.duration_ms, "result_size": r.result_size, "truncated": r.truncated,
         "error": r.error, "ts": r.ts.isoformat() if r.ts else None}
        for r in rows
    ], "scope": "me" if owner_id else "all"}


@router.get("/members")
def members(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "members", "read")
    with db_session() as db:
        rows = repo.list_members(db, principal.tenant_id)
    return {"members": rows, "roles": list(ROLE_POLICIES)}


@router.post("/members", status_code=201)
def add_member(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "members", "manage")
    email = str(body.get("email") or "").strip().lower()
    role = str(body.get("role") or "member")
    if role not in ROLE_POLICIES:
        raise ApiError(400, "validation_error", f"未知角色：{role}")
    if "@" not in email:
        raise ApiError(400, "validation_error", "邮箱格式不正确")
    workspace_id = body.get("workspace_id")
    with db_session(admin=True) as db:
        if db.get(Tenant, uuid.UUID(principal.tenant_id)) is None:
            raise ApiError(404, "not_found", "租户不存在")
        if workspace_id:
            ws = db.get(Workspace, uuid_or_404(workspace_id, "工作区"))
            if ws is None or str(ws.tenant_id) != principal.tenant_id:
                raise ApiError(404, "not_found", "工作区不存在")
        user = repo.find_user_by_email(db, email)
        created = False
        if user is None:
            password = str(body.get("password") or "")
            if not password:
                raise ApiError(400, "validation_error", "新账号需要提供 password")
            user = repo.create_user(
                db, email=email, display_name=str(body.get("display_name") or email.split("@")[0]),
                password_hash=hash_password(password),
            )
            created = True
        repo.add_membership(db, tenant_id=principal.tenant_id, user_id=user.id, role=role, workspace_id=workspace_id)
        audit(db, tenant_id=principal.tenant_id, action="member.add", resource_type="user", resource_id=str(user.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"email": email, "role": role, "workspace_id": workspace_id, "created": created})
        return {"member": {"user_id": str(user.id), "email": user.email, "display_name": user.display_name, "role": role,
                           "workspace_id": workspace_id, "created": created}}


def _guard_last_admin(db, row, tenant_id: str, workspace_id: str | None) -> None:  # noqa: ANN001
    """租户必须始终至少有一名租户级管理员，否则没人能再管理成员。"""
    if row.role == "admin" and workspace_id is None and repo.tenant_admin_count(db, tenant_id) <= 1:
        raise ApiError(409, "conflict", "不能移除或降级租户的最后一名管理员")


@router.patch("/members/{user_id}")
def update_member(user_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """修改成员信息：角色与显示名可单独更新。workspace_id 指明是哪一条成员关系（省略或 null = 租户级）。"""
    authorize(principal, "members", "manage")
    role = str(body.get("role") or "").strip()
    if role and role not in ROLE_POLICIES:
        raise ApiError(400, "validation_error", f"未知角色：{role}")
    uid = uuid_or_404(user_id, "成员")
    workspace_id = body.get("workspace_id")
    with db_session(admin=True) as db:
        if workspace_id:
            ws = db.get(Workspace, uuid_or_404(workspace_id, "工作区"))
            if ws is None or str(ws.tenant_id) != principal.tenant_id:
                raise ApiError(404, "not_found", "工作区不存在")
        current = repo.get_membership(db, tenant_id=principal.tenant_id, user_id=uid, workspace_id=workspace_id)
        if current is None:
            raise ApiError(404, "not_found", "成员不存在")
        user = repo.get_user(db, uid)
        if user is None:
            raise ApiError(404, "not_found", "成员不存在")
        previous = current.role
        changed_role = False
        if role and previous != role:
            _guard_last_admin(db, current, principal.tenant_id, workspace_id)
            repo.set_membership_role(db, tenant_id=principal.tenant_id, user_id=uid, workspace_id=workspace_id, role=role)
            changed_role = True
        display_name = None
        if "display_name" in body:
            display_name = str(body.get("display_name") or "").strip()[:80] or user.email.split("@")[0]
        if display_name is not None and display_name != user.display_name:
            user.display_name = display_name
            db.flush()
            audit(db, tenant_id=principal.tenant_id, action="member.profile_update", resource_type="user", resource_id=str(uid),
                  actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
                  detail={"email": user.email, "display_name": display_name, "workspace_id": workspace_id})
        if changed_role or not (display_name is not None and display_name != user.display_name):
            audit(db, tenant_id=principal.tenant_id, action="member.role_update", resource_type="user", resource_id=str(uid),
                  actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
                  detail={"email": user.email, "from": previous, "to": role or previous, "workspace_id": workspace_id})
        return {"member": {"user_id": str(uid), "email": user.email, "display_name": user.display_name,
                           "is_active": user.is_active, "role": role or previous, "workspace_id": workspace_id}}


@router.delete("/members/{user_id}")
def remove_member(user_id: str, request: Request, workspace_id: str | None = None,
                  principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """移除成员关系；账号本身保留，用户即失去该租户的访问权。"""
    authorize(principal, "members", "manage")
    uid = uuid_or_404(user_id, "成员")
    with db_session(admin=True) as db:
        row = repo.get_membership(db, tenant_id=principal.tenant_id, user_id=uid, workspace_id=workspace_id)
        if row is None:
            raise ApiError(404, "not_found", "成员不存在")
        _guard_last_admin(db, row, principal.tenant_id, workspace_id)
        user = repo.get_user(db, uid)
        repo.remove_membership(db, tenant_id=principal.tenant_id, user_id=uid, workspace_id=workspace_id)
        audit(db, tenant_id=principal.tenant_id, action="member.remove", resource_type="user", resource_id=str(uid),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"email": user.email if user else None, "role": row.role, "workspace_id": workspace_id})
    return {"ok": True}


@router.patch("/admin/users/{user_id}")
def set_user_active(user_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """停用或启用账号。停用立即生效：该账号的现有会话全部失效。只能操作本租户的成员。"""
    authorize(principal, "admin", "manage")
    active = body.get("is_active")
    if not isinstance(active, bool):
        raise ApiError(400, "validation_error", "is_active 必须是布尔值")
    uid = uuid_or_404(user_id, "成员")
    if active is False and str(uid) == principal.user_id:
        raise ApiError(409, "conflict", "不能停用当前登录的账号")
    with db_session(admin=True) as db:
        user = repo.get_user(db, uid)
        if user is None or not repo.memberships_of(db, uid, principal.tenant_id):
            raise ApiError(404, "not_found", "成员不存在")
        user.is_active = active
        db.flush()
        audit(db, tenant_id=principal.tenant_id, action="user.activate" if active else "user.deactivate",
              resource_type="user", resource_id=str(uid), actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"email": user.email})
    return {"user": {"user_id": str(uid), "email": user.email, "is_active": active}}


@router.get("/budget")
def get_budget(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "budget", "read")
    with db_session() as db:
        row = repo.get_budget(db, principal.tenant_id)
        spent = repo.month_spend(db, principal.tenant_id)
    if row is None:
        return {"budget": None}
    return {"budget": {"monthly_limit_usd": float(row.monthly_limit_usd), "hard_stop": row.hard_stop, "spent_usd": spent}}


@router.put("/budget")
def put_budget(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "budget", "manage")
    try:
        limit_usd = float(body.get("monthly_limit_usd"))
    except (TypeError, ValueError):
        raise ApiError(400, "validation_error", "monthly_limit_usd 必须是数字") from None
    if limit_usd < 0:
        raise ApiError(400, "validation_error", "monthly_limit_usd 不能为负")
    hard_stop = bool(body.get("hard_stop", True))
    with db_session() as db:
        row = repo.set_budget(db, principal.tenant_id, limit_usd, hard_stop)
        audit(db, tenant_id=principal.tenant_id, action="budget.update", resource_type="budget", resource_id=principal.tenant_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"limit": limit_usd, "hard_stop": hard_stop})
    return {"budget": {"monthly_limit_usd": float(row.monthly_limit_usd), "hard_stop": row.hard_stop}}


@router.get("/admin/status")
def admin_status(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "admin", "read")
    settings = get_settings()
    with db_session() as db:
        active = db.execute(
            select(func.count()).select_from(Run).where(Run.tenant_id == uuid.UUID(principal.tenant_id), Run.status.in_(ACTIVE_RUNS))
        ).scalar_one()
    return {"active_runs": int(active), "sandbox": settings.sandbox_backend.value}


@router.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"ok": True, "service": "api"}


@router.get("/readyz")
def readyz() -> JSONResponse:
    checks: dict[str, Any] = {}
    ok = True
    try:
        with get_engine().connect() as conn:
            conn.exec_driver_sql("select 1")
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"fail: {type(exc).__name__}"
        ok = False
    try:
        with get_admin_engine().connect() as conn:
            conn.exec_driver_sql("select count(*) from procrastinate_jobs")
        checks["queue"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["queue"] = f"fail: {type(exc).__name__}"
        ok = False
    try:
        build_store()
        checks["object_store"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["object_store"] = f"fail: {type(exc).__name__}"
        ok = False
    return JSONResponse({"ok": ok, "checks": checks}, status_code=200 if ok else 503)
