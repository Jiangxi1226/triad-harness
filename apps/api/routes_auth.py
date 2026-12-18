"""认证路由：邮箱与口令的本地账号。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request, Response

from agentplatform import repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.db import db_session
from agentplatform.rbac import ROLE_POLICIES
from agentplatform.security import consteq, issue_token, new_csrf_token, parse_token, verify_password

from .deps import ApiError, Principal, authenticate, bearer_token, client_ip

router = APIRouter(prefix="/v1/auth", tags=["auth"])


def _set_session_cookies(response: Response, token: str) -> dict[str, Any]:
    settings = get_settings()
    secure = settings.cookie_secure
    csrf = new_csrf_token()
    response.set_cookie(settings.auth_cookie_name, token, max_age=settings.auth_session_ttl_minutes * 60, httponly=True,
                        samesite="lax", secure=secure, path="/")
    response.set_cookie(f"{settings.auth_cookie_name}_csrf", csrf, max_age=settings.auth_session_ttl_minutes * 60, httponly=False,
                        samesite="lax", secure=secure, path="/")
    return {"csrf_token": csrf}


def principal_payload(principal: Principal) -> dict[str, Any]:
    return {
        "user_id": principal.user_id, "email": principal.email, "display_name": principal.display_name,
        "tenant_id": principal.tenant_id, "tenant_slug": principal.tenant_slug, "tenant_name": principal.tenant_name,
        "role": principal.role, "memberships": principal.memberships,
    }


def _issue_for(principal: Principal, tenant_id: str) -> str:
    settings = get_settings()
    return issue_token(settings.resolve_secret_key(), user_id=principal.user_id, tenant_id=tenant_id,
                       ttl_minutes=settings.auth_session_ttl_minutes)


def _revoke_current_token(db, request: Request) -> None:  # noqa: ANN001
    """把当前请求携带的令牌记入撤销表：登出或切换租户后旧令牌立即失效。"""
    settings = get_settings()
    payload = parse_token(settings.resolve_secret_key(), request.cookies.get(settings.auth_cookie_name) or bearer_token(request))
    if payload:
        repo.revoke_token(db, jti=str(payload["jti"]), user_id=payload["sub"], tenant_id=payload["tid"],
                          expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc))


logger = logging.getLogger(__name__)


def _audit_login_event(db, email: str, user, action: str, ip: str, detail: dict[str, Any]) -> None:  # noqa: ANN001
    """登录类安全事件写进该账号所在租户的审计记录；账号不存在或不属于任何租户时无处可写，只记应用日志。"""
    memberships = repo.memberships_of(db, user.id) if user is not None else []
    if not memberships:
        logger.warning("%s email=%s ip=%s（没有租户上下文，未写入审计）", action, email[:64], ip)
        return
    failed = action != "auth.login"
    audit(db, tenant_id=memberships[0]["tenant_id"], action=action, resource_type="user",
          resource_id=str(user.id) if user is not None else email[:64],
          actor_id=str(user.id) if user is not None else None, actor_type="anonymous" if failed else "user", ip=ip, detail=detail)


@router.post("/login")
def login(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
    email = str(body.get("email") or "").strip().lower()
    password = str(body.get("password") or "")
    ip = client_ip(request)
    agent = {"user_agent": request.headers.get("user-agent", "")[:200], "method": "local"}
    # 认证失败要先落审计再抛错：会话块在异常时会回滚，审计就写不进去
    failure: ApiError | None = None
    principal: Principal | None = None
    with db_session(admin=True) as db:
        user = repo.find_user_by_email(db, email)
        ok = verify_password(password, user.password_hash if user else None)
        if user is None or not ok or not user.is_active:
            # 认证失败落审计；对外不区分「账号不存在」与「口令错误」
            _audit_login_event(db, email, user, "auth.login_failed", ip, agent)
            failure = ApiError(401, "invalid_credentials", "邮箱或口令不正确")
        else:
            memberships = repo.memberships_of(db, user.id)
            wanted = str(body.get("tenant_id") or "")
            tenant_id = next((m["tenant_id"] for m in memberships if m["tenant_id"] == wanted),
                             memberships[0]["tenant_id"] if memberships else "")
            if not tenant_id:
                failure = ApiError(403, "forbidden", "账号未加入任何租户")
            else:
                principal = Principal(
                    user_id=str(user.id), email=user.email, display_name=user.display_name, tenant_id=tenant_id,
                    tenant_slug=next(m["tenant_slug"] for m in memberships if m["tenant_id"] == tenant_id),
                    tenant_name=next(m["tenant_name"] for m in memberships if m["tenant_id"] == tenant_id), memberships=memberships,
                )
                _audit_login_event(db, email, user, "auth.login", ip, agent)
    if failure is not None or principal is None:
        raise failure or ApiError(403, "forbidden", "账号未加入任何租户")
    cookies = _set_session_cookies(response, _issue_for(principal, principal.tenant_id))
    return {"user": principal_payload(principal), **cookies}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, Any]:
    settings = get_settings()
    principal = authenticate(request)
    with db_session(admin=True) as db:
        _revoke_current_token(db, request)
        if principal:
            audit(db, tenant_id=principal.tenant_id, action="auth.logout", resource_type="user", resource_id=principal.user_id,
                  actor_id=principal.user_id, actor_type="user", ip=client_ip(request))
    for name in (settings.auth_cookie_name, f"{settings.auth_cookie_name}_csrf"):
        response.delete_cookie(name, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    principal = authenticate(request)
    if principal is None:
        raise ApiError(401, "unauthorized", "未登录或会话已过期")
    return {
        "user": principal_payload(principal),
        "permissions": {role: [f"{obj}:{act}" for obj, act in rules] for role, rules in ROLE_POLICIES.items()},
        "csrf_token": request.cookies.get(f"{get_settings().auth_cookie_name}_csrf"),
    }


@router.post("/switch-tenant")
def switch_tenant(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
    principal = authenticate(request)
    if principal is None:
        raise ApiError(401, "unauthorized", "未登录或会话已过期")
    settings = get_settings()
    if request.cookies.get(settings.auth_cookie_name) and not consteq(
        request.headers.get("x-csrf-token"), request.cookies.get(f"{settings.auth_cookie_name}_csrf")
    ):
        raise ApiError(403, "forbidden", "CSRF 校验失败")
    tenant_id = str(body.get("tenant_id") or "")
    target = next((m for m in principal.memberships if m["tenant_id"] == tenant_id), None)
    if target is None:
        with db_session(admin=True) as db:
            memberships = repo.memberships_of(db, principal.user_id, tenant_id)
        if not memberships:
            raise ApiError(403, "forbidden", "不属于该租户")
        principal.memberships = memberships
        target = memberships[0]
    previous_tenant = principal.tenant_id
    principal.tenant_id, principal.tenant_slug, principal.tenant_name = target["tenant_id"], target["tenant_slug"], target["tenant_name"]
    with db_session(admin=True) as db:
        _revoke_current_token(db, request)  # 旧令牌只对应旧租户，切换后不再可用
        audit(db, tenant_id=tenant_id, action="auth.switch_tenant", resource_type="user", resource_id=principal.user_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"from": previous_tenant})
    cookies = _set_session_cookies(response, _issue_for(principal, tenant_id))
    return {"user": principal_payload(principal), **cookies}
