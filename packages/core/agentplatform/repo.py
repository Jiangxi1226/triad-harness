"""数据访问层：API 与 Worker 共用。调用方负责绑定租户上下文（db.tenant_scope）。"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Text, case, delete, func, select, text, update
from sqlalchemy.orm import Session

from . import billing, rbac
from .config import get_settings
from .contracts import ACTIVE_RUN_STATUSES
from .models import (
    Approval,
    Artifact,
    AuditLog,
    Budget,
    IdempotencyKey,
    ModelProfile,
    Membership,
    RevokedToken,
    Run,
    RunEvent,
    Session as SessionRow,
    SessionFile,
    Tenant,
    UsageRecord,
    User,
    Workspace,
)

NOTIFY_CHANNEL = "run_events"


# ---------------------------------------------------------------- 身份与租户（迁移账号，跨租户）


def find_user_by_email(db: Session, email: str) -> User | None:
    return db.execute(select(User).where(func.lower(User.email) == email.strip().lower())).scalar_one_or_none()


def get_user(db: Session, user_id: str | uuid.UUID) -> User | None:
    return db.execute(select(User).where(User.id == uuid.UUID(str(user_id)))).scalar_one_or_none()


def create_user(db: Session, *, email: str, display_name: str, password_hash: str | None = None) -> User:
    user = User(email=email.strip().lower(), display_name=display_name, password_hash=password_hash)
    db.add(user)
    db.flush()
    return user


def create_tenant(db: Session, *, slug: str, name: str) -> tuple[Tenant, Workspace]:
    tenant = Tenant(slug=slug, name=name)
    db.add(tenant)
    db.flush()
    workspace = Workspace(tenant_id=tenant.id, slug="default", name="默认工作区")
    db.add(workspace)
    db.add(Budget(tenant_id=tenant.id, monthly_limit_usd=get_settings().default_monthly_budget_usd))
    db.flush()
    return tenant, workspace


def get_tenant(db: Session, tenant_id: str | uuid.UUID) -> Tenant | None:
    return db.execute(select(Tenant).where(Tenant.id == uuid.UUID(str(tenant_id)))).scalar_one_or_none()


# ---------------------------------------------------------------- 模型配置


def model_profile_for_run(db: Session, tenant_id: str | uuid.UUID, profile_id: str | None) -> ModelProfile | None:
    """运行选用的模型配置：选的已停用或不存在时退到租户的默认配置；都没有则返回 None，走平台级配置。

    profile_id 为 "platform" 表示明确选用平台级模型，这时不看租户默认配置。
    """
    if profile_id == "platform":
        return None
    stmt = select(ModelProfile).where(ModelProfile.tenant_id == uuid.UUID(str(tenant_id)), ModelProfile.enabled.is_(True))
    if profile_id:
        try:
            chosen = db.execute(stmt.where(ModelProfile.id == uuid.UUID(profile_id))).scalar_one_or_none()
        except ValueError:
            chosen = None
        if chosen is not None:
            return chosen
    return db.execute(stmt.where(ModelProfile.is_default.is_(True)).order_by(ModelProfile.created_at)).scalars().first()


# ---------------------------------------------------------------- 成员管理


def get_membership(db: Session, *, tenant_id: str | uuid.UUID, user_id: str | uuid.UUID,
                   workspace_id: str | uuid.UUID | None) -> Membership | None:
    """成员关系由（租户、用户、工作区）唯一确定；workspace_id 为空表示租户级成员关系。"""
    ws = uuid.UUID(str(workspace_id)) if workspace_id else None
    stmt = select(Membership).where(
        Membership.tenant_id == uuid.UUID(str(tenant_id)), Membership.user_id == uuid.UUID(str(user_id)),
        Membership.workspace_id.is_(None) if ws is None else Membership.workspace_id == ws,
    )
    return db.execute(stmt).scalar_one_or_none()


def set_membership_role(db: Session, *, tenant_id: str | uuid.UUID, user_id: str | uuid.UUID,
                        workspace_id: str | uuid.UUID | None, role: str) -> Membership | None:
    """修改一条成员关系的角色；成员关系不存在时返回 None。"""
    if role not in rbac.ROLE_POLICIES:
        raise ValueError(f"未知角色：{role}")
    row = get_membership(db, tenant_id=tenant_id, user_id=user_id, workspace_id=workspace_id)
    if row is None:
        return None
    row.role = role
    db.flush()
    return row


def remove_membership(db: Session, *, tenant_id: str | uuid.UUID, user_id: str | uuid.UUID,
                      workspace_id: str | uuid.UUID | None) -> bool:
    """移除一条成员关系；不存在时返回 False。"""
    row = get_membership(db, tenant_id=tenant_id, user_id=user_id, workspace_id=workspace_id)
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def tenant_admin_count(db: Session, tenant_id: str | uuid.UUID) -> int:
    """租户级（不限定工作区）管理员人数，用来保证租户始终至少有一名管理员。"""
    return int(db.execute(
        select(func.count()).select_from(Membership).where(
            Membership.tenant_id == uuid.UUID(str(tenant_id)), Membership.role == "admin", Membership.workspace_id.is_(None)
        )
    ).scalar_one())


def revoke_token(db: Session, *, jti: str, user_id: str | uuid.UUID, tenant_id: str | uuid.UUID,
                 expires_at: datetime) -> None:
    """把令牌的 jti 记入撤销表；之后该令牌在过期前也不能再使用。"""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    stmt = pg_insert(RevokedToken).values(
        jti=jti[:32], user_id=uuid.UUID(str(user_id)), tenant_id=uuid.UUID(str(tenant_id)), expires_at=expires_at,
    ).on_conflict_do_nothing(index_elements=["jti"])
    db.execute(stmt)


def is_token_revoked(db: Session, jti: str | None) -> bool:
    if not jti:
        return True  # 没有 jti 的令牌无法撤销，视为不可用
    return db.execute(select(RevokedToken.jti).where(RevokedToken.jti == jti)).first() is not None


def prune_revoked_tokens(db: Session, now: datetime) -> int:
    return int(db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now)).rowcount or 0)


def memberships_of(db: Session, user_id: str | uuid.UUID, tenant_id: str | uuid.UUID | None = None) -> list[dict[str, Any]]:
    stmt = (
        select(Membership, Tenant.slug.label("tenant_slug"), Tenant.name.label("tenant_name"), Workspace.name.label("workspace_name"))
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .outerjoin(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == uuid.UUID(str(user_id)))
    )
    if tenant_id:
        stmt = stmt.where(Membership.tenant_id == uuid.UUID(str(tenant_id)))
    rows = db.execute(stmt).all()
    return [
        {
            "tenant_id": str(m.tenant_id),
            "tenant_slug": slug,
            "tenant_name": name,
            "workspace_id": str(m.workspace_id) if m.workspace_id else None,
            "workspace_name": ws_name,
            "role": m.role,
        }
        for m, slug, name, ws_name in rows
    ]


def add_membership(db: Session, *, tenant_id: str | uuid.UUID, user_id: str | uuid.UUID, role: str,
                   workspace_id: str | uuid.UUID | None = None) -> Membership:
    if role not in rbac.ROLE_POLICIES:
        raise ValueError(f"未知角色：{role}")
    ws = uuid.UUID(str(workspace_id)) if workspace_id else None
    existing = db.execute(
        select(Membership).where(Membership.user_id == uuid.UUID(str(user_id)), Membership.tenant_id == uuid.UUID(str(tenant_id)),
                                 Membership.workspace_id.is_(None) if ws is None else Membership.workspace_id == ws)
    ).scalar_one_or_none()
    if existing:
        return existing
    membership = Membership(tenant_id=uuid.UUID(str(tenant_id)), user_id=uuid.UUID(str(user_id)), workspace_id=ws, role=role)
    db.add(membership)
    db.flush()
    return membership


def list_workspaces(db: Session, tenant_id: str | uuid.UUID) -> list[Workspace]:
    return list(db.execute(select(Workspace).where(Workspace.tenant_id == uuid.UUID(str(tenant_id))).order_by(Workspace.name)).scalars())


def list_members(db: Session, tenant_id: str | uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Membership, User.email, User.display_name, User.is_active, Workspace.name)
        .join(User, User.id == Membership.user_id)
        .outerjoin(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.tenant_id == uuid.UUID(str(tenant_id)))
        .order_by(User.email)
    ).all()
    return [
        {"user_id": str(m.user_id), "email": email, "display_name": name, "is_active": active,
         "role": m.role, "workspace_id": str(m.workspace_id) if m.workspace_id else None, "workspace_name": ws}
        for m, email, name, active, ws in rows
    ]


# ---------------------------------------------------------------- 会话与运行


def get_session_row(db: Session, tenant_id: str | uuid.UUID, session_id: str | uuid.UUID) -> SessionRow | None:
    return db.execute(
        select(SessionRow).where(SessionRow.id == uuid.UUID(str(session_id)), SessionRow.tenant_id == uuid.UUID(str(tenant_id)))
    ).scalar_one_or_none()


def list_sessions(db: Session, tenant_id: str | uuid.UUID, *, workspace_id: str | None = None, kind: str | None = None,
                  q: str | None = None, archived: bool | None = False, owner_id: str | uuid.UUID | None = None,
                  limit: int = 50, offset: int = 0) -> tuple[list[SessionRow], int]:
    """archived=None 表示归档与未归档都返回；置顶的会话排在最前。"""
    stmt = select(SessionRow).where(SessionRow.tenant_id == uuid.UUID(str(tenant_id)))
    if workspace_id:
        stmt = stmt.where(SessionRow.workspace_id == uuid.UUID(workspace_id))
    if kind:
        stmt = stmt.where(SessionRow.kind == kind)
    if archived is not None:
        stmt = stmt.where(SessionRow.archived_at.is_not(None) if archived else SessionRow.archived_at.is_(None))
    if owner_id:
        stmt = stmt.where(SessionRow.owner_id == uuid.UUID(str(owner_id)))
    if q and q.strip():
        pattern = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(SessionRow.title.ilike(pattern, escape="\\"))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    order = (case((SessionRow.pinned_at.is_not(None), 0), else_=1), SessionRow.pinned_at.desc().nulls_last(),
             SessionRow.updated_at.desc())
    rows = db.execute(stmt.order_by(*order).limit(limit).offset(offset)).scalars().all()
    return list(rows), int(total)


def update_session(db: Session, row: SessionRow, **fields: Any) -> SessionRow:
    """改标题、置顶、归档。保持 updated_at 不变：列表按最近一次运行排序，整理会话不该改变次序。"""
    values = {key: fields[key] for key in ("title", "pinned_at", "archived_at") if key in fields}
    db.execute(update(SessionRow).where(SessionRow.id == row.id).values(**values, updated_at=SessionRow.updated_at))
    db.refresh(row)
    return row


def purge_session(db: Session, row: SessionRow) -> dict[str, Any]:
    """彻底删除一个会话及其运行、事件、产物记录、审批、上传文件与检查点。

    用量记录与工具调用记录属于计费与审计凭据，保留不动（它们只按 ID 引用会话与运行）。
    对象存储里的文件由调用方按返回的 run_ids 清理。
    """
    sid = row.id
    run_ids = db.execute(select(Run.id).where(Run.session_id == sid)).scalars().all()
    counts = {
        "events": db.execute(delete(RunEvent).where(RunEvent.session_id == sid)).rowcount,
        "artifacts": db.execute(delete(Artifact).where(Artifact.session_id == sid)).rowcount,
        "approvals": db.execute(delete(Approval).where(Approval.session_id == sid)).rowcount,
        "files": db.execute(delete(SessionFile).where(SessionFile.session_id == sid)).rowcount,
        "runs": db.execute(delete(Run).where(Run.session_id == sid)).rowcount or 0,
    }
    if run_ids:
        for offset in range(0, len(run_ids), 500):
            chunk = [str(r) for r in run_ids[offset:offset + 500]]
            db.execute(text("DELETE FROM run_counters WHERE run_id = ANY(CAST(:ids AS uuid[]))"), {"ids": chunk})
    thread = f"thread-{sid}"
    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
        db.execute(text(f"DELETE FROM {table} WHERE thread_id = :thread"), {"thread": thread})
    db.delete(row)
    db.flush()
    return {"run_ids": [str(r) for r in run_ids], **counts}


def session_active_runs(db: Session, row: SessionRow) -> int:
    return int(
        db.execute(
            select(func.count()).select_from(Run).where(Run.session_id == row.id, Run.status.in_(list(ACTIVE_RUN_STATUSES)))
        ).scalar_one()
        or 0
    )


def create_session(db: Session, *, tenant_id: str | uuid.UUID, workspace_id: str | uuid.UUID, owner_id: str | uuid.UUID,
                   runtime: str, title: str, kind: str = "task") -> SessionRow:
    row = SessionRow(
        tenant_id=uuid.UUID(str(tenant_id)), workspace_id=uuid.UUID(str(workspace_id)), owner_id=uuid.UUID(str(owner_id)),
        runtime=runtime, title=title, kind=kind,
    )
    db.add(row)
    db.flush()
    return row


def get_run(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> Run | None:
    return db.execute(select(Run).where(Run.id == uuid.UUID(str(run_id)), Run.tenant_id == uuid.UUID(str(tenant_id)))).scalar_one_or_none()


def list_runs(db: Session, tenant_id: str | uuid.UUID, *, session_id: str | None = None, status: str | None = None,
              owner_id: str | uuid.UUID | None = None, limit: int = 50, offset: int = 0) -> tuple[list[Run], int]:
    """owner_id 给了就只返回这个人发起的运行：每个账号只看自己的记录。"""
    stmt = select(Run).where(Run.tenant_id == uuid.UUID(str(tenant_id)))
    if session_id:
        stmt = stmt.where(Run.session_id == uuid.UUID(session_id))
    if status:
        stmt = stmt.where(Run.status == status)
    if owner_id:
        stmt = stmt.where(Run.owner_id == uuid.UUID(str(owner_id)))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(Run.created_at.desc()).limit(limit).offset(offset)).scalars().all()
    return list(rows), int(total)


def create_run(db: Session, *, session: SessionRow, owner_id: str | uuid.UUID, input: str, scenario: str, sandbox: str,
               kind: str = "task", idempotency_key: str | None = None, fingerprint: str = "") -> tuple[Run, bool]:
    """返回 (run, replayed)。replayed=True 表示命中幂等键，返回的是已有运行。"""
    tid = session.tenant_id
    if idempotency_key:
        hit = db.execute(
            select(IdempotencyKey).where(IdempotencyKey.tenant_id == tid, IdempotencyKey.key == idempotency_key)
        ).scalar_one_or_none()
        if hit:
            if hit.request_fingerprint and hit.request_fingerprint != fingerprint:
                raise IdempotencyConflict("同一幂等键的请求体不一致")
            run = db.execute(select(Run).where(Run.id == uuid.UUID(hit.response["run_id"]))).scalar_one_or_none()
            if run:
                return run, True
    run = Run(
        tenant_id=tid, session_id=session.id, workspace_id=session.workspace_id, owner_id=uuid.UUID(str(owner_id)),
        runtime=session.runtime, kind=kind, input=input, scenario=scenario, sandbox=sandbox,
        idempotency_key=idempotency_key, status="queued",
    )
    db.add(run)
    db.flush()
    if idempotency_key:
        db.add(IdempotencyKey(tenant_id=tid, key=idempotency_key, request_fingerprint=fingerprint,
                              status_code=201, response={"run_id": str(run.id)}))
    return run, False


class IdempotencyConflict(Exception):
    pass


def set_run_status(db: Session, run_id: str | uuid.UUID, status: str, *, error: str | None = None,
                   started: bool = False, finished: bool = False) -> None:
    values: dict[str, Any] = {"status": status}
    if error is not None:
        values["error"] = error
    now = datetime.now(timezone.utc)
    if started:
        values["started_at"] = now
    if finished:
        values["finished_at"] = now
    db.execute(update(Run).where(Run.id == uuid.UUID(str(run_id))).values(**values))


def update_run_meta(db: Session, run_id: str | uuid.UUID, **values: Any) -> None:
    db.execute(update(Run).where(Run.id == uuid.UUID(str(run_id))).values(**values))


def set_run_meta(db: Session, run_id: str | uuid.UUID, key: str, value: Any) -> None:
    """JSONB 合并写入 runs.meta（深拷贝后整体替换，保持 ORM 之外的写入也可控）。"""
    db.execute(
        text("UPDATE runs SET meta = COALESCE(meta, '{}'::jsonb) || CAST(:patch AS jsonb) WHERE id = :id"),
        {"patch": json.dumps({key: value}, ensure_ascii=False, default=str), "id": str(run_id)},
    )


def request_cancel(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> Run | None:
    run = get_run(db, tenant_id, run_id)
    if run is None:
        return None
    # 记录取消时间：执行器被打断后若来不及收尾，巡检据此强制结束运行
    db.execute(
        text("UPDATE runs SET cancel_requested = true, "
             "meta = COALESCE(meta, '{}'::jsonb) || CAST(:patch AS jsonb) WHERE id = :id"),
        {"patch": json.dumps({"cancel_requested_at": datetime.now(timezone.utc).isoformat()}),
         "id": str(run_id)},
    )
    db.refresh(run)
    return run


def request_pause(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> Run | None:
    run = get_run(db, tenant_id, run_id)
    if run is None:
        return None
    db.execute(text("UPDATE runs SET meta = COALESCE(meta, '{}'::jsonb) || '{\"pause_requested\": true}'::jsonb WHERE id = :id"),
               {"id": str(run_id)})
    db.refresh(run)
    return run


# ---------------------------------------------------------------- 事件流


def append_event(db: Session, *, run_id: str | uuid.UUID, tenant_id: str | uuid.UUID, session_id: str | uuid.UUID,
                 kind: str, agent: str, title: str, body: str, data: dict[str, Any], ts: float,
                 notify: bool = True) -> int:
    """分配运行内序号并追加事件。

    序号来自 run_counters 的原子自增（只锁计数器行），事件总线因此不会与业务事务争用 runs 行。
    """
    rid = uuid.UUID(str(run_id))
    tid = uuid.UUID(str(tenant_id))
    seq = db.execute(
        text(
            """
            INSERT INTO run_counters (run_id, tenant_id, event_seq, tool_calls, updated_at)
            VALUES (:rid, :tid, 1, :tc, now())
            ON CONFLICT (run_id) DO UPDATE
              SET event_seq = run_counters.event_seq + 1,
                  tool_calls = run_counters.tool_calls + :tc,
                  updated_at = now()
            RETURNING event_seq
            """
        ),
        {"rid": rid, "tid": tid, "tc": 1 if kind == "tool_call" else 0},
    ).scalar_one()
    db.add(
        RunEvent(
            run_id=rid, tenant_id=tid, session_id=uuid.UUID(str(session_id)), seq=seq,
            kind=kind, agent=agent, title=title, body=body, data=data, ts=ts,
        )
    )
    if notify:
        payload = json.dumps({"run_id": str(rid), "seq": seq, "kind": kind}, ensure_ascii=False)
        db.execute(text("SELECT pg_notify(:channel, :payload)"), {"channel": NOTIFY_CHANNEL, "payload": payload})
    db.flush()
    return int(seq)


def counter_snapshot(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> dict[str, int]:
    row = db.execute(
        text("SELECT event_seq, tool_calls FROM run_counters WHERE run_id = :rid AND tenant_id = :tid"),
        {"rid": uuid.UUID(str(run_id)), "tid": uuid.UUID(str(tenant_id))},
    ).first()
    return {"event_seq": int(row[0]), "tool_calls": int(row[1])} if row else {"event_seq": 0, "tool_calls": 0}


def list_events(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID, *, after_seq: int = 0,
                limit: int = 500) -> list[RunEvent]:
    return list(
        db.execute(
            select(RunEvent)
            .where(RunEvent.run_id == uuid.UUID(str(run_id)), RunEvent.tenant_id == uuid.UUID(str(tenant_id)), RunEvent.seq > after_seq)
            .order_by(RunEvent.seq.asc())
            .limit(limit)
        ).scalars()
    )


def last_event_seq(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> int:
    value = db.execute(select(func.max(RunEvent.seq)).where(RunEvent.run_id == uuid.UUID(str(run_id)))).scalar_one()
    return int(value or 0)


DIGEST_BODY_KINDS = frozenset({"message", "status", "interrupt", "approval"})


def event_digest(events: list[dict[str, Any]]) -> str:
    """事件序列摘要：取语义字段（seq/kind/agent/title），正文只对脚本化消息与状态取值。

    工具返回里常含平台相关路径，ts 也与机器相关，两者都不参与，保证两个平台得到相同摘要。
    """
    h = hashlib.sha256()
    for ev in events:
        body = ev.get("body", "") if ev["kind"] in DIGEST_BODY_KINDS else ""
        h.update(f"{ev['seq']}\x1f{ev['kind']}\x1f{ev.get('agent', '')}\x1f{ev.get('title', '')}\x1f{body}\x1e".encode("utf-8"))
    return h.hexdigest()


# ---------------------------------------------------------------- 审批


def create_approval(db: Session, run: Run, *, title: str, summary: str, expires_in_seconds: int) -> Approval:
    approval = Approval(
        tenant_id=run.tenant_id, run_id=run.id, session_id=run.session_id, workspace_id=run.workspace_id,
        title=title, summary=summary, status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in_seconds),
    )
    db.add(approval)
    db.flush()
    return approval


def get_approval(db: Session, tenant_id: str | uuid.UUID, approval_id: str | uuid.UUID) -> Approval | None:
    return db.execute(
        select(Approval).where(Approval.id == uuid.UUID(str(approval_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)))
    ).scalar_one_or_none()


def list_approvals_for_run(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> list[Approval]:
    return list(
        db.execute(
            select(Approval).where(Approval.run_id == uuid.UUID(str(run_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)))
            .order_by(Approval.created_at)
        ).scalars()
    )


def latest_run_summary(db: Session, tenant_id: str | uuid.UUID, session_ids: list[str]) -> dict[str, dict[str, Any]]:
    """每个会话最近一次运行的状态与运行数（列表页用）。"""
    if not session_ids:
        return {}
    rows = db.execute(
        select(Run.session_id, Run.status, Run.created_at)
        .where(Run.tenant_id == uuid.UUID(str(tenant_id)), Run.session_id.in_([uuid.UUID(s) for s in session_ids]))
        .order_by(Run.created_at)
    ).all()
    out: dict[str, dict[str, Any]] = {}
    for sid, status, _created in rows:
        bucket = out.setdefault(str(sid), {"status": status, "count": 0})
        bucket["count"] += 1
        bucket["status"] = status
    return out


def pending_approval_for_run(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> Approval | None:
    return db.execute(
        select(Approval).where(Approval.run_id == uuid.UUID(str(run_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)),
                               Approval.status == "pending").order_by(Approval.created_at.desc())
    ).scalar_one_or_none()


DECIDED_STATUSES = ("approved", "rejected")


def last_decided_approval(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> Approval | None:
    """运行最近一次被人决断的审批：执行器据此决定以哪种方式继续。"""
    return db.execute(
        select(Approval).where(Approval.run_id == uuid.UUID(str(run_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)),
                               Approval.status.in_(DECIDED_STATUSES)).order_by(Approval.decided_at.desc().nulls_last())
    ).scalars().first()


def decide_approval(db: Session, *, tenant_id: str | uuid.UUID, approval_id: str | uuid.UUID, decision: str,
                    decided_by: str | uuid.UUID | None, note: str = "", edited_action: dict[str, Any] | None = None) -> Approval | None:
    """原子决断：只有 pending 状态能被改写，重复提交返回 None。

    decision 是人采用的动作（approve / edit / reject / respond / expired / cancelled）；
    落库的状态只有两类：approve、edit、respond 记为 approved（运行继续），reject 记为 rejected（运行结束）。
    """
    if decision not in {"approve", "edit", "reject", "respond", "expired", "cancelled"}:
        raise ValueError("未知的审批决断")
    status = "rejected" if decision == "reject" else decision if decision in ("expired", "cancelled") else "approved"
    values: dict[str, Any] = {
        "status": status, "decision": decision, "decided_by": uuid.UUID(str(decided_by)) if decided_by else None, "note": note,
    }
    if edited_action is not None:
        values["edited_action"] = edited_action
    row = db.execute(
        update(Approval)
        .where(Approval.id == uuid.UUID(str(approval_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)), Approval.status == "pending")
        .values(**values, decided_at=datetime.now(timezone.utc))
        .returning(Approval.id)
    ).first()
    if not row:
        return None
    return get_approval(db, tenant_id, approval_id)


def close_pending_approvals(db: Session, *, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID, note: str) -> list[Approval]:
    """运行结束时收尾：仍待处理的审批一律关闭，避免收件箱里留下点不动的条目。"""
    ids = db.execute(
        select(Approval.id).where(Approval.run_id == uuid.UUID(str(run_id)), Approval.tenant_id == uuid.UUID(str(tenant_id)),
                                  Approval.status == "pending")
    ).scalars().all()
    if not ids:
        return []
    db.execute(
        update(Approval).where(Approval.id.in_(ids)).values(
            status="cancelled", decision="cancelled", decided_at=datetime.now(timezone.utc), note=note,
        )
    )
    return list(db.execute(select(Approval).where(Approval.id.in_(ids)).order_by(Approval.created_at)).scalars())


def list_approvals(db: Session, tenant_id: str | uuid.UUID, *, status: str | None = None, limit: int = 50,
                   offset: int = 0) -> tuple[list[Approval], int]:
    stmt = select(Approval).where(Approval.tenant_id == uuid.UUID(str(tenant_id)))
    if status:
        stmt = stmt.where(Approval.status == status)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(Approval.created_at.desc()).limit(limit).offset(offset)).scalars().all()
    return list(rows), int(total)


# ---------------------------------------------------------------- 产物与文件


def replace_artifacts(db: Session, run: Run, entries: list[dict[str, Any]], key_prefix: str) -> int:
    db.execute(Artifact.__table__.delete().where(Artifact.run_id == run.id))  # type: ignore[attr-defined]
    for entry in entries:
        db.add(
            Artifact(
                tenant_id=run.tenant_id, run_id=run.id, session_id=run.session_id, workspace_id=run.workspace_id,
                name=entry["name"], size=entry["size"], sha256=entry["sha256"], content_type=entry.get("content_type") or "application/octet-stream",
                change=entry.get("change"),
                storage_key=f"{key_prefix}/{entry['name']}",
            )
        )
    db.flush()
    return len(entries)


def list_artifacts(db: Session, tenant_id: str | uuid.UUID, run_id: str | uuid.UUID) -> list[Artifact]:
    return list(
        db.execute(
            select(Artifact).where(Artifact.run_id == uuid.UUID(str(run_id)), Artifact.tenant_id == uuid.UUID(str(tenant_id))).order_by(Artifact.name)
        ).scalars()
    )


def get_artifact(db: Session, tenant_id: str | uuid.UUID, artifact_id: str | uuid.UUID) -> Artifact | None:
    return db.execute(
        select(Artifact).where(Artifact.id == uuid.UUID(str(artifact_id)), Artifact.tenant_id == uuid.UUID(str(tenant_id)))
    ).scalar_one_or_none()


def latest_session_artifacts(db: Session, tenant_id: str | uuid.UUID, session_id: str | uuid.UUID) -> list[Artifact]:
    """会话工作区里现存的文件：运行从新到旧合并，后一轮写入的版本覆盖前一轮。

    现在每次运行只归档本轮新增或更新的文件；遇到归档了完整清单的旧版本运行，补上它就停，更早的不必再看。
    """
    runs = db.execute(
        select(Run.id, Run.meta).where(Run.session_id == uuid.UUID(str(session_id)), Run.tenant_id == uuid.UUID(str(tenant_id)))
        .order_by(Run.created_at.desc())
    ).all()
    by_run: dict[uuid.UUID, list[Artifact]] = {}
    for artifact in db.execute(select(Artifact).where(Artifact.session_id == uuid.UUID(str(session_id)))).scalars():
        by_run.setdefault(artifact.run_id, []).append(artifact)
    latest: dict[str, Artifact] = {}
    for run_id, meta in runs:
        for artifact in by_run.get(run_id, []):
            latest.setdefault(artifact.name, artifact)
        if "artifact_changes" not in (meta or {}):
            break
    return sorted(latest.values(), key=lambda a: a.name)


def add_session_file(db: Session, *, tenant_id: str | uuid.UUID, session: SessionRow, owner_id: str | uuid.UUID,
                     filename: str, size: int, sha256: str, content_type: str, storage_key: str) -> SessionFile:
    row = SessionFile(
        tenant_id=uuid.UUID(str(tenant_id)), session_id=session.id, workspace_id=session.workspace_id,
        owner_id=uuid.UUID(str(owner_id)), filename=filename, size=size, sha256=sha256, content_type=content_type,
        storage_key=storage_key,
    )
    db.add(row)
    db.flush()
    return row


def list_session_files(db: Session, tenant_id: str | uuid.UUID, session_id: str | uuid.UUID) -> list[SessionFile]:
    return list(
        db.execute(
            select(SessionFile)
            .where(SessionFile.session_id == uuid.UUID(str(session_id)), SessionFile.tenant_id == uuid.UUID(str(tenant_id)))
            .order_by(SessionFile.created_at)
        ).scalars()
    )


def get_session_file(db: Session, tenant_id: str | uuid.UUID, session_id: str | uuid.UUID, file_id: str | uuid.UUID) -> SessionFile | None:
    return db.execute(
        select(SessionFile).where(
            SessionFile.id == uuid.UUID(str(file_id)), SessionFile.session_id == uuid.UUID(str(session_id)),
            SessionFile.tenant_id == uuid.UUID(str(tenant_id)),
        )
    ).scalar_one_or_none()


def delete_session_file(db: Session, row: SessionFile) -> None:
    """删掉一条上传记录。对象存储里的文件由调用方清理；已被运行使用过的文件不允许走到这里。"""
    db.delete(row)
    db.flush()


def run_has_approvals(db: Session, run_id: str | uuid.UUID) -> bool:
    return bool(
        db.execute(select(func.count()).select_from(Approval).where(Approval.run_id == uuid.UUID(str(run_id)))).scalar_one()
    )


# ---------------------------------------------------------------- 用量、预算、工具、审计


def record_usage(db: Session, *, tenant_id: str, run_id: str, session_id: str, model: str, prompt_tokens: int,
                 completion_tokens: int, cache_read_tokens: int = 0,
                 price_input: float | None = None, price_output: float | None = None,
                 pricing: billing.PricingRule | None = None,
                 owner_id: str | uuid.UUID | None = None) -> float:
    """记一条用量并返回费用。

    有计费规则时按官方阶梯价与缓存折扣计算；否则回退到固定单价（默认取平台配置，
    运行选用了自带单价的模型时以该模型为准）。
    """
    settings = get_settings()
    input_price = settings.input_price if price_input is None else price_input
    output_price = settings.output_price if price_output is None else price_output
    prompt_tokens = max(int(prompt_tokens or 0), 0)
    completion_tokens = max(int(completion_tokens or 0), 0)
    cache_read_tokens = max(int(cache_read_tokens or 0), 0)
    rule = pricing or billing.pricing_for_model(model, input_price, output_price)
    cost = billing.compute_cost(prompt_tokens, completion_tokens, cache_read_tokens, rule)
    total_input, _, _ = billing.split_input_tokens(prompt_tokens, cache_read_tokens)
    db.add(
        UsageRecord(
            tenant_id=uuid.UUID(tenant_id), run_id=uuid.UUID(run_id), session_id=uuid.UUID(session_id), model=model,
            owner_id=uuid.UUID(str(owner_id)) if owner_id else None,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            cache_read_tokens=cache_read_tokens, total_tokens=total_input + completion_tokens,
            cost_usd=cost,
        )
    )
    db.flush()
    return cost


def month_spend(db: Session, tenant_id: str | uuid.UUID) -> float:
    value = db.execute(
        text("SELECT COALESCE(SUM(cost_usd), 0) FROM usage_records WHERE tenant_id = :t AND ts >= date_trunc('month', now()) "
             "AND LOWER(model) NOT LIKE 'mock%'"),
        {"t": str(tenant_id)},
    ).scalar_one()
    return float(value)


def get_budget(db: Session, tenant_id: str | uuid.UUID) -> Budget | None:
    return db.execute(select(Budget).where(Budget.tenant_id == uuid.UUID(str(tenant_id)))).scalar_one_or_none()


def budget_exhausted(db: Session, tenant_id: str | uuid.UUID) -> bool:
    """开启了硬停且本月模型花费已达上限：新的运行（手动或自动触发）一律拒绝。"""
    budget = get_budget(db, tenant_id)
    return bool(budget and budget.hard_stop and month_spend(db, tenant_id) >= float(budget.monthly_limit_usd))


def set_budget(db: Session, tenant_id: str | uuid.UUID, monthly_limit_usd: float, hard_stop: bool = True) -> Budget:
    row = get_budget(db, tenant_id)
    if row is None:
        row = Budget(tenant_id=uuid.UUID(str(tenant_id)), monthly_limit_usd=monthly_limit_usd, hard_stop=hard_stop)
        db.add(row)
    else:
        row.monthly_limit_usd = monthly_limit_usd
        row.hard_stop = hard_stop
    db.flush()
    return row


def usage_summary(db: Session, tenant_id: str | uuid.UUID, days: int = 30, owner_id: str | uuid.UUID | None = None) -> dict[str, Any]:
    """按天、按模型的用量。owner_id 给了就只统计这个人的；预算与本月花费始终是整个租户的，因为预算是共用的一份。"""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    owner_filter = " AND owner_id = :o" if owner_id else ""
    params: dict[str, Any] = {"t": str(tenant_id), "since": since}
    if owner_id:
        params["o"] = str(owner_id)
    rows = db.execute(
        text(
            f"""
            SELECT date_trunc('day', ts) AS day, model,
                   SUM(prompt_tokens) AS prompt_tokens, SUM(completion_tokens) AS completion_tokens, SUM(cost_usd) AS cost
            FROM usage_records WHERE tenant_id = :t AND ts >= :since{owner_filter}
              AND LOWER(model) NOT LIKE 'mock%'
            GROUP BY 1, 2 ORDER BY 1
            """
        ),
        params,
    ).all()
    by_day: dict[str, dict[str, float]] = {}
    for day, model, pt, ct, cost in rows:
        key = day.strftime("%Y-%m-%d")
        bucket = by_day.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "models": {}})
        bucket["prompt_tokens"] += int(pt or 0)
        bucket["completion_tokens"] += int(ct or 0)
        bucket["cost_usd"] += float(cost or 0)
        bucket["models"][model] = bucket["models"].get(model, 0) + int(pt or 0) + int(ct or 0)
    totals_stmt = (
        select(func.count(UsageRecord.id), func.coalesce(func.sum(UsageRecord.total_tokens), 0), func.coalesce(func.sum(UsageRecord.cost_usd), 0))
        .where(UsageRecord.tenant_id == uuid.UUID(str(tenant_id)), UsageRecord.ts >= since,
               func.lower(UsageRecord.model).notlike("mock%"))
    )
    if owner_id:
        totals_stmt = totals_stmt.where(UsageRecord.owner_id == uuid.UUID(str(owner_id)))
    totals = db.execute(totals_stmt).one()
    owner_clause = " AND u.owner_id = :o" if owner_id else ""
    model_rows = db.execute(
        text(
            f"""
            SELECT u.model, COUNT(*) AS requests,
                   COALESCE(SUM(u.prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(u.completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(u.cost_usd), 0) AS cost,
                   COUNT(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM runs r WHERE r.id = u.run_id)) AS orphan_requests,
                   COALESCE(SUM(u.total_tokens) FILTER (WHERE NOT EXISTS (SELECT 1 FROM runs r WHERE r.id = u.run_id)), 0) AS orphan_tokens
            FROM usage_records u WHERE u.tenant_id = :t AND u.ts >= :since{owner_clause}
              AND LOWER(u.model) NOT LIKE 'mock%'
            GROUP BY u.model ORDER BY SUM(u.total_tokens) DESC
            """
        ),
        params,
    ).all()
    by_model = [
        {"model": model, "requests": int(requests or 0), "prompt_tokens": int(prompt or 0),
         "completion_tokens": int(completion or 0), "tokens": int(prompt or 0) + int(completion or 0),
         "cost_usd": float(cost or 0), "orphan_requests": int(orphan_requests or 0),
         "orphan_tokens": int(orphan_tokens or 0)}
        for model, requests, prompt, completion, cost, orphan_requests, orphan_tokens in model_rows
    ]
    return {
        "scope": "me" if owner_id else "all",
        "currency": "CNY",
        "requests": int(totals[0] or 0),
        "total_tokens": int(totals[1] or 0),
        "cost_usd": float(totals[2] or 0),
        "month_cost_usd": month_spend(db, tenant_id),
        "by_day": [{"day": k, **v} for k, v in sorted(by_day.items())],
        "by_model": by_model,
        "unattributed": {
            "requests": sum(item["orphan_requests"] for item in by_model),
            "tokens": sum(item["orphan_tokens"] for item in by_model),
        },
    }


def list_audit(db: Session, tenant_id: str | uuid.UUID, *, limit: int = 100, before_id: int | None = None) -> list[AuditLog]:
    """审计列表按 ID 倒序翻页（before_id）。"""
    stmt = select(AuditLog).where(AuditLog.tenant_id == uuid.UUID(str(tenant_id)))
    if before_id:
        stmt = stmt.where(AuditLog.id < before_id)
    return list(db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit)).scalars())
