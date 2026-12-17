"""审批：收件箱与决断。决断记录操作人身份，并落到运行的审计与事件流。"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from agentplatform import repo
from agentplatform.audit import audit
from agentplatform.contracts import APPROVAL_DECISIONS, APPROVAL_DECISION_LABELS, RUNTIME_DECISIONS
from agentplatform.db import db_session
from agentplatform.models import Run, Session as SessionRow
from agentplatform.queue import enqueue

from .deps import ApiError, Principal, approval_dict, authorize, client_ip, load_approval, require_user, run_dict

router = APIRouter(prefix="/v1/approvals", tags=["approvals"])


@router.get("")
def list_approvals(status: str | None = None, limit: int = 50, offset: int = 0,
                   principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "approvals", "read")
    with db_session() as db:
        rows, total = repo.list_approvals(db, principal.tenant_id, status=status, limit=limit, offset=offset)
        run_ids = list({str(r.run_id) for r in rows})
        session_ids = list({r.session_id for r in rows})
        runs = {
            str(r.id): r
            for r in db.execute(select(Run).where(Run.id.in_([uuid.UUID(x) for x in run_ids]))).scalars().all()
        } if run_ids else {}
        titles = {
            s.id: s.title
            for s in db.execute(select(SessionRow).where(SessionRow.id.in_(session_ids))).scalars().all()
        } if session_ids else {}
        items = [
            approval_dict(
                r, run_status=runs[str(r.run_id)].status if str(r.run_id) in runs else None, session_title=titles.get(r.session_id),
                allowed_decisions=decisions_for(runs.get(str(r.run_id))), runtime=runs[str(r.run_id)].runtime if str(r.run_id) in runs else None,
            )
            for r in rows
        ]
    return {"approvals": items, "total": total}


def decisions_for(run: Run | None) -> list[str]:
    return list(RUNTIME_DECISIONS.get(run.runtime, ())) if run is not None else []


@router.get("/{approval_id}")
def get_approval(approval_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = load_approval(db, principal, approval_id, act="read")
        run = repo.get_run(db, principal.tenant_id, str(row.run_id))
        approval = approval_dict(row, run_status=run.status if run else None, allowed_decisions=decisions_for(run), runtime=run.runtime if run else None)
        return {"approval": approval, "run": run_dict(run) if run else None}


@router.post("/{approval_id}/decide")
def decide(approval_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """人工决断：approve 照原样执行；edit 用改过的参数执行；reject 不执行且运行结束；respond 不执行，把回复交给 Agent 继续。"""
    decision = str(body.get("decision") or "")
    note = str(body.get("note") or "").strip()[:2000]
    if decision not in APPROVAL_DECISIONS:
        raise ApiError(400, "validation_error", "decision 必须是 approve、edit、reject 或 respond", {"allowed": list(APPROVAL_DECISIONS)})
    label = APPROVAL_DECISION_LABELS[decision]
    edited_action = None
    if decision == "edit":
        raw = body.get("edited_action") or {}
        args = raw.get("args") if isinstance(raw, dict) else None
        if not isinstance(args, dict):
            raise ApiError(400, "validation_error", "修改后执行时必须提供 edited_action.args（对象）")
        edited_action = {"args": args, "name": str(raw.get("name") or "")[:200]}
    if decision == "respond" and not note:
        raise ApiError(400, "validation_error", "回复并继续时必须填写回复内容")
    with db_session() as db:
        row = load_approval(db, principal, approval_id, act="decide")
        run = repo.get_run(db, principal.tenant_id, str(row.run_id))
        if run is None:
            raise ApiError(404, "not_found", "关联运行不存在")
        if run.status != "waiting_approval":
            raise ApiError(409, "conflict", f"运行当前状态为 {run.status}，不能再审批")
        if decision not in RUNTIME_DECISIONS.get(run.runtime, ()):
            raise ApiError(400, "validation_error", f"{run.runtime} 运行时不支持「{label}」", {"allowed": list(RUNTIME_DECISIONS.get(run.runtime, ()))})
        decided = repo.decide_approval(db, tenant_id=principal.tenant_id, approval_id=approval_id, decision=decision,
                                       decided_by=principal.user_id, note=note, edited_action=edited_action)
        if decided is None:
            raise ApiError(409, "conflict", "该审批已被处理")
        repo.append_event(
            db, run_id=str(row.run_id), tenant_id=principal.tenant_id, session_id=str(row.session_id), kind="approval",
            agent="user", title=f"人工{label}", body=note or f"{principal.display_name}{label}了该操作",
            data={"approval_id": approval_id, "status": decided.status, "decision": decision, "decided_by": principal.email,
                  "decided_by_id": principal.user_id, "edited_action": edited_action},
            ts=time.time(),
        )
        audit(db, tenant_id=principal.tenant_id, action=f"approval.{decision}", resource_type="approval", resource_id=approval_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"run_id": str(row.run_id), "note": note, "approval_title": row.title, "edited_action": edited_action})
        payload = {"approval": approval_dict(decided)}
    job_id = enqueue("reject" if decision == "reject" else "approve", str(row.run_id))
    payload["queue_job_id"] = job_id
    return payload
