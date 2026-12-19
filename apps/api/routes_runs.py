"""会话、运行、事件流、产物、会话文件。"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, update

from agentplatform import blueprint, repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.contracts import (
    ACTIVE_RUN_STATUSES, APPROVAL_POLICIES, LOCAL_ONLY_RUNTIMES, RUNTIMES, RUNTIME_DECISIONS, SANDBOX_LABELS, SANDBOX_MODES, SCENARIOS,
    runtimes_for,
)
from agentplatform.db import db_session
from agentplatform.harness import is_within
from agentplatform.models import ModelProfile, Run, SessionFile, Workspace
from agentplatform.process_sandbox import available as sandbox_available
from agentplatform.queue import enqueue
from agentplatform.storage import build_store, guess_type

from .deps import (
    ApiError, Principal, approval_dict, artifact_dict, authorize, client_ip, event_dict, load_artifact, load_run, load_session,
    owner_scope, require_owner_or_admin, require_user, run_dict, session_dict, uuid_or_404,
)
from .sse import event_stream

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["runs"])

UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_VISION_IMAGE_MB = 20


def safe_filename(name: str) -> str:
    """去掉路径分隔符与 Windows 不允许的字符：文件名会进对象键，运行时还会恢复到工作区 inbox/。"""
    return UNSAFE_FILENAME.sub("_", name).strip().rstrip(".") or "file"


@router.get("/catalog")
def catalog(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    settings = get_settings()
    authorize(principal, "catalog", "read")
    return {
        "runtimes": runtimes_for(settings.sandbox_backend.value),
        "scenarios": [{"id": key, **value} for key, value in SCENARIOS.items()],
        "sandbox": {"backend": settings.sandbox_backend.value, "label": SANDBOX_LABELS.get(settings.sandbox_backend.value, ""), "isolated": settings.sandbox_backend.value != "local"},
        "harness": {"timeout_seconds": settings.mcp_harness_timeout_seconds,
                    "sandbox_modes": list(SANDBOX_MODES), "sandbox_available": sandbox_available(),
                    "approval_policies": list(APPROVAL_POLICIES)},
        "features": {"web_search": {"enabled": settings.web_search_enabled,
                                    "provider": settings.web_search_provider},
                     "add_dir_roots": [str(path) for path in settings.add_dir_roots]},
        "limits": {"max_run_seconds": settings.max_run_seconds, "max_tool_calls_per_run": settings.max_tool_calls_per_run,
                   "approval_timeout_seconds": settings.approval_timeout_seconds},
    }


@router.get("/workspaces")
def workspaces(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "sessions", "read")
    with db_session() as db:
        rows = repo.list_workspaces(db, principal.tenant_id)
    return {"workspaces": [{"id": str(w.id), "slug": w.slug, "name": w.name} for w in rows]}


def _workspace_dict(row: Workspace, *, with_content: bool) -> dict[str, Any]:
    skills = row.skills or []
    return {
        "id": str(row.id), "slug": row.slug, "name": row.name, "instructions": row.instructions or "",
        "skills": [{k: v for k, v in s.items() if with_content or k != "content"} for s in skills],
    }


@router.get("/workspaces/{workspace_id}/context")
def workspace_context(workspace_id: str, full: bool = False, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """工作区说明与技能。默认不带技能正文（列表展示用），full=true 时带上正文（编辑用）。"""
    with db_session() as db:
        row = db.get(Workspace, uuid_or_404(workspace_id, "工作区"))
        if row is None or str(row.tenant_id) != principal.tenant_id:
            raise ApiError(404, "not_found", "工作区不存在")
        authorize(principal, "workspaces", "read", str(row.id))
        return {"workspace": _workspace_dict(row, with_content=full)}


@router.put("/workspaces/{workspace_id}/context")
def update_workspace_context(workspace_id: str, body: dict[str, Any], request: Request,
                             principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """保存工作区说明与技能：对该工作区下的所有会话生效，下一次运行开始采用。"""
    from agentplatform.context import normalize_context

    if not any(key in body for key in ("instructions", "skills")):
        raise ApiError(400, "validation_error", "没有要保存的内容：可设置 instructions、skills")
    with db_session() as db:
        row = db.get(Workspace, uuid_or_404(workspace_id, "工作区"))
        if row is None or str(row.tenant_id) != principal.tenant_id:
            raise ApiError(404, "not_found", "工作区不存在")
        authorize(principal, "workspaces", "update", str(row.id))
        try:
            saved = normalize_context(body, current={"instructions": row.instructions, "skills": row.skills})
        except ValueError as exc:
            raise ApiError(400, "validation_error", str(exc)) from exc
        row.instructions, row.skills = saved["instructions"], saved["skills"]
        audit(db, tenant_id=principal.tenant_id, action="workspace.context.update", resource_type="workspace",
              resource_id=str(row.id), actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"instructions_chars": len(saved["instructions"] or ""), "skills": [s["name"] for s in saved["skills"]]})
        return {"workspace": _workspace_dict(row, with_content=True)}


@router.get("/sessions")
def list_sessions(kind: str | None = None, workspace_id: str | None = None, q: str | None = None, archived: str = "false",
                  scope: str = "me", owner: str | None = None, limit: int = Query(50, le=200), offset: int = 0,
                  principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """会话列表：默认只列当前账号自己的，每个账号一份。archived=false（默认）只看未归档，archived=true 只看归档，archived=all 全部。
    管理员可以加 scope=all 看全部成员的；旧参数 owner=me 仍然接受。"""
    if archived not in ("true", "false", "all"):
        raise ApiError(400, "validation_error", "archived 只能是 true、false 或 all")
    authorize(principal, "sessions", "read")
    workspace_id = str(uuid_or_404(workspace_id, "工作区")) if workspace_id else None
    owner_id = owner_scope(principal, owner or scope)
    with db_session() as db:
        rows, total = repo.list_sessions(
            db, principal.tenant_id, workspace_id=workspace_id, kind=kind, q=q,
            archived=None if archived == "all" else archived == "true",
            owner_id=owner_id, limit=limit, offset=offset,
        )
        latest = repo.latest_run_summary(db, principal.tenant_id, [str(r.id) for r in rows])
        items = [session_dict(r, last_status=latest.get(str(r.id), {}).get("status"), run_count=latest.get(str(r.id), {}).get("count", 0)) for r in rows]
    return {"sessions": items, "total": total, "scope": "me" if owner_id else "all"}


@router.post("/sessions/batch")
def batch_sessions(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """批量整理会话：action 为 archive / unarchive / delete，ids 最多 200 个。逐个处理，单个失败不影响其余。"""
    action = str(body.get("action") or "")
    ids = body.get("ids") or []
    if action not in ("archive", "unarchive", "delete"):
        raise ApiError(400, "validation_error", "action 必须是 archive、unarchive 或 delete")
    if not isinstance(ids, list) or not ids or len(ids) > 200:
        raise ApiError(400, "validation_error", "ids 必须是 1 到 200 个会话 ID")
    results: dict[str, Any] = {}
    purged: list[tuple[str, str, list[str]]] = []
    for raw in dict.fromkeys(str(item) for item in ids):
        try:
            with db_session() as db:
                row = load_session(db, principal, raw, act="delete" if action == "delete" else "update")
                if action == "delete":
                    sid = str(row.id)
                    result = _purge_session_rows(db, request, principal, row)
                    purged.append((principal.tenant_id, sid, result["run_ids"]))
                    results[raw] = {"ok": True, **{k: v for k, v in result.items() if k != "run_ids"}}
                else:
                    _apply_session_patch(db, request, principal, row, {"archived": action == "archive"})
                    results[raw] = {"ok": True}
        except ApiError as exc:
            results[raw] = {"ok": False, "error": exc.message, "code": exc.code}
    removed = sum(_purge_session_objects(*item) for item in purged)
    return {"results": results, "objects_removed": removed}


def _apply_session_patch(db, request: Request, principal: Principal, row, body: dict[str, Any]) -> None:  # noqa: ANN001
    require_owner_or_admin(principal, row.owner_id, "会话")
    now = datetime.now(timezone.utc)
    fields: dict[str, Any] = {}
    if "title" in body:
        title = str(body.get("title") or "").strip()
        if not 1 <= len(title) <= 300:
            raise ApiError(400, "validation_error", "标题长度须在 1 到 300 个字符之间")
        fields["title"] = title
    if "pinned" in body:
        fields["pinned_at"] = now if body["pinned"] else None
    if "archived" in body:
        if body["archived"] and repo.session_active_runs(db, row):
            raise ApiError(409, "conflict", "会话里还有进行中的运行，结束后再归档")
        fields["archived_at"] = now if body["archived"] else None
    repo.update_session(db, row, **fields)
    audit(db, tenant_id=principal.tenant_id, action="session.update", resource_type="session", resource_id=str(row.id),
          actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
          detail={"fields": sorted(fields), "title": row.title})


def _purge_session_rows(db, request: Request, principal: Principal, row) -> dict[str, Any]:  # noqa: ANN001
    require_owner_or_admin(principal, row.owner_id, "会话")
    # 删除会话就是终止它的一切：先给进行中的运行打取消标记，执行器轮询到后会立即强制打断
    cancelled = db.execute(
        update(Run).where(Run.session_id == row.id, Run.status.in_(list(ACTIVE_RUN_STATUSES)))
        .values(cancel_requested=True)
    ).rowcount or 0
    title = row.title
    result = repo.purge_session(db, row)
    audit(db, tenant_id=principal.tenant_id, action="session.delete", resource_type="session", resource_id=str(row.id),
          actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
          detail={"title": title, "cancelled_runs": cancelled, **{k: v for k, v in result.items() if k != "run_ids"}})
    return {**result, "cancelled_runs": cancelled}


def _purge_session_objects(tenant_id: str, session_id: str, run_ids: list[str]) -> int:
    """数据库记录删除后清理对象存储与本地目录；失败只记日志，不影响接口结果。"""
    settings = get_settings()
    store = build_store()
    prefixes = [f"snapshots/{tenant_id}/{session_id}/", f"files/{tenant_id}/{session_id}/"]
    prefixes += [f"artifacts/{tenant_id}/{run_id}/" for run_id in run_ids]
    try:
        removed = sum(store.delete_prefix(prefix) for prefix in prefixes)
    except Exception:  # noqa: BLE001
        logger.exception("清理会话 %s 的对象存储失败", session_id)
        removed = 0
    for path in (settings.workspace_root / tenant_id / session_id, settings.workspace_root / "_arena" / session_id):
        shutil.rmtree(path, ignore_errors=True)
    return removed


@router.patch("/sessions/{session_id}")
def patch_session(session_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    if not any(key in body for key in ("title", "pinned", "archived")):
        raise ApiError(400, "validation_error", "没有要修改的内容：可修改 title、pinned、archived")
    with db_session() as db:
        row = load_session(db, principal, session_id, act="update")
        _apply_session_patch(db, request, principal, row, body)
        return {"session": session_dict(row)}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = load_session(db, principal, session_id, act="delete")
        session_id, tenant_id = str(row.id), principal.tenant_id
        result = _purge_session_rows(db, request, principal, row)
    removed = _purge_session_objects(tenant_id, session_id, result["run_ids"])
    return {"deleted": True, "id": session_id, **{k: v for k, v in result.items() if k != "run_ids"}, "objects_removed": removed}


@router.post("/sessions", status_code=201)
def create_session(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    settings = get_settings()
    runtime = str(body.get("runtime") or "openhands")
    kind = str(body.get("kind") or "task")
    with db_session() as db:
        workspace = None
        if body.get("workspace_id"):
            workspace = db.get(Workspace, uuid_or_404(body["workspace_id"], "工作区"))
            if workspace is None or str(workspace.tenant_id) != principal.tenant_id:
                raise ApiError(404, "not_found", "工作区不存在")
        if workspace is None:
            spaces = repo.list_workspaces(db, principal.tenant_id)
            workspace = spaces[0]
        authorize(principal, "sessions", "create", str(workspace.id))
        if runtime not in RUNTIMES:
            raise ApiError(400, "validation_error", f"未知运行时：{runtime}", {"runtimes": list(RUNTIMES)})
        if kind not in {"task", "chat"}:
            raise ApiError(400, "validation_error", "kind 必须是 task 或 chat")
        if runtime in LOCAL_ONLY_RUNTIMES and settings.sandbox_backend.value != "local":
            raise ApiError(400, "validation_error", f"{runtime} 运行时当前沙箱后端不支持，请改用 local 或 docker 代理模式")
        row = repo.create_session(db, tenant_id=principal.tenant_id, workspace_id=str(workspace.id), owner_id=principal.user_id,
                                  runtime=runtime, title=str(body.get("title") or "新会话")[:300], kind=kind)
        audit(db, tenant_id=principal.tenant_id, action="session.create", resource_type="session", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"runtime": runtime, "kind": kind})
        return {"session": session_dict(row)}


@router.get("/sessions/{session_id}")
def get_session(session_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = load_session(db, principal, session_id, act="read", private=True)
        runs, total = repo.list_runs(db, principal.tenant_id, session_id=session_id, limit=5)
        return {"session": session_dict(row, last_status=runs[0].status if runs else None, run_count=total),
                "recent_runs": [run_dict(r) for r in runs]}


@router.get("/sessions/{session_id}/runs")
def session_runs(session_id: str, limit: int = Query(50, le=200), offset: int = 0,
                 principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        load_session(db, principal, session_id, act="read", private=True)
        runs, total = repo.list_runs(db, principal.tenant_id, session_id=session_id, limit=limit, offset=offset)
        return {"runs": [run_dict(r) for r in runs], "total": total}


@router.post("/sessions/{session_id}/compact")
def compact_session(session_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """请求对会话上下文执行一次压缩：下一轮运行时会以软阈值强制触发 Condenser 压缩。"""
    with db_session() as db:
        row = load_session(db, principal, session_id, act="write", private=True)
        row.meta = {**(row.meta or {}), "compact_requested": True}
        audit(db, tenant_id=principal.tenant_id, action="session.compact", resource_type="session",
              resource_id=session_id, actor_id=principal.user_id, actor_type="user",
              ip=client_ip(request), detail={"queued": True})
    return {"ok": True, "queued": True, "session_id": session_id}


@router.post("/sessions/{session_id}/files", status_code=201)
async def upload_file(session_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    settings = get_settings()
    with db_session() as db:
        row = load_session(db, principal, session_id, act="upload", private=True)
        session_row, tenant_id = row, principal.tenant_id
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type:
        raise ApiError(400, "validation_error", "请使用 multipart/form-data 上传")
    form = await request.form()
    upload = next((v for v in form.values() if hasattr(v, "read") and hasattr(v, "filename")), None)
    if upload is None:
        raise ApiError(400, "validation_error", "缺少文件字段 file")
    filename = safe_filename(str(upload.filename or "file").replace("\\", "/").split("/")[-1][:300])
    limit = settings.max_upload_mb * 1024 * 1024
    digest = hashlib.sha256()
    size = 0
    import tempfile

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix)
    tmp_path = Path(tmp.name)
    try:
        while True:
            chunk = await upload.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise ApiError(413, "validation_error", f"文件超过 {settings.max_upload_mb}MB 上限")
            digest.update(chunk)
            tmp.write(chunk)
        tmp.close()
        key = f"files/{tenant_id}/{session_id}/{digest.hexdigest()}/{filename}"
        build_store().put_file(key, tmp_path, guess_type(filename))
        with db_session() as db:
            sf = repo.add_session_file(db, tenant_id=tenant_id, session=session_row, owner_id=principal.user_id,
                                       filename=filename, size=size, sha256=digest.hexdigest(),
                                       content_type=guess_type(filename), storage_key=key)
            audit(db, tenant_id=tenant_id, action="file.upload", resource_type="session_file", resource_id=str(sf.id),
                  actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
                  detail={"filename": filename, "size": size, "sha256": digest.hexdigest()})
    finally:
        tmp.close()
        tmp_path.unlink(missing_ok=True)
    return {"file": {"id": str(sf.id), "filename": filename, "size": size, "sha256": digest.hexdigest(),
                     "content_type": sf.content_type}}


@router.get("/sessions/{session_id}/artifacts")
def session_artifacts(session_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """会话工作区里现存的文件：每次运行只归档本轮新增或更新的文件，这里从新到旧合并出最新的一份。"""
    with db_session() as db:
        load_session(db, principal, session_id, act="read", private=True)
        rows = repo.latest_session_artifacts(db, principal.tenant_id, session_id)
        total = db.execute(
            select(func.count()).select_from(Run).where(Run.session_id == uuid.UUID(session_id), Run.tenant_id == uuid.UUID(principal.tenant_id))
        ).scalar_one()
    return {"files": [artifact_dict(a) for a in rows], "total": len(rows), "run_count": int(total)}


@router.get("/sessions/{session_id}/files")
def list_files(session_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        load_session(db, principal, session_id, act="read", private=True)
        rows = repo.list_session_files(db, principal.tenant_id, session_id)
    return {"files": [{"id": str(r.id), "filename": r.filename, "size": r.size, "sha256": r.sha256, "content_type": r.content_type,
                       "consumed": r.consumed, "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]}


@router.get("/sessions/{session_id}/files/{file_id}/content")
def file_content(session_id: str, file_id: str, principal: Principal = Depends(require_user)) -> Response:
    """会话附件预览：图片直接把原文件回给浏览器，用于输入框缩略图。"""
    with db_session() as db:
        load_session(db, principal, session_id, act="read", private=True)
        row = repo.get_session_file(db, principal.tenant_id, session_id, uuid_or_404(file_id, "文件"))
        if row is None:
            raise ApiError(404, "not_found", "文件不存在")
        key, content_type, size = row.storage_key, row.content_type, row.size
    # 仅允许常见位图预览，拒绝 SVG 等可携带脚本的“图片”类型，避免同一源下 XSS
    safe_types = {"image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp", "image/bmp"}
    ctype = str(content_type or "").lower()
    if ctype not in safe_types or size > 32 * 1024 * 1024:
        raise ApiError(415, "validation_error", "只支持预览图片文件")
    return Response(build_store().get_bytes(key), media_type=ctype,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.delete("/sessions/{session_id}/files/{file_id}")
def delete_file(session_id: str, file_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """删掉一份还没发出去的上传文件。已经随运行交给智能体的文件是那次运行的一部分，不能删。"""
    with db_session() as db:
        load_session(db, principal, session_id, act="update", private=True)
        row = repo.get_session_file(db, principal.tenant_id, session_id, uuid_or_404(file_id, "文件"))
        if row is None:
            raise ApiError(404, "not_found", "文件不存在")
        if row.consumed:
            raise ApiError(409, "conflict", "这份文件已经随运行交给智能体，不能再删除")
        key, filename, size = row.storage_key, row.filename, row.size
        # 同一份内容重复上传会共用一个对象：还有别的记录在用它时不能删对象
        shared = db.execute(
            select(func.count()).select_from(SessionFile).where(SessionFile.storage_key == key, SessionFile.id != row.id)
        ).scalar_one()
        repo.delete_session_file(db, row)
        audit(db, tenant_id=principal.tenant_id, action="file.delete", resource_type="session_file", resource_id=file_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"filename": filename, "size": size})
    if not shared:
        try:
            build_store().delete(key)
        except Exception:  # noqa: BLE001 - 对象已经不在了也算删掉，不影响接口结果
            logger.warning("删除上传文件对象失败：%s", key, exc_info=True)
    return {"deleted": True, "id": file_id}


@router.post("/runs", status_code=201)
def create_run(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user),
               idempotency_key: str | None = Header(default=None, max_length=200)) -> dict[str, Any]:
    settings = get_settings()
    session_id = str(body.get("session_id") or "")
    text = str(body.get("input") or "").strip()
    if not text:
        raise ApiError(400, "validation_error", "input 不能为空")
    if len(text) > 20000:
        raise ApiError(400, "validation_error", "input 超过 20000 字符")
    scenario = str(body.get("scenario") or "main")
    if scenario not in SCENARIOS:
        raise ApiError(400, "validation_error", f"未知场景：{scenario}", {"scenarios": list(SCENARIOS)})
    requested = body.get("model_profile_id")
    # "platform" 表示明确选用平台级模型（演示模式下就是演示模型），而不是跟随组织默认
    profile_id = "platform" if requested == "platform" else str(uuid_or_404(requested, "模型")) if requested else None
    sandbox_mode = str(body.get("sandbox_mode") or "").strip() or None
    if sandbox_mode and sandbox_mode not in SANDBOX_MODES:
        raise ApiError(400, "validation_error", f"sandbox_mode 必须是 {', '.join(SANDBOX_MODES)} 之一")
    approval_policy = str(body.get("approval_policy") or "").strip() or None
    if approval_policy and approval_policy not in APPROVAL_POLICIES:
        raise ApiError(400, "validation_error", f"approval_policy 必须是 {', '.join(APPROVAL_POLICIES)} 之一")
    network_access = body.get("sandbox_network_access")
    if network_access is not None and not isinstance(network_access, bool):
        raise ApiError(400, "validation_error", "sandbox_network_access 必须是布尔值")
    if settings.sandbox_backend.value == "local" and sandbox_mode and sandbox_mode != "danger-full-access" \
            and not sandbox_available():
        raise ApiError(400, "sandbox_unavailable",
                       "Linux 沙箱需要 bubblewrap（bwrap）；当前环境不可用，请安装或改用 danger-full-access")
    web_search = body.get("web_search")
    if web_search is not None and not isinstance(web_search, bool):
        raise ApiError(400, "validation_error", "web_search 必须是布尔值")
    finance = body.get("finance", True)
    if finance is not None and not isinstance(finance, bool):
        raise ApiError(400, "validation_error", "finance 必须是布尔值")
    plan_mode = bool(body.get("plan_mode"))
    add_dirs_raw = body.get("add_dirs") or []
    if not isinstance(add_dirs_raw, list) or len(add_dirs_raw) > 10:
        raise ApiError(400, "validation_error", "add_dirs 最多 10 个目录")
    add_dirs: list[str] = []
    if add_dirs_raw:
        if settings.sandbox_backend.value == "docker":
            raise ApiError(400, "validation_error", "docker 沙箱不能挂载额外的宿主机目录")
        roots = [settings.workspace_root.resolve(), *settings.add_dir_roots]
        for raw in add_dirs_raw:
            path = Path(str(raw)).expanduser()
            if not path.is_absolute():
                raise ApiError(400, "validation_error", f"add_dirs 必须是绝对路径：{raw}")
            path = path.resolve()
            if not path.is_dir():
                raise ApiError(400, "validation_error", f"add_dirs 目录不存在：{path}")
            if not any(is_within(path, root) for root in roots):
                raise ApiError(400, "validation_error",
                               f"目录不在允许范围：{path}；需在 PLATFORM_ADD_DIR_ROOTS 中配置")
            if str(path) not in add_dirs:
                add_dirs.append(str(path))
    output_dir = str(body.get("output_dir") or "").strip()
    if output_dir:
        if settings.sandbox_backend.value == "docker":
            raise ApiError(400, "validation_error", "docker 沙箱不能把产物导出到宿主机目录")
        raw_path = Path(output_dir).expanduser()
        if not raw_path.is_absolute():
            raise ApiError(400, "validation_error", "output_dir 必须是绝对路径")
        output_path = raw_path.resolve()
        roots = settings.output_roots
        if not roots:
            raise ApiError(400, "validation_error", "未开放产物导出目录；需在 PLATFORM_OUTPUT_ROOTS 中配置")
        if not any(is_within(output_path, root) for root in roots):
            raise ApiError(400, "validation_error",
                           f"导出目录不在允许范围：{output_path}；需在 PLATFORM_OUTPUT_ROOTS 中配置")
        output_dir = str(output_path)
    images_raw = body.get("images") or []
    if not isinstance(images_raw, list) or len(images_raw) > 4:
        raise ApiError(400, "validation_error", "images 最多 4 张图片")
    image_files = []
    with db_session() as db:
        session_row = load_session(db, principal, session_id, act="create", private=True)
        if session_row.archived_at is not None:
            raise ApiError(409, "conflict", "会话已归档，恢复后才能继续对话")
        if session_row.kind == "chat" and scenario != "chat" and "chat" not in SCENARIOS[scenario].get("flows", []):
            scenario = "chat"
        if profile_id and profile_id != "platform":
            available = db.execute(
                select(ModelProfile.id).where(ModelProfile.id == uuid.UUID(profile_id), ModelProfile.tenant_id == uuid.UUID(principal.tenant_id),
                                              ModelProfile.enabled.is_(True))
            ).first()
            if available is None:
                raise ApiError(400, "validation_error", "所选的模型不存在或已停用")
        if repo.budget_exhausted(db, principal.tenant_id):
            raise ApiError(403, "budget_exceeded", "本月模型预算已用完，运行被拒绝",
                           {"limit_usd": float(repo.get_budget(db, principal.tenant_id).monthly_limit_usd)})
        gate_block = blueprint.eval_gate_block(db, principal.tenant_id)
        if gate_block:
            raise ApiError(403, "eval_gate_blocked", "最近一次评估未通过门禁，新的运行已被阻断", gate_block)
        for raw in images_raw:
            file_id = uuid_or_404(raw, "图片")
            row = repo.get_session_file(db, principal.tenant_id, session_id, file_id)
            if row is None:
                raise ApiError(404, "not_found", "图片不存在")
            if row.consumed:
                raise ApiError(409, "conflict", "图片已随之前的运行发出，不能重复使用")
            if str(row.content_type or "").lower() not in {"image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp", "image/bmp"}:
                raise ApiError(400, "validation_error", f"{row.filename} 不是图片")
            if row.size > MAX_VISION_IMAGE_MB * 1024 * 1024:
                raise ApiError(400, "validation_error",
                               f"{row.filename} 超过图片 {MAX_VISION_IMAGE_MB}MB 上限（视觉输入限制）")
            image_files.append(row)
        fingerprint = hashlib.sha256(json.dumps({
            "session_id": session_id, "input": text, "scenario": scenario,
            "sandbox_mode": sandbox_mode, "approval_policy": approval_policy,
            "sandbox_network_access": network_access, "add_dirs": add_dirs, "output_dir": output_dir,
            "images": [str(row.id) for row in image_files], "web_search": web_search, "plan_mode": plan_mode,
            "finance": finance,
        }, sort_keys=True).encode()).hexdigest()
        try:
            run, replayed = repo.create_run(db, session=session_row, owner_id=principal.user_id, input=text, scenario=scenario,
                                            sandbox=settings.sandbox_backend.value, kind=session_row.kind, idempotency_key=idempotency_key,
                                            fingerprint=fingerprint)
        except repo.IdempotencyConflict as exc:
            raise ApiError(422, "validation_error", str(exc)) from exc
        run_id = str(run.id)
        if not replayed:
            if profile_id:
                repo.set_run_meta(db, run_id, "model_profile_id", profile_id)
            if sandbox_mode:
                repo.set_run_meta(db, run_id, "sandbox_mode", sandbox_mode)
            if approval_policy:
                repo.set_run_meta(db, run_id, "approval_policy", approval_policy)
            if network_access is not None:
                repo.set_run_meta(db, run_id, "sandbox_network_access", network_access)
            if add_dirs:
                repo.set_run_meta(db, run_id, "add_dirs", add_dirs)
            if output_dir:
                repo.set_run_meta(db, run_id, "output_dir", output_dir)
            if image_files:
                repo.set_run_meta(db, run_id, "images", [row.filename for row in image_files])
            if web_search is not None:
                repo.set_run_meta(db, run_id, "web_search", web_search)
            if finance is not None:
                repo.set_run_meta(db, run_id, "finance", bool(finance))
            if plan_mode:
                repo.set_run_meta(db, run_id, "plan_mode", True)
            audit(db, tenant_id=principal.tenant_id, action="run.create", resource_type="run", resource_id=run_id,
                  actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
                  detail={"session_id": session_id, "scenario": scenario, "kind": session_row.kind, "input": text[:500],
                          "model_profile_id": profile_id, "sandbox_mode": sandbox_mode,
                          "approval_policy": approval_policy, "sandbox_network_access": network_access,
                          "add_dirs": add_dirs, "output_dir": output_dir,
                          "images": [row.filename for row in image_files], "web_search": web_search,
                          "finance": finance})
    if not replayed:
        job_id = enqueue("chat" if session_row.kind == "chat" else "start", run_id)
        with db_session() as db:
            repo.update_run_meta(db, run_id, queue_job_id=job_id)
        run.queue_job_id = job_id
    return {"run": run_dict(run), "replayed": replayed}


@router.get("/runs")
def list_runs(session_id: str | None = None, status: str | None = None, scope: str = "me", limit: int = Query(50, le=200), offset: int = 0,
              principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """运行列表：默认只列当前账号自己发起的；管理员可以加 scope=all。"""
    authorize(principal, "runs", "read")
    session_id = str(uuid_or_404(session_id, "会话")) if session_id else None
    owner_id = owner_scope(principal, scope)
    with db_session() as db:
        runs, total = repo.list_runs(db, principal.tenant_id, session_id=session_id, status=status, owner_id=owner_id, limit=limit, offset=offset)
        return {"runs": [run_dict(r) for r in runs], "total": total, "scope": "me" if owner_id else "all"}


@router.get("/runs/{run_id}")
def get_run(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        run = load_run(db, principal, run_id, act="read", private=True)
        artifacts = repo.list_artifacts(db, principal.tenant_id, run_id)
        approvals = repo.list_approvals_for_run(db, principal.tenant_id, run_id)
        return {"run": run_dict(run, artifact_count=len(artifacts)), "artifacts": [artifact_dict(a) for a in artifacts],
                "approvals": [approval_dict(a, run_status=run.status,
                                           allowed_decisions=list(RUNTIME_DECISIONS.get(run.runtime, ())) if a.status == "pending" else None,
                                           runtime=run.runtime)
                              for a in approvals]}


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    from agentplatform.contracts import ACTIVE_RUN_STATUSES

    with db_session() as db:
        run = load_run(db, principal, run_id, act="cancel")
        if run.owner_id != uuid.UUID(principal.user_id) and principal.role != "admin":
            raise ApiError(403, "forbidden", "只能取消自己的运行")
        if run.status not in ACTIVE_RUN_STATUSES:
            raise ApiError(409, "conflict", f"运行已结束（{run.status}）")
        tenant_id, run_key, session_id = str(run.tenant_id), str(run.id), str(run.session_id)
        status_before = run.status
        repo.request_cancel(db, principal.tenant_id, run_id)
        if status_before in ("queued", "waiting_approval", "paused"):
            # 还没有执行线程，或者线程已经退出：立即收尾，不必等执行节点巡检
            repo.set_run_status(db, run_id, "cancelled", finished=True)
            for closed in repo.close_pending_approvals(db, tenant_id=tenant_id, run_id=run_id,
                                                       note="运行已取消，审批自动关闭"):
                repo.append_event(db, run_id=run_key, tenant_id=tenant_id, session_id=session_id, kind="approval",
                                  agent="system", title="审批已自动关闭", body=closed.title,
                                  data={"approval_id": str(closed.id), "status": "cancelled"}, ts=time.time())
            repo.append_event(db, run_id=run_key, tenant_id=tenant_id, session_id=session_id, kind="status",
                              agent="system", title="运行已取消", body="cancelled",
                              data={"detail": "停止请求已生效", "cancelled": True}, ts=time.time())
        else:
            # 运行中：执行器会在数百毫秒内看到标记并中断运行时；这里先给前端一个即时反馈
            repo.append_event(db, run_id=run_key, tenant_id=tenant_id, session_id=session_id, kind="status",
                              agent="system", title="正在停止", body="running",
                              data={"detail": "停止请求已收到，正在终止执行", "cancelling": True}, ts=time.time())
        audit(db, tenant_id=tenant_id, action="run.cancel", resource_type="run", resource_id=run_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"status_before": status_before})
        run = repo.get_run(db, principal.tenant_id, run_id)
        return {"run": run_dict(run)}


@router.post("/runs/{run_id}/pause")
def pause_run(run_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        run = load_run(db, principal, run_id, act="cancel")
        if run.owner_id != uuid.UUID(principal.user_id) and principal.role != "admin":
            raise ApiError(403, "forbidden", "只能暂停自己的运行")
        if run.status != "running":
            raise ApiError(409, "conflict", "只有运行中的任务可以暂停")
        repo.request_pause(db, principal.tenant_id, run_id)
        audit(db, tenant_id=principal.tenant_id, action="run.pause", resource_type="run", resource_id=run_id,
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request))
        run = repo.get_run(db, principal.tenant_id, run_id)
        return {"run": run_dict(run)}


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, after: int = 0, limit: int = Query(500, le=2000), principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "events", "read")
    with db_session() as db:
        run = load_run(db, principal, run_id, act="read", private=True)
        events = repo.list_events(db, principal.tenant_id, run_id, after_seq=after, limit=limit)
        return {"events": [event_dict(e) for e in events], "status": run.status, "last_seq": events[-1].seq if events else after}


@router.get("/runs/{run_id}/stream")
async def run_stream(run_id: str, request: Request, after: int = 0, since_seq: int = 0,
                     principal: Principal = Depends(require_user)) -> StreamingResponse:
    authorize(principal, "events", "read")
    with db_session() as db:
        load_run(db, principal, run_id, act="read", private=True)
    header = request.headers.get("last-event-id")
    start = max(after, since_seq, 0)
    if header and header.isdigit():
        start = max(start, int(header))
    generator = event_stream(principal.tenant_id, run_id, start)
    return StreamingResponse(generator, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@router.get("/runs/{run_id}/artifacts")
def run_artifacts(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        load_run(db, principal, run_id, act="read", private=True)
        rows = repo.list_artifacts(db, principal.tenant_id, run_id)
        return {"artifacts": [artifact_dict(a) for a in rows]}


@router.get("/runs/{run_id}/digest")
def run_digest(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """两个平台一致性验收用：产物摘要与事件序列摘要。"""
    with db_session() as db:
        run = load_run(db, principal, run_id, act="read", private=True)
        events = repo.list_events(db, principal.tenant_id, run_id, after_seq=0, limit=100000)
        files = repo.list_artifacts(db, principal.tenant_id, run_id)
        return {"run_id": run_id, "status": run.status, "artifact_digest": run.artifact_digest,
                "artifact_digest_recomputed": _digest_files(files), "event_digest": run.event_digest,
                "event_digest_recomputed": repo.event_digest([event_dict(e) for e in events]),
                "event_count": len(events), "artifact_count": len(files)}


def _digest_files(rows: list) -> str:  # noqa: ANN001
    h = hashlib.sha256()
    for row in sorted(rows, key=lambda r: r.name):
        h.update(f"{row.name}\n{row.sha256}\n".encode("utf-8"))
    return h.hexdigest()


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, request: Request, principal: Principal = Depends(require_user)) -> StreamingResponse:
    with db_session() as db:
        row = load_artifact(db, principal, artifact_id)
        name, key, size, digest = row.name, row.storage_key, row.size, row.sha256
        audit(db, tenant_id=principal.tenant_id, action="artifact.download", resource_type="artifact", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"run_id": str(row.run_id), "name": name, "size": size, "sha256": digest})
    store = build_store()
    if not store.exists(key):
        raise ApiError(410, "not_found", "产物已过期或不存在")
    filename = quote(name.rsplit("/", 1)[-1], safe="")
    return StreamingResponse(store.stream(key), media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename=\"artifact-{digest[:16]}\"; filename*=UTF-8''{filename}",
        "Content-Length": str(size), "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "X-Artifact-SHA256": digest,
    })


@router.get("/artifacts/{artifact_id}/content")
def artifact_content(artifact_id: str, request: Request, principal: Principal = Depends(require_user)) -> Response:
    """小文本产物的预览；其余类型返回 415，前端改走下载。"""
    with db_session() as db:
        row = load_artifact(db, principal, artifact_id)
        name, key, size = row.name, row.storage_key, row.size
        audit(db, tenant_id=principal.tenant_id, action="artifact.read", resource_type="artifact", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"run_id": str(row.run_id), "name": name, "size": size, "sha256": row.sha256})
    if size > 512 * 1024:
        raise ApiError(415, "validation_error", "文件过大，请下载查看")
    data = build_store().get_bytes(key)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError(415, "validation_error", "二进制文件，请下载查看") from None
    if "\x00" in text[:4096]:
        raise ApiError(415, "validation_error", "二进制文件，请下载查看")
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'"})


EDITABLE_ARTIFACT_EXT = {".txt", ".md", ".markdown", ".json", ".csv", ".tsv"}


@router.put("/artifacts/{artifact_id}/content")
async def update_artifact_content(artifact_id: str, request: Request,
                                  principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """在线可编辑预览：编辑文本类产物（txt/md/json/csv/tsv）并回写对象存储与哈希。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise ApiError(422, "validation_error", "请求体必须是 JSON") from None
    content = body.get("content") if isinstance(body, dict) else None
    if not isinstance(content, str):
        raise ApiError(422, "validation_error", "content 必须是字符串")
    data = content.encode("utf-8")
    if len(data) > 512 * 1024:
        raise ApiError(413, "validation_error", "文件超过 512KB，请下载后编辑")
    if "\x00" in content:
        raise ApiError(422, "validation_error", "文本不能包含 NUL 字符")
    with db_session() as db:
        row = load_artifact(db, principal, artifact_id)
        authorize(principal, "artifacts", "upload", str(row.workspace_id))
        suffix = Path(row.name).suffix.lower()
        if suffix not in EDITABLE_ARTIFACT_EXT:
            raise ApiError(415, "validation_error", "仅支持在线编辑 txt/md/json/csv/tsv；Office/PDF 请下载或由 Agent 修改")
        if suffix == ".json":
            try:
                json.loads(content)
            except json.JSONDecodeError as exc:
                raise ApiError(422, "validation_error", f"JSON 格式无效：{exc.msg}") from None
        store = build_store()
        if not store.exists(row.storage_key):
            raise ApiError(410, "not_found", "产物已过期或不存在")
        digest = hashlib.sha256(data).hexdigest()
        old_sha, old_size = row.sha256, row.size
        store.put_bytes(row.storage_key, data, guess_type(row.name))
        row.size = len(data)
        row.sha256 = digest
        db.flush()
        audit(db, tenant_id=principal.tenant_id, action="artifact.edit", resource_type="artifact",
              resource_id=str(row.id), actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"run_id": str(row.run_id), "name": row.name, "old_sha256": old_sha, "sha256": digest,
                      "old_size": old_size, "size": len(data)})
        result = artifact_dict(row)
    return {"artifact": result, "edited": True}
