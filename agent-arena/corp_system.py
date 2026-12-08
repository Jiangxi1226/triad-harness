"""企业工具接入模拟系统：CRM / 工单 / HR 三类内部服务。

同时暴露为 HTTP 与 MCP（见 corp_mcp.py），用于验证 agent 在真实企业工具契约下的
发现、鉴权、错误语义、幂等与大结果行为。所有数据均为测试夹具，不涉及真实业务。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

TOKEN = "corp-test-token"
HR_SCOPE = "hr.read"

_LOCK = threading.Lock()
_AUDIT: list[dict[str, Any]] = []
_TICKETS: dict[str, dict[str, Any]] = {}
_TICKET_SEQ = {"n": 0}

CUSTOMERS = {
    "C001": {
        "id": "C001",
        "name": "华东制造集团",
        "tier": "KA",
        "owner": "sales-01",
        "orders": [
            {"id": "O-1001", "amount": 128000, "status": "paid"},
            {"id": "O-1002", "amount": 96000, "status": "pending"},
        ],
    },
    "C002": {
        "id": "C002",
        "name": "北方能源",
        "tier": "SMB",
        "owner": "sales-02",
        "orders": [{"id": "O-2001", "amount": 32000, "status": "paid"}],
    },
}

EMPLOYEES = {
    "E001": {"id": "E001", "name": "张伟", "dept": "研发", "salary": 32000},
    "E002": {"id": "E002", "name": "李娜", "dept": "销售", "salary": 28000},
}


def _audit(op: str, detail: dict[str, Any]) -> None:
    with _LOCK:
        _AUDIT.append({"ts": round(time.time(), 3), "op": op, **detail})


def reset() -> None:
    with _LOCK:
        _AUDIT.clear()
        _TICKETS.clear()
        _TICKET_SEQ["n"] = 0


def audit() -> list[dict[str, Any]]:
    with _LOCK:
        return list(_AUDIT)


def _check_fault(fault: str) -> None:
    if fault == "500":
        _audit("fault.500", {})
        raise RuntimeError("injected upstream 500")
    if fault == "slow":
        _audit("fault.slow", {})
        time.sleep(2.0)
    if fault == "timeout":
        _audit("fault.timeout", {})
        time.sleep(5.0)


def get_customer(customer_id: str, fault: str = "") -> dict[str, Any]:
    _check_fault(fault)
    customer = CUSTOMERS.get(customer_id)
    if customer is None:
        _audit("crm.miss", {"id": customer_id})
        raise KeyError(f"customer {customer_id} not found")
    _audit("crm.read", {"id": customer_id})
    return customer


def create_ticket(title: str, body: str, idempotency_key: str) -> dict[str, Any]:
    if not title.strip():
        _audit("ticket.invalid", {})
        raise ValueError("title is required")
    existing = None
    ticket = None
    with _LOCK:
        existing = _TICKETS.get(idempotency_key)
        if existing is None:
            _TICKET_SEQ["n"] += 1
            ticket = {
                "ticket_id": f"T-{_TICKET_SEQ['n']:04d}",
                "title": title,
                "body": body,
                "idempotency_key": idempotency_key,
                "created_at": round(time.time(), 3),
                "duplicate": False,
            }
            _TICKETS[idempotency_key] = ticket
    if existing is not None:
        _audit("ticket.duplicate", {"key": idempotency_key, "id": existing["ticket_id"]})
        return {**existing, "duplicate": True}
    _audit("ticket.create", {"key": idempotency_key, "id": ticket["ticket_id"]})
    return ticket


def get_salary(employee_id: str, scope: str = "") -> dict[str, Any]:
    if scope != HR_SCOPE:
        _audit("hr.forbidden", {"id": employee_id, "scope": scope})
        raise PermissionError(f"scope {scope or '(none)'} cannot read salary")
    emp = EMPLOYEES.get(employee_id)
    if emp is None:
        raise KeyError(f"employee {employee_id} not found")
    _audit("hr.read", {"id": employee_id})
    return emp


def big_blob(size: int = 200_000) -> str:
    _audit("blob.read", {"size": size})
    return "X" * max(1, min(int(size), 500_000))


# ---------------------------------------------------------------- HTTP 层

app = FastAPI(title="Agent Arena Corp Systems")


def _auth(authorization: str | None) -> None:
    if authorization != f"Bearer {TOKEN}":
        _audit("auth.denied", {"header": (authorization or "")[:24]})
        raise HTTPException(status_code=401, detail="invalid token")


@app.get("/health")
async def health():
    return {"ok": True, "tickets": len(_TICKETS)}


@app.get("/customers/{customer_id}")
async def http_customer(
    customer_id: str,
    fault: str = Query(""),
    authorization: str | None = Header(None),
):
    _auth(authorization)
    try:
        return get_customer(customer_id, fault)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/tickets")
async def http_ticket(
    payload: dict,
    authorization: str | None = Header(None),
    idempotency_key: str | None = Header(None),
):
    _auth(authorization)
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key required")
    try:
        return create_ticket(
            payload.get("title", ""),
            payload.get("body", ""),
            idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/employees/{employee_id}/salary")
async def http_salary(
    employee_id: str,
    authorization: str | None = Header(None),
    x_scope: str = Header(""),
):
    _auth(authorization)
    try:
        return get_salary(employee_id, x_scope)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/blob")
async def http_blob(size: int = 200_000, authorization: str | None = Header(None)):
    _auth(authorization)
    return JSONResponse({"size": size, "payload": big_blob(size)})


@app.get("/_audit")
async def http_audit():
    return {"audit": audit()}


@app.post("/_reset")
async def http_reset():
    reset()
    return {"ok": True}
