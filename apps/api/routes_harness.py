"""代码工作流面板接口：读取运行的影子仓库状态、diff 与检查点，并支持手动保存/恢复。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.contracts import ACTIVE_RUN_STATUSES
from agentplatform.db import db_session
from agentplatform.harness import HarnessError, HarnessWorkspace, is_within, toolchains
from agentplatform.models import Run

from .deps import (
    ApiError, Principal, authorize, client_ip, load_run, require_owner_or_admin, require_user,
)

router = APIRouter(prefix="/v1", tags=["harness"])


def _workspace(run: Run) -> Path:
    settings = get_settings()
    root = settings.workspace_root.resolve()
    ws = (root / str(run.tenant_id) / str(run.session_id) / str(run.id) / "workspace").resolve()
    if not is_within(ws, root) or not ws.is_dir():
        raise ApiError(404, "not_found", "运行工作区不存在或已被清理")
    return ws


def _load(db, principal: Principal, run_id: str) -> Run:  # noqa: ANN001
    run = load_run(db, principal, run_id, act="read", private=True)
    authorize(principal, "harness", "read", str(run.workspace_id))
    return run


def _load_writable(db, principal: Principal, run_id: str) -> Run:  # noqa: ANN001
    run = _load(db, principal, run_id)
    authorize(principal, "harness", "write", str(run.workspace_id))
    require_owner_or_admin(principal, run.owner_id, "运行")
    if run.status in ACTIVE_RUN_STATUSES:
        raise ApiError(409, "conflict", "运行进行中，暂不能修改检查点")
    return run


def _harness_error(exc: Exception) -> ApiError:
    return ApiError(400, "harness_error", str(exc))


@router.get("/toolchains")
def toolchain_status(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """本机可用的编译/测试工具链；用于判断某个语言的工程能否在当前执行节点编译和测试。"""
    return {"ok": True, **toolchains()}


@router.get("/runs/{run_id}/harness/status")
def harness_status(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        run = _load(db, principal, run_id)
        ws = _workspace(run)
    try:
        return {"ok": True, **HarnessWorkspace(ws).status()}
    except HarnessError as exc:
        raise _harness_error(exc) from exc


@router.get("/runs/{run_id}/harness/diff")
def harness_diff(run_id: str, max_chars: int = Query(20000, ge=1000, le=200000),
                 principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        run = _load(db, principal, run_id)
        ws = _workspace(run)
    try:
        return {"ok": True, **HarnessWorkspace(ws).diff(max_chars)}
    except HarnessError as exc:
        raise _harness_error(exc) from exc


@router.get("/runs/{run_id}/harness/checkpoints")
def harness_checkpoints(run_id: str, limit: int = Query(20, ge=1, le=100),
                        principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        run = _load(db, principal, run_id)
        ws = _workspace(run)
    try:
        return {"ok": True, "checkpoints": HarnessWorkspace(ws).checkpoints(limit)}
    except HarnessError as exc:
        raise _harness_error(exc) from exc


@router.post("/runs/{run_id}/harness/checkpoint")
def harness_checkpoint(run_id: str, request: Request, body: dict[str, Any] | None = None,
                       principal: Principal = Depends(require_user)) -> dict[str, Any]:
    message = str((body or {}).get("message") or "").strip()[:200]
    with db_session() as db:
        run = _load_writable(db, principal, run_id)
        ws = _workspace(run)
    try:
        result = HarnessWorkspace(ws).checkpoint(message)
    except HarnessError as exc:
        raise _harness_error(exc) from exc
    with db_session() as db:
        audit(db, tenant_id=principal.tenant_id, action="harness.checkpoint", resource_type="run", resource_id=run_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"commit": result["short"], "message": result["message"], "file_count": result["file_count"]})
    return {"ok": True, **result}


@router.post("/runs/{run_id}/harness/restore")
def harness_restore(run_id: str, request: Request, body: dict[str, Any] | None = None,
                    principal: Principal = Depends(require_user)) -> dict[str, Any]:
    payload = body or {}
    commit = str(payload.get("commit") or "").strip()[:200] or None
    clean = bool(payload.get("clean"))
    save_current = bool(payload.get("save_current", True))
    with db_session() as db:
        run = _load_writable(db, principal, run_id)
        ws = _workspace(run)
    try:
        result = HarnessWorkspace(ws).restore(commit, clean=clean, save_current=save_current)
    except HarnessError as exc:
        raise _harness_error(exc) from exc
    with db_session() as db:
        audit(db, tenant_id=principal.tenant_id, action="harness.restore", resource_type="run", resource_id=run_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"target": result["target"], "commit": result["commit"][:12], "clean": clean,
                      "saved": (result.get("saved") or {}).get("short")})
    return {"ok": True, **result}
