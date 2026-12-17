"""请求上下文：认证（Cookie 会话）、租户绑定、角色授权、序列化。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from sqlalchemy import select

from agentplatform import repo
from agentplatform.config import get_settings
from agentplatform.contracts import error_body
from agentplatform.db import db_session
from agentplatform.models import Approval, Artifact, Run, Session as SessionRow
from agentplatform.rbac import permitted
from agentplatform.security import consteq, parse_token


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def body(self, request_id: str | None = None) -> dict[str, Any]:
        return error_body(self.code, self.message, request_id=request_id, details=self.details)


@dataclass
class Principal:
    user_id: str
    email: str
    display_name: str
    tenant_id: str
    tenant_slug: str
    tenant_name: str
    memberships: list[dict[str, Any]] = field(default_factory=list)

    @property
    def role(self) -> str | None:
        tenant_wide = [m["role"] for m in self.memberships if not m.get("workspace_id")]
        if tenant_wide:
            return tenant_wide[0]
        return self.memberships[0]["role"] if self.memberships else None


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    return header[7:] if header.lower().startswith("bearer ") else None


def client_ip(request: Request) -> str:
    """客户端 IP。只有配置了可信代理层数（PLATFORM_TRUSTED_PROXY_HOPS）才采信 X-Forwarded-For，
    取倒数第 N 个地址；直接对外或链路长度不符时用对端地址，避免请求头被伪造。"""
    peer = (request.client.host if request.client else "")[:64]
    hops = get_settings().trusted_proxy_hops
    if hops <= 0:
        return peer
    forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if len(forwarded) < hops:
        return peer
    return forwarded[-hops][:64]


def authenticate(request: Request) -> Principal | None:
    """会话令牌在 HttpOnly Cookie 里（BFF 模式）；也接受 Bearer，供脚本与测试使用。

    令牌是无状态 JWT；登出或切换租户时会把 jti 记入撤销表，这里统一检查。
    """
    settings = get_settings()
    token = request.cookies.get(settings.auth_cookie_name) or bearer_token(request)
    payload = parse_token(settings.resolve_secret_key(), token)
    if not payload:
        return None
    with db_session(admin=True) as db:
        if repo.is_token_revoked(db, payload.get("jti")):
            return None
        user = repo.get_user(db, payload["sub"])
        if user is None or not user.is_active:
            return None
        memberships = repo.memberships_of(db, user.id, payload["tid"])
        if not memberships:
            return None
        tenant = repo.get_tenant(db, payload["tid"])
        if tenant is None:
            return None
        return Principal(
            user_id=str(user.id), email=user.email, display_name=user.display_name,
            tenant_id=str(tenant.id), tenant_slug=tenant.slug, tenant_name=tenant.name, memberships=memberships,
        )


MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


async def require_user(request: Request):
    """会话令牌在 HttpOnly Cookie 里（BFF 模式）；也接受 Bearer，供脚本与测试使用。

    认证通过后把租户绑定到当前请求上下文：之后所有数据库事务都会写入行级安全变量。
    """
    from fastapi.concurrency import run_in_threadpool

    from agentplatform.db import reset_current_tenant, set_current_tenant

    principal = await run_in_threadpool(authenticate, request)
    if principal is None:
        raise ApiError(401, "unauthorized", "未登录或会话已过期")
    settings = get_settings()
    if request.method in MUTATING and request.cookies.get(settings.auth_cookie_name):
        # 双提交 Cookie：浏览器端脚本必须带上与 Cookie 相同的随机值，阻止跨站伪造
        if not consteq(request.headers.get("x-csrf-token"), request.cookies.get(f"{settings.auth_cookie_name}_csrf")):
            raise ApiError(403, "forbidden", "CSRF 校验失败")
    token = set_current_tenant(principal.tenant_id)
    request.state.principal = principal
    try:
        yield principal
    finally:
        reset_current_tenant(token)


def authorize(principal: Principal, obj: str, act: str, workspace_id: str | None = None) -> None:
    if not permitted(principal.memberships, obj, act, workspace_id):
        raise ApiError(403, "forbidden", f"没有权限：{obj}.{act}")


def require_owner_or_admin(principal: Principal, owner_id: uuid.UUID, what: str) -> None:
    """整理、删除、取消这类带破坏性的操作只允许资源所有者或租户管理员。"""
    if owner_id != uuid.UUID(principal.user_id) and principal.role != "admin":
        raise ApiError(403, "forbidden", f"只能操作自己的{what}")


def can_view_owned(principal: Principal, db, *, owner_id: uuid.UUID, run_id: str | None = None) -> bool:  # noqa: ANN001
    """按账号隔离：会话、运行、产物只有本人和管理员能看，每个账号看到的是自己的一份。

    审批是例外：有权看审批的人（审批人）要能看懂一条运行再决断，所以产生过审批的运行对他们是可见的。
    """
    if str(owner_id) == principal.user_id or principal.role == "admin":
        return True
    if run_id is not None and permitted(principal.memberships, "approvals", "read"):
        return repo.run_has_approvals(db, run_id)
    return False


def can_view_all(principal: Principal, all_perm: tuple[str, str] | None = None) -> bool:
    """能否查看全部成员的记录：管理员始终可以；all_perm 给了就放宽到有这项权限的角色（如审批人看整个组织的用量）。"""
    return principal.role == "admin" or bool(all_perm and permitted(principal.memberships, *all_perm))


def owner_scope(principal: Principal, scope: str | None, *, all_perm: tuple[str, str] | None = None) -> str | None:
    """列表与统计默认只看当前账号自己的；scope=all 看全部成员的（需要 can_view_all）。返回用来过滤的 owner_id，None 表示不过滤。"""
    if scope in (None, "me"):
        return principal.user_id
    if scope == "all":
        if not can_view_all(principal, all_perm):
            raise ApiError(403, "forbidden", "没有权限查看全部成员的记录")
        return None
    raise ApiError(400, "validation_error", "scope 只能是 me 或 all")


def uuid_or_404(value: Any, what: str) -> uuid.UUID:
    """把外部传入的标识规范成 UUID；格式不合法视为资源不存在，而不是抛 500。"""
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ApiError(404, "not_found", f"{what}不存在") from exc


def load_run(db, principal: Principal, run_id: str, *, act: str, private: bool = False) -> Run:  # noqa: ANN001
    run = repo.get_run(db, principal.tenant_id, uuid_or_404(run_id, "运行"))
    if run is None:
        raise ApiError(404, "not_found", "运行不存在")
    authorize(principal, "runs", act, str(run.workspace_id))
    if private and not can_view_owned(principal, db, owner_id=run.owner_id, run_id=str(run.id)):
        raise ApiError(404, "not_found", "运行不存在")
    return run


def load_session(db, principal: Principal, session_id: str, *, act: str, private: bool = False) -> SessionRow:  # noqa: ANN001
    row = repo.get_session_row(db, principal.tenant_id, uuid_or_404(session_id, "会话"))
    if row is None:
        raise ApiError(404, "not_found", "会话不存在")
    authorize(principal, "sessions", act, str(row.workspace_id))
    if private and not can_view_owned(principal, db, owner_id=row.owner_id):
        raise ApiError(404, "not_found", "会话不存在")
    return row


def load_approval(db, principal: Principal, approval_id: str, *, act: str) -> Approval:  # noqa: ANN001
    row = repo.get_approval(db, principal.tenant_id, uuid_or_404(approval_id, "审批"))
    if row is None:
        raise ApiError(404, "not_found", "审批不存在")
    authorize(principal, "approvals", act, str(row.workspace_id))
    return row


def load_artifact(db, principal: Principal, artifact_id: str) -> Artifact:  # noqa: ANN001
    row = repo.get_artifact(db, principal.tenant_id, uuid_or_404(artifact_id, "产物"))
    if row is None:
        raise ApiError(404, "not_found", "产物不存在")
    authorize(principal, "artifacts", "download", str(row.workspace_id))
    run = repo.get_run(db, principal.tenant_id, str(row.run_id))
    if run is None or not can_view_owned(principal, db, owner_id=run.owner_id, run_id=str(run.id)):
        raise ApiError(404, "not_found", "产物不存在")
    return row


# ---------------------------------------------------------------- 序列化


def iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def run_dict(run: Run, *, artifact_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(run.id), "session_id": str(run.session_id), "workspace_id": str(run.workspace_id),
        "owner_id": str(run.owner_id), "runtime": run.runtime, "kind": run.kind, "scenario": run.scenario,
        "sandbox": run.sandbox, "status": run.status, "input": run.input, "error": run.error,
        "cancel_requested": run.cancel_requested, "event_seq": run.event_seq, "tool_calls": run.tool_calls,
        "artifact_count": artifact_count, "artifact_digest": run.artifact_digest, "event_digest": run.event_digest,
        "meta": run.meta or {}, "created_at": iso(run.created_at), "started_at": iso(run.started_at),
        "finished_at": iso(run.finished_at),
    }


def session_dict(row: SessionRow, *, last_status: str | None = None, run_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id), "workspace_id": str(row.workspace_id), "owner_id": str(row.owner_id), "runtime": row.runtime,
        "title": row.title, "kind": row.kind, "meta": row.meta or {}, "last_status": last_status, "run_count": run_count,
        "pinned_at": iso(row.pinned_at), "archived_at": iso(row.archived_at),
        "created_at": iso(row.created_at), "updated_at": iso(row.updated_at),
    }


def approval_dict(row: Approval, *, run_status: str | None = None, session_title: str | None = None,
                  allowed_decisions: list[str] | None = None, runtime: str | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id), "run_id": str(row.run_id), "session_id": str(row.session_id), "workspace_id": str(row.workspace_id),
        "title": row.title, "summary": row.summary, "status": row.status, "decision": row.decision, "edited_action": row.edited_action,
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "note": row.note, "created_at": iso(row.created_at), "decided_at": iso(row.decided_at), "expires_at": iso(row.expires_at),
        "run_status": run_status, "session_title": session_title, "allowed_decisions": allowed_decisions or [], "runtime": runtime,
    }


def artifact_dict(row: Artifact) -> dict[str, Any]:
    return {
        "id": str(row.id), "run_id": str(row.run_id), "session_id": str(row.session_id), "name": row.name, "size": row.size,
        "sha256": row.sha256, "content_type": row.content_type, "change": row.change, "created_at": iso(row.created_at),
        "download_url": f"/v1/artifacts/{row.id}/download", "content_url": f"/v1/artifacts/{row.id}/content",
    }


def event_dict(ev: Any) -> dict[str, Any]:
    return {"seq": ev.seq, "kind": ev.kind, "ts": ev.ts, "agent": ev.agent, "title": ev.title, "body": ev.body, "data": ev.data or {}}


def last_status_for_runs(db, tenant_id: str, session_ids: list[uuid.UUID]) -> dict[str, tuple[str, int]]:  # noqa: ANN001
    if not session_ids:
        return {}
    rows = db.execute(
        select(Run.session_id, Run.status, Run.created_at).where(Run.tenant_id == uuid.UUID(tenant_id), Run.session_id.in_(session_ids))
    ).all()
    counts: dict[str, int] = {}
    latest: dict[str, Any] = {}
    for sid, status, created in rows:
        counts[str(sid)] = counts.get(str(sid), 0) + 1
        if str(sid) not in latest or created > latest[str(sid)][1]:
            latest[str(sid)] = (status, created)
    return {sid: (latest[sid][0], counts[sid]) for sid in latest}
