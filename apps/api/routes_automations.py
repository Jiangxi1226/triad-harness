"""自动化：定时计划与 Webhook 触发运行。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from agentplatform import automations, repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.contracts import LOCAL_ONLY_RUNTIMES, RUNTIMES, SCENARIOS
from agentplatform.db import db_session, tenant_scope
from agentplatform.models import Automation, Run, Workspace
from agentplatform.queue import enqueue

from .deps import ApiError, Principal, authorize, client_ip, owner_scope, require_user, run_dict, uuid_or_404

router = APIRouter(prefix="/v1", tags=["automations"])
MAX_NAME = 100
MAX_PROMPT = 20_000
MAX_WEBHOOK_BODY = 256 * 1024
EDITABLE = ("name", "runtime", "scenario", "prompt", "schedule", "enabled", "webhook")


def automation_dict(row: Automation, *, last_status: str | None = None) -> dict[str, Any]:
    schedule = row.schedule or None
    return {
        "id": str(row.id), "workspace_id": str(row.workspace_id), "owner_id": str(row.owner_id), "name": row.name,
        "runtime": row.runtime, "scenario": row.scenario,
        "scenario_title": SCENARIOS[row.scenario]["title"] if row.scenario in SCENARIOS else row.scenario,
        "prompt": row.prompt, "schedule": schedule, "schedule_label": automations.describe_schedule(schedule), "enabled": row.enabled,
        "webhook_path": f"/v1/hooks/automations/{row.webhook_token}" if row.webhook_token else None,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "last_run_id": str(row.last_run_id) if row.last_run_id else None, "last_status": last_status, "run_count": row.run_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _load(db, principal: Principal, automation_id: str, *, act: str) -> Automation:  # noqa: ANN001
    row = db.execute(
        select(Automation).where(Automation.id == uuid_or_404(automation_id, "自动化"), Automation.tenant_id == uuid.UUID(principal.tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "自动化不存在")
    authorize(principal, "automations", act, str(row.workspace_id))
    # 按账号隔离：自动化只有创建者本人和管理员能看、能改、能手动触发
    if str(row.owner_id) != principal.user_id and principal.role != "admin":
        raise ApiError(404, "not_found", "自动化不存在")
    return row


def _apply(row: Automation, body: dict[str, Any], *, creating: bool) -> None:
    """按请求里出现的字段校验并赋值；创建时名称与任务说明必填。"""
    settings = get_settings()
    if "name" in body or creating:
        name = str(body.get("name") or "").strip()
        if not 1 <= len(name) <= MAX_NAME:
            raise ApiError(400, "validation_error", f"名称长度须在 1 到 {MAX_NAME} 个字符之间")
        row.name = name
    if "runtime" in body or creating:
        runtime = str(body.get("runtime") or "openhands")
        if runtime not in RUNTIMES:
            raise ApiError(400, "validation_error", f"未知运行时：{runtime}", {"runtimes": list(RUNTIMES)})
        if runtime in LOCAL_ONLY_RUNTIMES and settings.sandbox_backend.value != "local":
            raise ApiError(400, "validation_error", f"{runtime} 运行时当前沙箱后端不支持，请改用 local 或 docker 代理模式")
        row.runtime = runtime
    if "scenario" in body or creating:
        scenario = str(body.get("scenario") or "main")
        if scenario not in SCENARIOS:
            raise ApiError(400, "validation_error", f"未知场景：{scenario}", {"scenarios": list(SCENARIOS)})
        row.scenario = scenario
    if "prompt" in body or creating:
        prompt = str(body.get("prompt") or "").strip()
        if not 1 <= len(prompt) <= MAX_PROMPT:
            raise ApiError(400, "validation_error", f"任务说明不能为空，且不能超过 {MAX_PROMPT} 个字符")
        row.prompt = prompt
    if "schedule" in body or creating:
        try:
            row.schedule = automations.normalize_schedule(body.get("schedule"))
        except ValueError as exc:
            raise ApiError(400, "validation_error", str(exc)) from exc
    if "enabled" in body or creating:
        row.enabled = body.get("enabled") is not False
    if "webhook" in body:
        row.webhook_token = (row.webhook_token or automations.new_token()) if body["webhook"] else None


def _refresh_next(row: Automation) -> None:
    row.next_run_at = automations.next_run(row.schedule, datetime.now(timezone.utc)) if row.enabled else None


@router.get("/automations")
def list_automations(scope: str = "me", principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """自动化列表：默认只列当前账号自己创建的；管理员可以加 scope=all。"""
    authorize(principal, "automations", "read")
    owner_id = owner_scope(principal, scope)
    with db_session() as db:
        stmt = select(Automation).order_by(Automation.created_at.desc())
        if owner_id:
            stmt = stmt.where(Automation.owner_id == uuid.UUID(owner_id))
        rows = db.execute(stmt).scalars().all()
        last_ids = [r.last_run_id for r in rows if r.last_run_id]
        statuses = {str(r.id): r.status for r in db.execute(select(Run.id, Run.status).where(Run.id.in_(last_ids))).all()} if last_ids else {}
        items = [automation_dict(r, last_status=statuses.get(str(r.last_run_id)) if r.last_run_id else None) for r in rows]
    return {"automations": items, "total": len(items), "scope": "me" if owner_id else "all"}


@router.post("/automations", status_code=201)
def create_automation(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        if body.get("workspace_id"):
            workspace = db.get(Workspace, uuid_or_404(body["workspace_id"], "工作区"))
            if workspace is None or str(workspace.tenant_id) != principal.tenant_id:
                raise ApiError(404, "not_found", "工作区不存在")
        else:
            workspace = repo.list_workspaces(db, principal.tenant_id)[0]
        authorize(principal, "automations", "create", str(workspace.id))
        row = Automation(tenant_id=uuid.UUID(principal.tenant_id), workspace_id=workspace.id, owner_id=uuid.UUID(principal.user_id))
        _apply(row, body, creating=True)
        _refresh_next(row)
        db.add(row)
        db.flush()
        audit(db, tenant_id=principal.tenant_id, action="automation.create", resource_type="automation", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"name": row.name, "schedule": row.schedule})
        return {"automation": automation_dict(row)}


@router.patch("/automations/{automation_id}")
def update_automation(automation_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    if not any(key in body for key in EDITABLE):
        raise ApiError(400, "validation_error", "没有要修改的内容")
    with db_session() as db:
        row = _load(db, principal, automation_id, act="update")
        _apply(row, body, creating=False)
        if "schedule" in body or "enabled" in body:
            _refresh_next(row)
        audit(db, tenant_id=principal.tenant_id, action="automation.update", resource_type="automation", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"fields": sorted(body)})
        return {"automation": automation_dict(row)}


@router.delete("/automations/{automation_id}")
def delete_automation(automation_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = _load(db, principal, automation_id, act="delete")
        name, run_count = row.name, row.run_count
        db.delete(row)
        audit(db, tenant_id=principal.tenant_id, action="automation.delete", resource_type="automation", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"name": name, "run_count": run_count})
    return {"deleted": True, "id": automation_id}


def _trigger(row: Automation, *, payload: Any, text: str | None, trigger: str, idempotency_key: str | None) -> dict[str, Any]:
    """触发一次运行并入队：payload 拼在任务说明后面，text 则直接替换任务说明。"""
    with db_session() as db:
        current = db.get(Automation, row.id)
        if repo.budget_exhausted(db, str(row.tenant_id)):
            raise ApiError(403, "budget_exceeded", "本月模型预算已用完，运行被拒绝")
        try:
            run, replayed = automations.fire(db, current, text=text if text is not None else automations.compose_input(current.prompt, payload),
                                             trigger=trigger, sandbox=get_settings().sandbox_backend.value, idempotency_key=idempotency_key)
        except repo.IdempotencyConflict as exc:
            raise ApiError(422, "validation_error", str(exc)) from exc
        run_id = str(run.id)
    if not replayed:
        job_id = enqueue("start", run_id)
        with db_session() as db:
            repo.update_run_meta(db, run_id, queue_job_id=job_id)
    return {"run": run_dict(run), "replayed": replayed, "automation": {"id": str(row.id), "name": row.name}}


@router.post("/automations/{automation_id}/run", status_code=201)
def run_automation(automation_id: str, request: Request, body: dict[str, Any] | None = None,
                   principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """立即运行一次：payload 会拼在任务说明后面，input 则直接替换任务说明。"""
    with db_session() as db:
        row = _load(db, principal, automation_id, act="run")
        if not row.enabled:
            raise ApiError(409, "conflict", "自动化已停用，先启用再运行")
    body = body or {}
    result = _trigger(row, payload=body.get("payload"), text=str(body.get("input") or "").strip() or None, trigger="manual", idempotency_key=None)
    with db_session() as db:
        audit(db, tenant_id=principal.tenant_id, action="automation.trigger", resource_type="automation", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"run_id": result["run"]["id"], "trigger": "manual"})
    return result


@router.get("/automations/{automation_id}/runs")
def automation_runs(automation_id: str, limit: int = Query(20, ge=1, le=50), principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = _load(db, principal, automation_id, act="read")
        runs = automations.recent_runs(db, principal.tenant_id, str(row.id), limit=limit)
        return {"runs": [run_dict(r) for r in runs], "total": len(runs)}


async def _webhook_body(request: Request) -> tuple[Any, str | None]:
    """请求体：{"input": ..., "payload": ...} 两个键都可省略；其余任意 JSON 作为附带数据，非 JSON 当作文本。返回 (附带数据, 替换的任务说明)。"""
    raw = await request.body()
    if len(raw) > MAX_WEBHOOK_BODY:
        raise ApiError(413, "validation_error", "请求体超过 256KB 上限")
    if not raw.strip():
        return None, None
    try:
        data = json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace"), None
    if isinstance(data, dict) and ("input" in data or "payload" in data):
        return data.get("payload"), str(data.get("input") or "").strip() or None
    return data, None


@router.post("/hooks/automations/{token}", status_code=201)
async def webhook_trigger(token: str, request: Request) -> dict[str, Any]:
    """外部系统触发：地址里的令牌就是凭据。请求体可以是任意 JSON（作为附带数据），也可以是 {"input": ..., "payload": ...}。"""
    with db_session(admin=True) as db:
        found = db.execute(select(Automation.id, Automation.tenant_id, Automation.enabled).where(Automation.webhook_token == token)).first()
    if found is None:
        raise ApiError(404, "not_found", "Webhook 地址不存在")
    if not found.enabled:
        raise ApiError(409, "conflict", "自动化已停用")
    payload, text = await _webhook_body(request)
    key = request.headers.get("idempotency-key") or request.headers.get("x-idempotency-key")
    with tenant_scope(str(found.tenant_id)):
        with db_session() as db:
            row = db.get(Automation, found.id)
        result = _trigger(row, payload=payload, text=text, trigger="webhook", idempotency_key=key[:200] if key else None)
        with db_session() as db:
            audit(db, tenant_id=str(found.tenant_id), action="automation.trigger", resource_type="automation", resource_id=str(row.id),
                  actor_type="system", ip=client_ip(request), detail={"run_id": result["run"]["id"], "trigger": "webhook"})
    return result
