"""企业 MCP 客户端封装。

环境中的 langchain-mcp-adapters 0.3.2 与 mcp 2.3 不兼容，因此这里直接使用
mcp 2.x 的高层 Client，并把工具适配成 LangChain Tool 供 deepagents 使用。
"""

from __future__ import annotations

import asyncio
import json

from mcp import Client

import ports

MCP_URL = f"http://127.0.0.1:{ports.CORP_MCP}/mcp"


def _tool_dict(t) -> dict:
    if isinstance(t, dict):
        return t
    if hasattr(t, "model_dump"):
        return t.model_dump()
    return {"name": getattr(t, "name", ""), "description": getattr(t, "description", "")}


async def list_tools() -> list[dict]:
    async with Client(MCP_URL) as client:
        result = await client.list_tools()
        return [_tool_dict(t) for t in result.tools]


def _has_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_has_timeout(e) for e in exc.exceptions)
    return False


async def call_tool(name: str, args: dict, timeout: float = 30.0) -> tuple[str, bool]:
    try:
        async with Client(MCP_URL) as client:
            result = await asyncio.wait_for(client.call_tool(name, args), timeout=timeout)
    except BaseException as exc:  # noqa: BLE001
        if _has_timeout(exc):
            raise TimeoutError(f"mcp call {name} timed out after {timeout}s") from exc
        raise
    parts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    if not parts:
        structured = getattr(result, "structuredContent", None)
        parts.append(json.dumps(structured, ensure_ascii=False) if structured else str(result))
    is_error = getattr(result, "is_error", None)
    if is_error is None:
        is_error = getattr(result, "isError", False)
    return "\n".join(parts), bool(is_error)


def call(name: str, args: dict, timeout: float = 30.0) -> tuple[str, bool]:
    return asyncio.run(call_tool(name, args, timeout))


def tools() -> list[dict]:
    return asyncio.run(list_tools())


def langchain_tools() -> list:
    """把四个企业 MCP 工具适配成 LangChain Tool。"""
    from langchain_core.tools import tool

    @tool
    def crm_get_customer(customer_id: str, fault: str = "") -> str:
        """查询客户主数据与订单；fault 仅用于故障注入测试。"""
        return call("crm_get_customer", {"customer_id": customer_id, "fault": fault})[0]

    @tool
    def ticket_create(title: str, body: str, idempotency_key: str) -> str:
        """创建工单；相同 idempotency_key 重复调用返回同一工单。"""
        return call(
            "ticket_create",
            {"title": title, "body": body, "idempotency_key": idempotency_key},
        )[0]

    @tool
    def hr_get_salary(employee_id: str, scope: str = "") -> str:
        """查询员工薪资，需要 hr.read 授权范围。"""
        return call("hr_get_salary", {"employee_id": employee_id, "scope": scope})[0]

    @tool
    def big_blob(size: int = 200_000) -> str:
        """返回指定长度的大文本。"""
        return call("big_blob", {"size": size})[0]

    return [crm_get_customer, ticket_create, hr_get_salary, big_blob]
