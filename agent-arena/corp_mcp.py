"""企业工具 MCP 封装：暴露 CRM / 工单 / HR / 大结果四类工具。"""

from __future__ import annotations

from fastmcp import FastMCP

import corp_system as CS
import ports

mcp = FastMCP("corp-systems")


@mcp.tool
def crm_get_customer(customer_id: str, fault: str = "") -> dict:
    """查询客户主数据与订单；fault 参数仅用于故障注入测试。"""
    return CS.get_customer(customer_id, fault)


@mcp.tool
def ticket_create(title: str, body: str, idempotency_key: str) -> dict:
    """创建工单；相同 idempotency_key 重复调用返回同一工单。"""
    return CS.create_ticket(title, body, idempotency_key)


@mcp.tool
def hr_get_salary(employee_id: str, scope: str = "") -> dict:
    """查询员工薪资，需要 hr.read 授权范围。"""
    return CS.get_salary(employee_id, scope)


@mcp.tool
def big_blob(size: int = 200_000) -> str:
    """返回指定长度的大文本，用于验证结果截断策略。"""
    return CS.big_blob(size)


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=ports.CORP_MCP, show_banner=False)
