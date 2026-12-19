"""MCP 工具网关：办公、企业与代码工作流工具的统一入口。

Worker 代表某次运行、带短期令牌来访（见 agentplatform.gwauth）。网关在转发前完成鉴权、
单次运行调用上限、超时与结果大小限制，并把每次调用写入 tool_calls 与审计记录。
未配置真实上游时，使用 agent-arena 的办公 QA 与企业系统替身（进程内调用，不出网）。

  python services/mcp-gateway/app.py [--host 127.0.0.1] [--port 8810]

路径：/office/mcp、/corp/mcp、/harness/mcp、/web/mcp、/healthz
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import copy
import logging
import os
import re
import sys
import time
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.server import create_proxy
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token, get_http_headers
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.server.providers.proxy import ProxyClient
from fastmcp.tools import ToolResult
from sqlalchemy import func, select
from starlette.applications import Starlette
from starlette.middleware import Middleware as StarletteMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages" / "core"))

from agentplatform import __version__, blueprint  # noqa: E402
from agentplatform.audit import audit  # noqa: E402
from agentplatform.config import get_settings  # noqa: E402
from agentplatform.db import db_session, tenant_scope  # noqa: E402
from agentplatform.gwauth import verify_tool_token  # noqa: E402
from agentplatform.models import HarnessLog, Run, ToolCall  # noqa: E402
from agentplatform.redact import redact  # noqa: E402
from agentplatform import path_safety  # noqa: E402

logger = logging.getLogger("mcp-gateway")

GROUPS = ("office", "corp", "harness", "web", "visual", "interaction", "finance")
GROUP_LABELS = {"office": "办公文档校验", "corp": "企业系统", "harness": "代码工作流", "web": "联网搜索",
                "visual": "视觉校验", "interaction": "用户交互", "finance": "金融数据（天罡）"}
MAX_ERROR = 2000
TRUNCATION_NOTE = "\n\n[结果超过网关的大小上限（{max_bytes} 字节），已截断。请缩小查询范围或分批获取。]"
TRUNCATED_MESSAGE = "结果超过网关的大小上限，已截断"
AUDIT_FAILED = "审计写入失败，本次调用结果未返回"
RATE_LIMIT_QPS = float(os.getenv("MCP_GATEWAY_QPS", "10") or 10)
RATE_LIMIT_BURST = float(os.getenv("MCP_GATEWAY_BURST", "20") or 20)
TOOLS_CACHE_TTL = 300.0
_TRACEPARENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("mcp_traceparent", default=None)
_TRACEPARENT_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")


def new_traceparent() -> str:
    """生成 W3C traceparent 头。"""
    return f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-01"


def _extract_traceparent() -> str:
    try:
        headers = get_http_headers(include={"traceparent"})
    except Exception:  # noqa: BLE001 - 无请求上下文时生成新的
        headers = {}
    value = str((headers or {}).get("traceparent") or "").strip().lower()
    return value if _TRACEPARENT_RE.match(value) else new_traceparent()


async def _inject_traceparent(request: Any) -> None:
    """把当前调用的 traceparent 透传到上游 HTTP 请求。"""
    traceparent = _TRACEPARENT.get()
    if traceparent and "traceparent" not in request.headers:
        request.headers["traceparent"] = traceparent


class ToolTokenVerifier(TokenVerifier):
    """校验 Worker 签发的运行级工具令牌（HS256）。"""

    def __init__(self) -> None:
        super().__init__()
        self._secret = get_settings().resolve_secret_key()

    async def verify_token(self, token: str) -> AccessToken | None:
        claims = verify_tool_token(self._secret, token)
        if claims is None:
            return None
        return AccessToken(token=token, client_id=str(claims["tid"]), scopes=[str(s) for s in claims.get("scp") or []],
                           expires_at=claims.get("exp"), claims=claims)


def _claims(secret: str) -> dict[str, Any] | None:
    """当前请求的令牌声明：优先取认证层已验证的令牌，其次重新校验 Authorization 头。"""
    try:
        token = get_access_token()
        if token is not None and token.claims:
            return token.claims
    except Exception:  # noqa: BLE001 - 没有请求上下文时退回到请求头
        pass
    header = get_http_headers(include={"authorization"}).get("authorization", "")
    if header.lower().startswith("bearer "):
        return verify_tool_token(secret, header[7:])
    return None


def measure(result: ToolResult) -> int:
    return len(result.model_dump_json(exclude_none=True).encode("utf-8"))


def truncated_result(result: ToolResult, max_bytes: int) -> ToolResult:
    """超出上限的结果只保留开头一段文本，并按错误结果返回。

    工具声明了输出 schema 时，客户端会校验结构化内容；被截断的内容无法满足 schema，
    所以这里返回 is_error（客户端对错误结果不做 schema 校验），让模型知道结果不完整。
    """
    first = next((block.text for block in result.content if isinstance(block, mt.TextContent)), "")
    note = TRUNCATION_NOTE.format(max_bytes=max_bytes)
    budget = max(max_bytes - len(note.encode("utf-8")), 1)
    head = first.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
    return ToolResult(content=[mt.TextContent(type="text", text=head + note)], is_error=True)


def error_result(text: str) -> ToolResult:
    return ToolResult(content=[mt.TextContent(type="text", text=text)], is_error=True)


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# ---------------------------------------------------------------- 记录


def _record(tid: str, rid: str, group: str, name: str, args: dict[str, Any], action: str, status: str,
            duration_ms: int, result_size: int, truncated: bool, error: str | None,
            traceparent: str | None = None) -> None:
    """落 tool_calls 与审计记录。写不进去就抛错：调用方据此拒绝返回结果（fail closed）。"""
    tool = f"{group}.{name}"
    with tenant_scope(tid), db_session() as db:
        run_id = uuid.UUID(rid) if rid else None
        owner = (
            db.execute(select(Run.session_id, Run.owner_id).where(Run.id == run_id)).first() if run_id else None
        )
        session_id, owner_id = (owner.session_id, owner.owner_id) if owner else (None, None)
        db.add(ToolCall(
            tenant_id=uuid.UUID(tid), run_id=run_id, session_id=session_id, owner_id=owner_id, tool=tool,
            args=redact(args),
            status=status, duration_ms=duration_ms, result_size=result_size, truncated=truncated,
            error=(error or "")[:MAX_ERROR] or None,
        ))
        audit(db, tenant_id=tid, action=action, resource_type="tool", resource_id=tool, actor_id=rid or None,
              actor_type="worker", detail={"run_id": rid or None, "status": status, "duration_ms": duration_ms,
                                           "result_size": result_size, "truncated": truncated, "error": error,
                                           "traceparent": traceparent})


def _count_calls(tid: str, rid: str) -> int:
    with tenant_scope(tid), db_session() as db:
        stmt = select(func.count()).select_from(ToolCall).where(ToolCall.run_id == uuid.UUID(rid))
        return int(db.execute(stmt).scalar_one())


def _gateway_log(tid: str, rid: str, *, group: str, name: str = "", event: str = "call", decision: str = "ok",
                 reason: str = "", detail: dict[str, Any] | None = None) -> None:
    """写入 category=gateway 的 HarnessLog，供蓝图 obs_metrics 统计 MCP 调用/错误/429。"""
    tid_uuid = uuid.UUID(tid) if tid else None
    if tid_uuid is None:
        return
    try:
        with tenant_scope(str(tid_uuid)), db_session() as db:
            db.add(HarnessLog(
                tenant_id=tid_uuid, run_id=uuid.UUID(rid) if rid else None, category="gateway",
                name=(name or group)[:200], event=event[:64], decision=decision[:32],
                reason=(reason or "")[:4000], detail=detail or {},
            ))
    except Exception:  # noqa: BLE001 - 统计日志失败不影响主流程
        logger.exception("网关日志写入失败：%s.%s", group, name)


def _log_tools_list(tid: str, group: str, tools: list[dict[str, Any]]) -> None:
    """记录上游 tools/list 真实 schema，供蓝图缓存到 mcp_tools_cache。"""
    tid_uuid = uuid.UUID(tid) if tid else None
    if tid_uuid is None:
        return
    with tenant_scope(str(tid_uuid)), db_session() as db:
        db.add(HarnessLog(
            tenant_id=tid_uuid, category="gateway_tool", name=group, event="tools/list", decision="ok",
            detail={"tools": tools},
        ))


def _serialize_tools(tools: list[Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for tool in tools or []:
        tname = str(getattr(tool, "name", "") or "")
        if not tname:
            continue
        schema = getattr(tool, "parameters", None)
        if not isinstance(schema, dict):
            schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
        if not isinstance(schema, dict) or not schema:
            schema = {"type": "object", "properties": {}}
        schema = copy.deepcopy(schema)
        if schema.get("type") == "object" and "additionalProperties" not in schema:
            schema["additionalProperties"] = False
        items.append({
            "name": tname, "description": str(getattr(tool, "description", "") or ""), "inputSchema": schema,
        })
    return items


# ---------------------------------------------------------------- 限流


class TokenBucketLimiter:
    """按工具组（server）维度的 QPS 令牌桶。"""

    def __init__(self, rate: float | None = None, burst: float | None = None) -> None:
        self.rate = float(rate if rate is not None else RATE_LIMIT_QPS)
        self.burst = float(burst if burst is not None else RATE_LIMIT_BURST)
        self._buckets: dict[str, dict[str, float]] = {}
        self._lock = asyncio.Lock()

    async def allow(self, key: str) -> bool:
        async with self._lock:
            now = time.monotonic()
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = {"tokens": self.burst, "ts": now}
                self._buckets[key] = bucket
            elapsed = max(0.0, now - bucket["ts"])
            bucket["tokens"] = min(self.burst, bucket["tokens"] + elapsed * self.rate)
            bucket["ts"] = now
            if bucket["tokens"] >= 1.0:
                bucket["tokens"] -= 1.0
                return True
            return False


RATE_LIMITER = TokenBucketLimiter()
_TOOLS_CACHE: dict[str, dict[str, Any]] = {}


def _claims_from_scope(scope: dict[str, Any]) -> tuple[str, str]:
    """限流中间件里尽力解析令牌声明（用于记录 429 日志的租户与运行）。"""
    try:
        headers: dict[str, str] = {}
        for key, value in scope.get("headers") or []:
            k = key.decode("latin-1") if isinstance(key, bytes) else str(key)
            v = value.decode("latin-1") if isinstance(value, bytes) else str(value)
            headers[k.lower()] = v
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            claims = verify_tool_token(get_settings().resolve_secret_key(), auth[7:])
            if claims:
                return str(claims.get("tid") or ""), str(claims.get("rid") or "")
    except Exception:  # noqa: BLE001
        pass
    return "", ""


class RateLimitMiddleware:
    """按 /{group}/mcp 路径的工具组令牌桶限流，超限返回 HTTP 429。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        group = path.strip("/").split("/", 1)[0]
        if group in GROUPS and not await RATE_LIMITER.allow(group):
            tid, rid = await asyncio.to_thread(_claims_from_scope, scope)
            await asyncio.to_thread(
                _gateway_log, tid, rid, group=group, event="rate_limit", decision="429",
                reason=f"工具组 {group} 超过 QPS 限流阈值",
                detail={"path": path, "qps": RATE_LIMITER.rate, "burst": RATE_LIMITER.burst},
            )
            response = JSONResponse(
                {"error": {"code": "rate_limited", "message": f"工具组 {group} 超过限流阈值，请稍后重试"}},
                status_code=429,
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------- 策略中间件


_BREAKER: dict[str, dict[str, float]] = {}
_SERVER_HEALTH: dict[str, dict[str, Any]] = {}
BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN_S = 30.0
RETRY_MAX = 2


def _server_key(group: str) -> str:
    """熔断/健康按 (group, upstream_url 或命令) 细化，不同上游互不影响。"""
    configured = get_settings().mcp_upstreams or {}
    spec = configured.get(group)
    if isinstance(spec, dict) and spec:
        target = str(spec.get("url") or spec.get("command") or "upstream")
        return f"{group}:{target}"
    return f"{group}:embedded"


def _health_entry(key: str, group: str) -> dict[str, Any]:
    entry = _SERVER_HEALTH.get(key)
    if entry is None:
        upstream = key.split(":", 1)[1] if ":" in key else ""
        entry = {"group": group, "upstream": upstream, "ok": True, "consecutive_failures": 0,
                 "last_error": "", "last_ok_ts": 0.0, "last_fail_ts": 0.0}
        _SERVER_HEALTH[key] = entry
    return entry


def server_health() -> list[dict[str, Any]]:
    """每个工具组上游的连接/熔断状态，供 /healthz 返回。"""
    configured = get_settings().mcp_upstreams or {}
    now = time.time()
    out: list[dict[str, Any]] = []
    for group in GROUPS:
        key = _server_key(group)
        spec = configured.get(group)
        entry = _health_entry(key, group)
        breaker = _BREAKER.get(key) or {"failures": 0.0, "open_until": 0.0}
        open_until = float(breaker.get("open_until") or 0.0)
        out.append({
            "group": group, "mode": "proxy" if spec else "embedded",
            "upstream": str(spec.get("url") or spec.get("command") or "upstream")
            if isinstance(spec, dict) and spec else "embedded",
            "ok": bool(entry.get("ok", True)) and open_until <= now,
            "consecutive_failures": int(entry.get("consecutive_failures") or 0),
            "last_error": entry.get("last_error") or "",
            "last_ok_ts": entry.get("last_ok_ts") or None,
            "last_fail_ts": entry.get("last_fail_ts") or None,
            "breaker": {
                "open": open_until > now, "open_until": open_until or None,
                "failures": int(breaker.get("failures") or 0),
                "cooldown_remaining_s": round(max(0.0, open_until - now), 2),
            },
        })
    return out


class GatewayMiddleware(Middleware):
    """单个工具组的策略：授权范围 → 单次运行上限 → 熔断/重试 → 超时 → 结果大小，全程落审计。"""

    def __init__(self, group: str) -> None:
        super().__init__()
        self.group = group
        self.server_key = _server_key(group)
        self.settings = get_settings()
        self._secret = self.settings.resolve_secret_key()
        self.timeout = (self.settings.mcp_harness_timeout_seconds if group == "harness"
                        else self.settings.mcp_web_timeout_seconds if group == "web"
                        else self.settings.mcp_finance_timeout_seconds if group == "finance"
                        else self.settings.mcp_tool_timeout_seconds)

    async def on_list_tools(self, context: MiddlewareContext, call_next):  # noqa: ANN001, ANN201
        claims = _claims(self._secret)
        if claims and self.group not in (claims.get("scp") or []):
            return []
        now = time.time()
        cache = _TOOLS_CACHE.get(self.group)
        if cache and now - float(cache.get("ts") or 0) <= TOOLS_CACHE_TTL:
            return cache["tools"]
        tools = await call_next(context)
        payload = _serialize_tools(list(tools or []))
        _TOOLS_CACHE[self.group] = {"ts": now, "tools": tools, "payload": payload}
        if claims:
            try:
                await asyncio.to_thread(_log_tools_list, str(claims.get("tid") or ""), self.group, payload)
            except Exception:  # noqa: BLE001 - tools/list 日志失败不影响返回
                logger.exception("tools/list 日志写入失败：%s", self.group)
        return tools

    async def on_notification(self, context: MiddlewareContext, call_next):  # noqa: ANN001, ANN201
        """透传进度/取消通知：notifications/progress、notifications/cancelled。"""
        message = getattr(context, "message", None)
        method = str(getattr(message, "method", "") or "")
        if method in ("notifications/progress", "notifications/cancelled"):
            params = getattr(message, "params", None)
            logger.debug("透传 MCP 通知 %s params=%s", method, params)
            try:
                return await call_next(context)
            except Exception:  # noqa: BLE001 - 无下游消费方时忽略通知
                return None
        return await call_next(context)

    async def on_call_tool(self, context: MiddlewareContext, call_next) -> ToolResult:  # noqa: ANN001
        traceparent = _extract_traceparent()
        token = _TRACEPARENT.set(traceparent)
        roots_token = None
        if self.group in ("office", "visual", "harness", "interaction"):
            claims = _claims(self._secret)
            if claims is not None:
                try:
                    roots = await asyncio.to_thread(
                        blueprint.gateway_workspace_roots, str(claims.get("tid") or ""), str(claims.get("rid") or ""))
                    if roots:
                        roots_token = path_safety.set_allowed_roots(roots)
                except Exception:  # noqa: BLE001 - 计算失败时走 path_safety 默认根目录
                    logger.exception("计算工具工作区根目录失败：%s", self.group)
        try:
            return await self._call_tool(context, call_next, traceparent)
        finally:
            if roots_token is not None:
                path_safety.reset_allowed_roots(roots_token)
            _TRACEPARENT.reset(token)

    async def _call_tool(self, context: MiddlewareContext, call_next, traceparent: str) -> ToolResult:  # noqa: ANN001
        name = context.message.name
        args = dict(context.message.arguments or {})
        claims = _claims(self._secret)
        if claims is None:
            return error_result("缺少有效的工具令牌")
        tid, rid = str(claims["tid"]), str(claims.get("rid") or "")
        limit = self.settings.max_tool_calls_per_run

        async def deny(reason: str, status: str) -> ToolResult:
            blocked = await self._finish(tid=tid, rid=rid, name=name, args=args, action="tool.denied", status=status,
                                         error=reason, traceparent=traceparent)
            return blocked or error_result(reason)

        if self.group not in (claims.get("scp") or []):
            return await deny(f"工具令牌不包含 {self.group} 授权范围", "denied")
        if rid and await asyncio.to_thread(_count_calls, tid, rid) >= limit:
            return await deny(f"超过单次运行工具调用上限（{limit}）", "limit")

        # Harness 蓝图守卫：Hook（cmd-guard 等）+ PDP 策略判定，明确 deny 时拒绝执行
        guard: dict[str, Any] = {"decision": "allow"}
        try:
            guard = await asyncio.to_thread(blueprint.gateway_guard, tid, rid, self.group, name, args)
        except Exception:  # noqa: BLE001 - 守卫自身异常不阻断工具（已记录日志）
            logger.exception("Hook/PDP 守卫执行失败：%s.%s", self.group, name)
        if guard.get("decision") == "deny":
            return await deny(f"被 Hook/策略拦截：{guard.get('reason') or 'deny'}", "denied")
        if isinstance(guard.get("updated_args"), dict):
            args = guard["updated_args"]
            try:
                context.message.arguments = args
            except Exception:  # noqa: BLE001
                pass

        breaker = _BREAKER.get(self.server_key) or {"failures": 0.0, "open_until": 0.0}
        if breaker["open_until"] > time.time():
            reason = f"工具组 {self.group} 熔断中，请稍后重试"
            blocked = await self._finish(tid=tid, rid=rid, name=name, args=args, status="unavailable", error=reason,
                                         traceparent=traceparent)
            return blocked or error_result(reason)

        started = time.monotonic()
        result: ToolResult | None = None
        last_exc: Exception | None = None
        for attempt in range(RETRY_MAX + 1):
            try:
                result = await asyncio.wait_for(call_next(context), timeout=self.timeout)
                last_exc = None
                break
            except TimeoutError as exc:
                last_exc = exc
                if attempt >= RETRY_MAX:
                    text = f"工具 {name} 超过 {self.timeout} 秒未返回，网关已中止"
                    if self._mark_failure(breaker, text):
                        await asyncio.to_thread(_gateway_log, tid, rid, group=self.group, name=name, event="breaker",
                                                decision="open", reason=text, detail={"traceparent": traceparent,
                                                                                      "server": self.server_key})
                    blocked = await self._finish(tid=tid, rid=rid, name=name, args=args, status="timeout",
                                                 started=started, error=text, traceparent=traceparent)
                    return blocked or error_result(text)
            except Exception as exc:  # noqa: BLE001 - 上游异常可重试，超过次数后记为 error 并抛出
                last_exc = exc
                if attempt >= RETRY_MAX:
                    break
            await asyncio.sleep(0.2 * (attempt + 1))
        if last_exc is not None or result is None:
            err_text = f"{type(last_exc).__name__}: {last_exc}"[:MAX_ERROR]
            if self._mark_failure(breaker, err_text):
                await asyncio.to_thread(_gateway_log, tid, rid, group=self.group, name=name, event="breaker",
                                        decision="open", reason=err_text, detail={"traceparent": traceparent,
                                                                                  "server": self.server_key})
            await self._finish(tid=tid, rid=rid, name=name, args=args, status="error", started=started,
                               error=err_text, traceparent=traceparent)
            raise last_exc if last_exc is not None else RuntimeError(f"{self.group}.{name} 调用失败")
        self._mark_success(breaker)
        truncated = measure(result) > self.settings.mcp_max_result_bytes
        if truncated:
            result = truncated_result(result, self.settings.mcp_max_result_bytes)
        status = "truncated" if truncated else ("error" if result.is_error else "ok")
        error = TRUNCATED_MESSAGE if truncated else (
            result.content[0].text[:MAX_ERROR] if result.is_error and result.content else None)
        blocked = await self._finish(tid=tid, rid=rid, name=name, args=args, status=status, started=started,
                                     size=measure(result), truncated=truncated, error=error, traceparent=traceparent)
        return blocked or result

    def _mark_failure(self, breaker: dict[str, float], error: str = "") -> bool:
        """记一次失败并更新健康状态；返回本次是否触发熔断开启。"""
        breaker["failures"] = float(breaker.get("failures", 0.0)) + 1.0
        opened = False
        now = time.time()
        if breaker["failures"] >= BREAKER_THRESHOLD:
            breaker["open_until"] = now + BREAKER_COOLDOWN_S
            breaker["failures"] = 0.0
            opened = True
        _BREAKER[self.server_key] = breaker
        entry = _health_entry(self.server_key, self.group)
        entry["ok"] = False
        entry["consecutive_failures"] = int(entry.get("consecutive_failures") or 0) + 1
        entry["last_error"] = (error or "")[:MAX_ERROR]
        entry["last_fail_ts"] = now
        return opened

    def _mark_success(self, breaker: dict[str, float]) -> None:
        """成功后重置熔断与连续失败计数（冷却结束后的首次成功即重连）。"""
        breaker["failures"] = 0.0
        breaker["open_until"] = 0.0
        _BREAKER[self.server_key] = breaker
        entry = _health_entry(self.server_key, self.group)
        entry["ok"] = True
        entry["consecutive_failures"] = 0
        entry["last_error"] = ""
        entry["last_ok_ts"] = time.time()

    async def _finish(self, *, tid: str, rid: str, name: str, args: dict[str, Any], status: str,
                      action: str = "tool.call", started: float = 0.0, size: int = 0, truncated: bool = False,
                      error: str | None = None, traceparent: str | None = None) -> ToolResult | None:
        """落审计。返回非空表示没写进去：这时调用方只能返回这条错误结果，不得放行工具结果。"""
        duration_ms = _elapsed(started) if started else 0
        try:
            await asyncio.to_thread(_record, tid=tid, rid=rid, group=self.group, name=name, args=args, action=action,
                                    status=status, duration_ms=duration_ms, result_size=size,
                                    truncated=truncated, error=error, traceparent=traceparent)
        except Exception:  # noqa: BLE001
            logger.exception("工具审计写入失败：%s.%s", self.group, name)
            return error_result(AUDIT_FAILED)
        await asyncio.to_thread(
            _gateway_log, tid, rid, group=self.group, name=name, event=action, decision=status,
            reason=error or "", detail={"tool": f"{self.group}.{name}", "status": status, "duration_ms": duration_ms,
                                        "result_size": size, "truncated": truncated, "traceparent": traceparent,
                                        "server": self.server_key},
        )
        return None


# ---------------------------------------------------------------- 组装


def modes() -> dict[str, str]:
    """每个工具组的上游方式：proxy（真实上游）或 embedded（内置实现；corp 为模拟夹具，finance 无上游时为空组）。"""
    configured = get_settings().mcp_upstreams
    return {group: "proxy" if configured.get(group) else "embedded" for group in GROUPS}


def embedded_upstream(group: str) -> FastMCP:
    """内置实现（与网关同进程）：office/harness/web/visual/interaction 为本地真实实现，corp 为模拟夹具，finance 为空组。"""
    arena = str(Path(get_settings().arena_path).resolve())
    if arena not in sys.path:
        sys.path.insert(0, arena)
    if group == "office":
        import office_mcp

        return office_mcp.mcp
    if group == "corp":
        import corp_mcp

        return corp_mcp.mcp
    if group == "web":
        import web_mcp

        return web_mcp.mcp
    if group == "visual":
        import visual_mcp

        return visual_mcp.mcp
    if group == "interaction":
        import interaction_mcp

        return interaction_mcp.mcp
    if group == "finance":
        # 金融数据依赖外部真实上游；未配置时给一个空组，保证网关在任意环境都能启动
        return FastMCP("finance")
    import harness_mcp

    return harness_mcp.mcp


def upstreams() -> dict[str, Any]:
    """每个工具组的上游：配置了真实上游就走 HTTP，否则使用内置替身。"""
    import httpx2
    from fastmcp.client.transports import StreamableHttpTransport

    configured = get_settings().mcp_upstreams

    def _client_factory(**kwargs: Any) -> Any:
        # 远端工具可能很慢；读超时放宽，真正的时限由中间件的 wait_for 控制
        kwargs.setdefault("timeout", httpx2.Timeout(10.0, read=float(get_settings().mcp_finance_timeout_seconds) + 60.0))
        hooks = kwargs.get("event_hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            kwargs["event_hooks"] = hooks
        request_hooks = hooks.setdefault("request", [])
        if _inject_traceparent not in request_hooks:
            request_hooks.append(_inject_traceparent)
        return httpx2.AsyncClient(**kwargs)

    out: dict[str, Any] = {}
    for group in GROUPS:
        spec = configured.get(group)
        if spec:
            headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
            kind = str(spec.get("transport") or ("stdio" if spec.get("command") else "http")).lower()
            if kind == "stdio":
                from fastmcp.client.transports import StdioTransport

                env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
                env.update(headers)
                transport = StdioTransport(
                    command=str(spec["command"]),
                    args=[str(arg) for arg in (spec.get("args") or [])],
                    env=env or None,
                    cwd=str(spec["cwd"]) if spec.get("cwd") else None,
                )
                out[group] = ProxyClient(transport)
                continue
            transport = StreamableHttpTransport(str(spec["url"]), headers=headers or None,
                                                httpx_client_factory=_client_factory)
            auth = None
            oauth = spec.get("oauth")
            if isinstance(oauth, dict) and oauth.get("enabled", True):
                from fastmcp.client.auth import OAuth

                auth = OAuth(
                    mcp_url=str(spec["url"]),
                    scopes=oauth.get("scopes") or None,
                    client_id=oauth.get("client_id") or None,
                    client_secret=oauth.get("client_secret") or None,
                    issuer=oauth.get("issuer") or None,
                )
            out[group] = ProxyClient(transport, auth=auth)
        else:
            out[group] = embedded_upstream(group)
    return out


def group_server(group: str, upstream: Any) -> FastMCP:
    return create_proxy(upstream, name=f"mcp-gateway-{group}", auth=ToolTokenVerifier(), middleware=[GatewayMiddleware(group)])


def build_app() -> Starlette:
    children = {group: group_server(group, target).http_app() for group, target in upstreams().items()}

    @asynccontextmanager
    async def lifespan(_: Starlette):
        async with AsyncExitStack() as stack:
            for child in children.values():
                await stack.enter_async_context(child.router.lifespan_context(child))
            yield

    async def healthz(_: Request) -> JSONResponse:
        try:
            with db_session() as db:
                db.execute(select(1))
            database = "ok"
        except Exception as exc:  # noqa: BLE001
            database = f"fail: {type(exc).__name__}"
        return JSONResponse({
            "ok": database == "ok", "service": "mcp-gateway", "version": __version__,
            "groups": modes(), "checks": {"database": database},
            "servers": server_health(),
            "rate_limit": {"qps": RATE_LIMITER.rate, "burst": RATE_LIMITER.burst},
        })

    async def index(_: Request) -> JSONResponse:
        return JSONResponse({"service": "mcp-gateway", "version": __version__, "labels": GROUP_LABELS,
                             "endpoints": {group: f"/{group}/mcp" for group in GROUPS},
                             "skills": {group: f"/{group}/skills" for group in GROUPS}, "groups": modes()})

    def _skill_error(request: Request, group: str) -> JSONResponse | None:
        """Skills over MCP 发现端点：沿用工具令牌鉴权与工具组授权范围校验。"""
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            return JSONResponse({"error": {"code": "unauthorized", "message": "缺少工具令牌"}}, status_code=401)
        claims = verify_tool_token(get_settings().resolve_secret_key(), header[7:])
        if not claims:
            return JSONResponse({"error": {"code": "unauthorized", "message": "工具令牌无效或已过期"}}, status_code=401)
        if group and group not in (claims.get("scp") or []):
            return JSONResponse({"error": {"code": "forbidden", "message": f"工具令牌不包含 {group} 授权范围"}},
                                status_code=403)
        return None

    def _skill_meta(package: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": package.get("name", ""), "description": package.get("description", ""),
            "version": package.get("version", "1.0.0"),
            "sha256": package.get("sha256") or "", "mcp_servers": package.get("mcp_servers") or [],
            "tags": package.get("tags") or [], "origin": package.get("origin", ""),
        }

    async def all_skills(request: Request) -> JSONResponse:
        from agentplatform import skill_supply

        denied = _skill_error(request, "")
        if denied is not None:
            return denied
        claims = verify_tool_token(get_settings().resolve_secret_key(),
                                   request.headers.get("authorization", "")[7:]) or {}
        scopes = set(claims.get("scp") or [])
        items: list[dict[str, Any]] = []
        for group in GROUPS:
            if group not in scopes:
                continue
            for package in await asyncio.to_thread(skill_supply.published_skills, group):
                items.append({**_skill_meta(package), "server": group})
        return JSONResponse({"protocol": "skills-over-mcp/1.0", "count": len(items), "skills": items})

    async def group_skills(request: Request) -> JSONResponse:
        from agentplatform import skill_supply

        group = str(request.path_params.get("group") or "")
        if group not in GROUPS:
            return JSONResponse({"error": {"code": "not_found", "message": f"未知工具组：{group}"}}, status_code=404)
        denied = _skill_error(request, group)
        if denied is not None:
            return denied
        packages = await asyncio.to_thread(skill_supply.published_skills, group)
        return JSONResponse({"group": group, "protocol": "skills-over-mcp/1.0", "count": len(packages),
                             "skills": [_skill_meta(package) for package in packages]})

    async def group_skill_detail(request: Request) -> JSONResponse:
        from agentplatform import skill_supply

        group = str(request.path_params.get("group") or "")
        name = str(request.path_params.get("name") or "")
        if group not in GROUPS:
            return JSONResponse({"error": {"code": "not_found", "message": f"未知工具组：{group}"}}, status_code=404)
        denied = _skill_error(request, group)
        if denied is not None:
            return denied
        packages = await asyncio.to_thread(skill_supply.published_skills, group)
        package = next((item for item in packages if item.get("name") == name), None)
        if package is None:
            return JSONResponse({"error": {"code": "not_found", "message": f"技能不存在：{group}/{name}"}},
                                status_code=404)
        return JSONResponse({"group": group, "skill": package})

    return Starlette(lifespan=lifespan, middleware=[StarletteMiddleware(RateLimitMiddleware)], routes=[
        Route("/", index, methods=["GET"]),
        Route("/healthz", healthz, methods=["GET"]),
        Route("/skills", all_skills, methods=["GET"]),
        Route("/{group}/skills", group_skills, methods=["GET"]),
        Route("/{group}/skills/{name}", group_skill_detail, methods=["GET"]),
        *[Mount(f"/{group}", child) for group, child in children.items()],
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-gateway", description="Agent 平台 MCP 工具网关")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "httpx2", "httpcore", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # 上游工具报错已逐条落入 tool_calls；内置替身是同进程的 FastMCP 实例，它的富文本堆栈只会刷屏
    logging.getLogger("fastmcp").setLevel(logging.CRITICAL)

    import uvicorn

    from agentplatform.compat import use_selector_loop

    settings = get_settings()
    use_selector_loop()
    logger.info("MCP 网关启动：profile=%s 上游=%s", settings.profile.value, modes())
    uvicorn.run(build_app(), host=args.host or settings.mcp_gateway_host, port=args.port or settings.mcp_gateway_port,
                log_level=args.log_level, access_log=False, timeout_keep_alive=65, workers=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
