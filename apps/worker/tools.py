"""工具审计与 MCP 客户端。

Worker 侧每次调用办公、企业或代码工作流工具都会落一条 tool_calls 记录（租户、运行、参数、耗时、结果大小、错误）。
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import time
import uuid
from typing import Any

from agentplatform.redact import redact

logger = logging.getLogger(__name__)

MAX_ERROR = 2000


def record_tool_call(session: Any, tool: str, args: dict[str, Any], status: str, duration_ms: int,
                     result_size: int, truncated: bool = False, error: str | None = None) -> None:
    from agentplatform.db import db_session, tenant_scope
    from agentplatform.models import ToolCall

    tenant_id = (session.meta or {}).get("tenant_id")
    if not tenant_id:
        return
    try:
        with tenant_scope(str(tenant_id)), db_session() as db:
            db.add(
                ToolCall(
                    tenant_id=uuid.UUID(str(tenant_id)),
                    run_id=uuid.UUID(str(session.meta["run_id"])) if session.meta.get("run_id") else None,
                    session_id=uuid.UUID(str(session.meta["session_id"])) if session.meta.get("session_id") else None,
                    owner_id=uuid.UUID(str(session.meta["owner_id"])) if session.meta.get("owner_id") else None,
                    tool=tool, args=redact(args), status=status, duration_ms=duration_ms, result_size=result_size,
                    truncated=truncated, error=(error or "")[:MAX_ERROR] or None,
                )
            )
    except Exception:  # noqa: BLE001 - 审计失败不影响工具本身
        logger.exception("工具审计写入失败：%s", tool)


def audited(session: Any):
    """装饰同步工具函数：记录耗时、结果大小与错误。"""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            started = time.monotonic()
            status, error, result = "ok", None, ""
            try:
                result = fn(*args, **kwargs)
                return result
            except Exception as exc:  # noqa: BLE001
                status, error = "error", f"{type(exc).__name__}: {exc}"
                raise
            finally:
                names = fn.__code__.co_varnames[: fn.__code__.co_argcount]
                call_args = {**dict(zip(names, args, strict=False)), **kwargs}
                record_tool_call(session, fn.__name__, call_args, status, int((time.monotonic() - started) * 1000),
                                 len(result), False, error)

        return wrapper

    return decorator


class McpToolClient:
    """经 MCP 网关调用企业工具（带运行级短期令牌）。"""

    def __init__(self, url: str, headers: dict[str, str], *, session: Any = None, timeout: float = 30.0) -> None:
        self.url = url
        self.headers = headers
        self.session = session
        self.timeout = timeout

    def _connect(self):  # noqa: ANN202
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        http = httpx2.AsyncClient(headers=self.headers, timeout=httpx2.Timeout(self.timeout + 5.0))
        return Client(streamable_http_client(self.url, http_client=http))

    async def list_tools_async(self) -> list[Any]:
        async with self._connect() as client:
            result = await client.list_tools()
            return list(result.tools)

    async def call_async(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        async with self._connect() as client:
            result = await asyncio.wait_for(client.call_tool(name, args), timeout=self.timeout)
        parts = [getattr(item, "text", "") for item in (result.content or [])]
        if not parts and getattr(result, "structured_content", None):
            parts.append(json.dumps(result.structured_content, ensure_ascii=False))
        return "\n".join(p for p in parts if p), bool(result.is_error)

    def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        from agentplatform.compat import run_async

        return run_async(self.call_async(name, args))

    def list_tools(self) -> list[Any]:
        from agentplatform.compat import run_async

        return run_async(self.list_tools_async())

    def langchain_tools(self) -> list:
        """与 arena 的 corp_client 相同的四个 LangChain Tool，出口改为网关。

        经网关的调用由网关统一写 tool_calls 与审计（含截断、超时），这里不再重复记录。
        """
        from langchain_core.tools import tool

        def _run(name: str, args: dict[str, str]) -> str:
            text, is_error = self.call(name, args)
            if is_error:
                raise RuntimeError(text[:1000])
            return text

        @tool
        def crm_get_customer(customer_id: str, fault: str = "") -> str:
            """查询客户主数据与订单；fault 仅用于故障注入测试。"""
            return _run("crm_get_customer", {"customer_id": customer_id, "fault": fault})

        @tool
        def ticket_create(title: str, body: str, idempotency_key: str) -> str:
            """创建工单；相同 idempotency_key 重复调用返回同一工单。"""
            return _run("ticket_create", {"title": title, "body": body, "idempotency_key": idempotency_key})

        @tool
        def hr_get_salary(employee_id: str, scope: str = "") -> str:
            """查询员工薪资，需要 hr.read 授权范围。"""
            return _run("hr_get_salary", {"employee_id": employee_id, "scope": scope})

        @tool
        def big_blob(size: int = 200_000) -> str:
            """返回指定长度的大文本，用于验证结果截断策略。"""
            return _run("big_blob", {"size": size})

        return [crm_get_customer, ticket_create, hr_get_salary, big_blob]
