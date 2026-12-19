"""Harness 蓝图治理 API：Hook、权限策略、技能、工具/MCP、沙箱、记忆、上下文、多智能体、评估、配置与通道、Trace。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request

from agentplatform import blueprint, repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.db import db_session
from agentplatform.models import Run, Session as SessionRow, Workspace
from agentplatform.queue import enqueue

from .deps import ApiError, Principal, authorize, client_ip, require_user, run_dict, uuid_or_404

router = APIRouter(prefix="/v1/harness", tags=["harness-blueprint"])


def _read(principal: Principal) -> None:
    authorize(principal, "blueprint", "read")


def _write(principal: Principal) -> None:
    authorize(principal, "blueprint", "write")


def _audit(db: Any, request: Request, principal: Principal, action: str, resource_type: str, resource_id: str,
           detail: dict[str, Any] | None = None) -> None:
    audit(db, tenant_id=principal.tenant_id, action=f"blueprint.{action}", resource_type=resource_type,
          resource_id=resource_id, actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
          detail=detail or {})


def _call(fn, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN001, ANN401
    try:
        return fn(*args, **kwargs)
    except KeyError as exc:
        raise ApiError(404, "not_found", str(exc).strip("'")) from exc
    except ValueError as exc:
        raise ApiError(400, "validation_error", str(exc)) from exc


# ============================================================ Hook 中心

@router.get("/hooks")
def list_hooks(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        blueprint.ensure_defaults(db, principal.tenant_id)
        return {
            "hooks": blueprint.list_hooks(db, principal.tenant_id),
            "stats": blueprint.hook_stats(db, principal.tenant_id),
            "executions": blueprint.hook_executions(db, principal.tenant_id, limit=80),
            "events": list(blueprint.HOOK_EVENTS),
            "impls": sorted(blueprint.HOOK_IMPLS),
        }


@router.post("/hooks", status_code=201)
def create_hook(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        hook = _call(blueprint.create_hook, db, principal.tenant_id, body)
        _audit(db, request, principal, "hook.create", "hook", hook["name"], {"event": hook["event"], "impl": hook["impl"]})
        return {"hook": hook}


@router.put("/hooks/{name}")
def update_hook(name: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        hook = _call(blueprint.update_hook, db, principal.tenant_id, name, body)
        _audit(db, request, principal, "hook.update", "hook", name, {"fields": sorted(k for k in body if k != "options")})
        return {"hook": hook}


@router.delete("/hooks/{name}")
def delete_hook(name: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        deleted = blueprint.delete_hook(db, principal.tenant_id, name)
        if not deleted:
            raise ApiError(404, "not_found", "Hook 不存在")
        _audit(db, request, principal, "hook.delete", "hook", name)
        return {"deleted": True, "name": name}


@router.post("/hooks/test")
def test_hook(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        blueprint.ensure_defaults(db, principal.tenant_id)
        return _call(blueprint.test_hook, db, principal.tenant_id, body)


# ============================================================ 权限策略

@router.get("/policy")
def get_policy(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        blueprint.ensure_defaults(db, principal.tenant_id)
        return {
            "rules": blueprint.list_policy_rules(db, principal.tenant_id),
            "tokens": blueprint.list_tokens(db, principal.tenant_id, limit=60),
            "logs": blueprint.policy_logs(db, principal.tenant_id, limit=80),
            "roles": ["admin", "approver", "member", "subagent", "worker", "viewer"],
            "effects": list(blueprint.POLICY_EFFECTS),
        }


@router.post("/policy/rules", status_code=201)
def create_policy_rule(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        rule = _call(blueprint.save_policy_rule, db, principal.tenant_id, body)
        _audit(db, request, principal, "policy.create", "policy_rule", rule["name"], {"effect": rule["effect"]})
        return {"rule": rule}


@router.put("/policy/rules/{name}")
def update_policy_rule(name: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        rule = _call(blueprint.save_policy_rule, db, principal.tenant_id, body, name=name)
        _audit(db, request, principal, "policy.update", "policy_rule", rule["name"], {"fields": sorted(body)})
        return {"rule": rule}


@router.delete("/policy/rules/{name}")
def delete_policy_rule(name: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_policy_rule(db, principal.tenant_id, name):
            raise ApiError(404, "not_found", "策略规则不存在")
        _audit(db, request, principal, "policy.delete", "policy_rule", name)
        return {"deleted": True, "name": name}


@router.post("/policy/check")
def check_policy(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return _call(blueprint.policy_simulate, db, principal.tenant_id, body)


@router.post("/policy/tokens/{token_id}/consume")
def consume_token(token_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        ok = blueprint.consume_token(db, principal.tenant_id, token_id)
        if not ok:
            raise ApiError(409, "conflict", "能力令牌已过期或次数已用尽")
        return {"consumed": True, "token_id": token_id}


# ============================================================ 技能中心

@router.get("/skills")
def list_skills(workspace_id: str | None = None, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        skills = blueprint.list_skills(db, principal.tenant_id, workspace_id)
        return {
            "skills": skills, "total": len(skills),
            "enabled": sum(1 for skill in skills if skill["enabled"]),
            "custom": sum(1 for skill in skills if skill["source"] == "custom"),
            "mcp_bound": sum(1 for skill in skills if skill.get("mcp_servers")),
        }


@router.get("/skills/lockfile")
def get_skill_lockfile(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        lockfile = blueprint.skill_lockfile(db, principal.tenant_id)
        return {"lockfile": lockfile, "total": len(lockfile)}


def _import_document(body: dict[str, Any]) -> Any:
    """读取导入原文（JSON/YAML 文本）或直接的结构化配置。"""
    for key in ("text", "raw", "content"):
        value = body.get(key)
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                raise ApiError(400, "validation_error", "配置内容不能为空")
            try:
                return json.loads(raw)
            except Exception:  # noqa: BLE001 - 继续尝试 YAML
                pass
            try:
                import yaml  # type: ignore

                parsed = yaml.safe_load(raw)
            except Exception as exc:  # noqa: BLE001
                raise ApiError(400, "validation_error", "配置不是合法的 JSON 或 YAML") from exc
            if parsed is None:
                raise ApiError(400, "validation_error", "配置内容不能为空")
            return parsed
    return body


@router.post("/skills/import")
def import_skills(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """批量导入技能配置：支持 JSON/YAML 文本、单个对象、数组或 {skills: [...]}。"""
    _write(principal)
    doc = _import_document(body)
    if isinstance(doc, dict) and isinstance(doc.get("skills"), list):
        entries = doc["skills"]
    elif isinstance(doc, list):
        entries = doc
    elif isinstance(doc, dict) and any(k in doc for k in ("name", "description", "content")):
        entries = [doc]
    else:
        raise ApiError(400, "validation_error", "技能配置应为对象、数组或 {skills: [...]}")
    if not entries:
        raise ApiError(400, "validation_error", "没有可导入的技能")
    if len(entries) > 100:
        raise ApiError(400, "validation_error", "一次最多导入 100 个技能")
    created: list[str] = []
    failed: list[dict[str, str]] = []
    with db_session() as db:
        for index, entry in enumerate(entries):
            label = f"#{index + 1}"
            try:
                if not isinstance(entry, dict):
                    raise ValueError("技能条目必须是对象")
                item = dict(entry)
                label = str(item.get("name") or label)
                if not item.get("content"):
                    item["content"] = item.get("body") or item.get("instructions") or item.get("markdown") or ""
                if not item.get("description"):
                    item["description"] = item.get("summary") or item.get("title") or ""
                if isinstance(item.get("files"), list):
                    files: dict[str, str] = {}
                    for file_entry in item["files"]:
                        if isinstance(file_entry, dict) and file_entry.get("name"):
                            files[str(file_entry["name"])] = str(file_entry.get("content") or "")
                    item["files"] = files
                for key in ("tags", "allowed_tools", "mcp_servers"):
                    if isinstance(item.get(key), str):
                        item[key] = [part.strip() for part in item[key].split(",") if part.strip()]
                skill = _call(blueprint.create_skill, db, principal.tenant_id, item)
                created.append(skill["name"])
            except (ApiError, KeyError, ValueError) as exc:
                message = exc.message if isinstance(exc, ApiError) else str(exc).strip("'")
                failed.append({"name": label, "error": message})
        if created:
            _audit(db, request, principal, "skill.import", "skill", ",".join(created[:10]),
                   {"created": len(created), "failed": len(failed)})
    return {"created": created, "failed": failed, "total": len(created)}


@router.get("/skills/{name}")
def get_skill(name: str, workspace_id: str | None = None, tool: str = "",
              principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return {"skill": _call(blueprint.skill_detail, db, principal.tenant_id, name, workspace_id, tool)}


@router.post("/skills", status_code=201)
def create_skill(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        skill = _call(blueprint.create_skill, db, principal.tenant_id, body)
        _audit(db, request, principal, "skill.create", "skill", skill["name"], {"version": skill.get("version")})
        return {"skill": skill}


@router.put("/skills/{name}")
def toggle_skill(name: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if set(body.keys()) - {"enabled"}:
            skill = _call(blueprint.update_skill, db, principal.tenant_id, name, body)
            _audit(db, request, principal, "skill.update", "skill", name,
                   {"version": skill.get("version"), "fields": sorted(k for k in body if k != "enabled")})
            return {"skill": skill}
        skill = _call(blueprint.set_skill_enabled, db, principal.tenant_id, name, bool(body.get("enabled", True)))
        _audit(db, request, principal, "skill.toggle", "skill", name, {"enabled": skill["enabled"]})
        return {"skill": skill}


@router.delete("/skills/{name}")
def delete_skill(name: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_skill(db, principal.tenant_id, name):
            raise ApiError(400, "validation_error", "只能删除自定义技能；内置与工作区技能请停用")
        _audit(db, request, principal, "skill.delete", "skill", name)
        return {"deleted": True, "name": name}


@router.post("/skills/{name}/load")
def load_skill(name: str, workspace_id: str | None = None, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        detail = _call(blueprint.skill_detail, db, principal.tenant_id, name, workspace_id)
        return {"skill": detail, "loaded": True}


@router.post("/skills/{name}/run")
def run_skill(name: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        result = _call(blueprint.run_skill_script, db, principal.tenant_id, name, body or {})
        _audit(db, request, principal, "skill.run", "skill", name,
               {"script": result.get("script"), "exit_code": result.get("exit_code"), "duration_ms": result.get("duration_ms")})
        return {"result": result}


@router.post("/skills/{name}/resource")
def skill_resource(name: str, body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        resource = _call(blueprint.read_skill_resource, db, principal.tenant_id, name,
                         str(body.get("path") or body.get("resource_path") or ""))
        return {"resource": resource}


@router.post("/skills/{name}/rollback")
def rollback_skill(name: str, request: Request, body: dict[str, Any] | None = None,
                   principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    payload = body or {}
    with db_session() as db:
        skill = _call(blueprint.rollback_skill, db, principal.tenant_id, name,
                      str(payload.get("version") or ""), str(payload.get("new_version") or ""))
        _audit(db, request, principal, "skill.rollback", "skill", name,
               {"version": skill.get("version"), "restored_from": payload.get("version")})
        return {"skill": skill}


@router.post("/skills/{name}/review")
def review_skill(name: str, body: dict[str, Any], request: Request,
                 principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """技能供应链审核：approve 放行 / reject 拒绝；高危静态扫描结果不允许放行。"""
    _write(principal)
    with db_session() as db:
        skill = _call(blueprint.review_skill, db, principal.tenant_id, name, body or {})
        _audit(db, request, principal, "skill.review", "skill", name,
               {"decision": body.get("decision"), "review_status": skill.get("review_status"),
                "scan_ok": (skill.get("scan") or {}).get("ok")})
        return {"skill": skill}


# ============================================================ 工具与 MCP

@router.post("/mcp/{server_id}/skills/discover")
def discover_mcp_skills(server_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """Skills over MCP：发现 MCP 服务发布的技能（仅元数据，不自动启用）。"""
    _read(principal)
    with db_session() as db:
        return _call(blueprint.discover_mcp_skills, db, principal.tenant_id, server_id)


@router.post("/mcp/{server_id}/skills/import")
def import_mcp_skills(server_id: str, request: Request, body: dict[str, Any] | None = None,
                      principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """Skills over MCP：导入技能包到 Skill Hub（进入 pending 审核态，审核通过前不可启用）。"""
    _write(principal)
    with db_session() as db:
        result = _call(blueprint.import_mcp_skills, db, principal.tenant_id, server_id, body or {})
        _audit(db, request, principal, "mcp.skill.import", "mcp_server", server_id,
               {"imported": result.get("imported"), "skipped": len(result.get("skipped") or [])})
        return result


# ============================================================ 办公套件 SaaS MCP 连接器

@router.get("/saas")
def list_saas_connectors(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.list_saas_connectors(db, principal.tenant_id)


@router.post("/saas/{name}", status_code=201)
def save_saas_connector(name: str, body: dict[str, Any], request: Request,
                        principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """创建/更新 SaaS 办公套件 MCP 连接器：只保存 credential_env，不接受明文凭据。"""
    _write(principal)
    with db_session() as db:
        connector = _call(blueprint.save_saas_connector, db, principal.tenant_id, name, body or {})
        _audit(db, request, principal, "saas.save", "saas_connector", name,
               {"provider": connector.get("provider"), "host": connector.get("host"),
                "approval_required": connector.get("approval_required")})
        return {"connector": connector}


@router.put("/saas/{name}")
def update_saas_connector(name: str, body: dict[str, Any], request: Request,
                          principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        connector = _call(blueprint.save_saas_connector, db, principal.tenant_id, name, body or {})
        _audit(db, request, principal, "saas.update", "saas_connector", name,
               {"provider": connector.get("provider"), "host": connector.get("host")})
        return {"connector": connector}


@router.delete("/saas/{name}")
def delete_saas_connector(name: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_saas_connector(db, principal.tenant_id, name):
            raise ApiError(404, "not_found", "SaaS 连接器不存在")
        _audit(db, request, principal, "saas.delete", "saas_connector", name)
        return {"deleted": True, "name": name}


# ============================================================ 工具与 MCP（续）

@router.get("/tools")
def list_tools(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        catalog = blueprint.tool_catalog(db, principal.tenant_id)
        return {**catalog, "runtime": "openhands", "risk_labels": {
            "read": "只读", "write": "写入", "destructive": "破坏性", "openWorld": "开放世界"}}


@router.get("/mcp")
def list_mcp(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return {**blueprint.mcp_servers(db, principal.tenant_id),
                "calls": blueprint.mcp_calls(db, principal.tenant_id, limit=60)}


def _extract_mcp_entries(doc: Any) -> list[tuple[str, dict[str, Any]]]:
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(doc, list):
        for entry in doc:
            if isinstance(entry, dict):
                name = str(entry.get("name") or entry.get("id") or "").strip()
                entries.append((name, entry))
        return entries
    if not isinstance(doc, dict):
        return entries
    for key in ("mcpServers", "mcp_servers", "servers", "mcp"):
        if isinstance(doc.get(key), (dict, list)):
            return _extract_mcp_entries(doc[key])
    if any(key in doc for key in ("command", "url", "serverUrl", "type", "transport")):
        return [(str(doc.get("name") or doc.get("id") or "").strip(), doc)]
    for name, cfg in doc.items():
        if isinstance(cfg, dict):
            entries.append((str(name), cfg))
    return entries


@router.post("/mcp/import")
def import_mcp(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """导入 MCP 服务配置：支持 {mcpServers: {...}}、{servers: [...]}、数组或单对象。"""
    _write(principal)
    doc = _import_document(body)
    entries = _extract_mcp_entries(doc)
    if not entries:
        raise ApiError(400, "validation_error", "没有解析到 MCP 服务配置（需包含 command 或 url）")
    if len(entries) > 100:
        raise ApiError(400, "validation_error", "一次最多导入 100 个 MCP 服务")
    created: list[str] = []
    failed: list[dict[str, str]] = []
    with db_session() as db:
        for index, (name, cfg) in enumerate(entries):
            label = name or f"#{index + 1}"
            try:
                if not isinstance(cfg, dict):
                    raise ValueError("MCP 服务配置必须是对象")
                payload = dict(cfg)
                if not payload.get("name"):
                    payload["name"] = name
                if not name:
                    raise ValueError("缺少服务名（name）")
                server = _call(blueprint.save_mcp_server, db, principal.tenant_id, name, payload)
                created.append(server["id"])
            except (ApiError, KeyError, ValueError) as exc:
                message = exc.message if isinstance(exc, ApiError) else str(exc).strip("'")
                failed.append({"name": label, "error": message})
        if created:
            _audit(db, request, principal, "mcp.import", "mcp_server", ",".join(created[:10]),
                   {"created": len(created), "failed": len(failed)})
    return {"created": created, "failed": failed, "total": len(created)}


@router.get("/mcp/{server_id}")
def get_mcp(server_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        server = blueprint.get_mcp_server(db, principal.tenant_id, server_id)
        if server is None:
            raise ApiError(404, "not_found", "自定义 MCP 服务不存在")
        return {"server": server}


@router.put("/mcp/{server_id}")
def update_mcp(server_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if blueprint.get_mcp_server(db, principal.tenant_id, server_id) is None:
            raise ApiError(404, "not_found", "自定义 MCP 服务不存在")
        payload = dict(body or {})
        payload["name"] = payload.get("name") or server_id
        try:
            server = _call(blueprint.save_mcp_server, db, principal.tenant_id, server_id, payload)
        except (ApiError, KeyError, ValueError) as exc:
            message = exc.message if isinstance(exc, ApiError) else str(exc).strip("'")
            raise ApiError(400, "validation_error", message) from exc
        _audit(db, request, principal, "mcp.update", "mcp_server", server_id)
        return {"server": server}


@router.delete("/mcp/{server_id}")
def delete_mcp(server_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_mcp_server(db, principal.tenant_id, server_id):
            raise ApiError(400, "validation_error", "只能删除导入的自定义 MCP 服务")
        _audit(db, request, principal, "mcp.delete", "mcp_server", server_id)
        return {"deleted": True, "id": server_id}


@router.post("/tools/simulate")
def simulate_tool(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        blueprint.ensure_defaults(db, principal.tenant_id)
        return _call(blueprint.tool_simulate, db, principal.tenant_id, body)


# ============================================================ 沙箱与工作区

@router.get("/sandbox")
def get_sandbox(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.sandbox_info(db, principal.tenant_id)


@router.put("/sandbox")
def update_sandbox(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        info = _call(blueprint.update_sandbox_config, db, principal.tenant_id, body)
        _audit(db, request, principal, "sandbox.update", "sandbox", "tenant", {"config": info["config"]})
        return info


# ============================================================ 记忆中心

@router.get("/memory")
def get_memory(q: str = "", type: str = "", limit: int = 200, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        memories = blueprint.list_memory(db, principal.tenant_id, q=q, mtype=type, limit=limit)
        return {"memories": memories, "stats": blueprint.memory_stats(db, principal.tenant_id),
                "types": [{"id": key, "label": blueprint.MEMORY_TYPE_LABEL[key]} for key in blueprint.MEMORY_TYPES]}


@router.post("/memory", status_code=201)
def create_memory(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        memory = _call(blueprint.add_memory, db, principal.tenant_id, body)
        _audit(db, request, principal, "memory.create", "memory", memory["id"], {"type": memory["type"]})
        return {"memory": memory}


@router.get("/memory/export")
def export_memory(session_id: str = "", principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        memories = _call(blueprint.export_session_memory, db, principal.tenant_id, session_id)
        return {"session_id": session_id, "memories": memories, "total": len(memories),
                "stats": blueprint.memory_stats(db, principal.tenant_id)}


@router.post("/memory/search")
def search_memory(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    query = str(body.get("query") or "").strip()
    types = body.get("types") if isinstance(body.get("types"), list) else None
    k = max(1, min(int(body.get("k") or 6), 20))
    scope = body.get("scope") if isinstance(body.get("scope"), dict) else None
    workspace_id = str(body.get("workspace_id") or "") or None
    with db_session() as db:
        hits = blueprint.search_memory(db, principal.tenant_id, query, types=types, k=k,
                                       scope=scope, workspace_id=workspace_id)
        return {"query": query, "hits": hits, "total": len(hits),
                "mode": "hybrid(keyword+char-vector+importance+decay)"}


@router.put("/memory/{memory_id}")
def update_memory(memory_id: str, body: dict[str, Any], request: Request,
                  principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        memory = _call(blueprint.update_memory, db, principal.tenant_id, memory_id, body)
        _audit(db, request, principal, "memory.update", "memory", memory_id, {"fields": sorted(body)})
        return {"memory": memory}


@router.post("/memory/{memory_id}/forget")
def forget_memory(memory_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        result = _call(blueprint.forget_memory, db, principal.tenant_id, memory_id)
        _audit(db, request, principal, "memory.forget", "memory", memory_id)
        return result


@router.delete("/memory/{memory_id}")
def delete_memory(memory_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_memory(db, principal.tenant_id, memory_id):
            raise ApiError(404, "not_found", "记忆不存在")
        _audit(db, request, principal, "memory.delete", "memory", memory_id)
        return {"deleted": True, "id": memory_id}


# ============================================================ 上下文与提示词

@router.get("/context")
def get_context(session_id: str | None = None, workspace_id: str | None = None, prompt: str = "",
                principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.preview_context(db, principal.tenant_id, session_id=session_id,
                                         workspace_id=workspace_id, prompt=prompt)


@router.put("/context")
def update_context(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        _call(blueprint.update_context_config, db, principal.tenant_id, body)
        _audit(db, request, principal, "context.update", "context", "tenant", {"fields": sorted(body)})
        return blueprint.preview_context(db, principal.tenant_id, prompt=str(body.get("prompt") or ""))


@router.post("/context/preview")
def preview_context(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.preview_context(db, principal.tenant_id, session_id=body.get("session_id"),
                                         workspace_id=body.get("workspace_id"), prompt=str(body.get("prompt") or ""))


# ============================================================ 多智能体治理

@router.get("/swarm")
def get_swarm(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        data = blueprint.swarm_events(db, principal.tenant_id, limit=80)
        data["config"] = blueprint.get_swarm_config(db, principal.tenant_id)
        return data


@router.put("/swarm")
def update_swarm(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        config = _call(blueprint.update_swarm_config, db, principal.tenant_id, body)
        _audit(db, request, principal, "swarm.update", "swarm", "tenant", config)
        data = blueprint.swarm_events(db, principal.tenant_id, limit=80)
        data["config"] = config
        return data


# ============================================================ 评估与可观测

@router.get("/eval")
def get_eval(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return _call(blueprint.eval_overview, db, principal.tenant_id)


@router.post("/eval/run")
def run_eval(request: Request, body: dict[str, Any] | None = None,
             principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        rec = _call(blueprint.run_eval, db, principal.tenant_id, body or {})
        _audit(db, request, principal, "eval.run", "eval", rec["id"],
               {"q": rec["q"], "c": rec["c"], "e": rec["e"], "gate_passed": rec["gate_passed"],
                "variant": rec.get("variant")})
        return {"run": rec}


@router.post("/eval/collect")
def collect_failed_runs(request: Request, body: dict[str, Any] | None = None,
                        principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    payload = body or {}
    with db_session() as db:
        if payload.get("run_id"):
            run_uuid = uuid_or_404(str(payload["run_id"]), "运行")
            case = _call(blueprint.convert_failed_run, db, principal.tenant_id, run_uuid)
            _audit(db, request, principal, "eval.collect", "eval_case", case["id"], {"run_id": str(run_uuid)})
            return {"case": case, "cases": [case], "total": 1}
        try:
            limit = int(payload.get("limit") or 10)
        except (TypeError, ValueError):
            limit = 10
        cases = blueprint.auto_collect_failed_runs(db, principal.tenant_id, limit=limit)
        _audit(db, request, principal, "eval.collect", "eval", "tenant", {"count": len(cases)})
        return {"cases": cases, "total": len(cases)}


@router.get("/eval/feedback")
def eval_feedback(limit: int = 50, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        overview = _call(blueprint.eval_overview, db, principal.tenant_id)
        rows = blueprint.list_feedback(db, principal.tenant_id, limit=limit)
        return {"feedback": overview.get("feedback") or {}, "items": rows, "total": len(rows)}


@router.post("/eval/cases", status_code=201)
def create_eval_case(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        case = _call(blueprint.create_eval_case, db, principal.tenant_id, body)
        _audit(db, request, principal, "eval_case.create", "eval_case", case["id"], {"name": case["name"]})
        return {"case": case}


@router.put("/eval/cases/{case_id}")
def update_eval_case(case_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        case = _call(blueprint.update_eval_case, db, principal.tenant_id, case_id, body)
        _audit(db, request, principal, "eval_case.update", "eval_case", case_id, {"name": case["name"]})
        return {"case": case}


@router.delete("/eval/cases/{case_id}")
def delete_eval_case(case_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        if not blueprint.delete_eval_case(db, principal.tenant_id, case_id):
            raise ApiError(404, "not_found", "检查用例不存在")
        _audit(db, request, principal, "eval_case.delete", "eval_case", case_id)
        return {"deleted": True, "id": case_id}


@router.put("/eval/gate")
def update_eval_gate(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        cfg = _call(blueprint.update_eval_gate_config, db, principal.tenant_id, body)
        _audit(db, request, principal, "eval.gate", "eval", "tenant", cfg)
        return {"gate": cfg}


@router.get("/eval/replay/{run_id}")
def replay_run(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    run_uuid = uuid_or_404(run_id, "运行")
    with db_session() as db:
        return _call(blueprint.replay_run, db, principal.tenant_id, run_uuid)


@router.get("/metrics")
def get_metrics(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.obs_metrics(db, principal.tenant_id)


# ============================================================ 配置 SPI 与通道

@router.get("/config")
def get_config(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        data = blueprint.get_config(db, principal.tenant_id)
        return {**data, "messages": blueprint.channel_messages(db, principal.tenant_id, limit=60)}


@router.put("/config")
def update_config(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        _call(blueprint.update_config, db, principal.tenant_id, body)
        _audit(db, request, principal, "config.update", "config", "tenant",
               {"keys": sorted(body.get("config", {}).keys()) if isinstance(body.get("config"), dict) else sorted(body)})
        data = blueprint.get_config(db, principal.tenant_id)
        return {**data, "messages": blueprint.channel_messages(db, principal.tenant_id, limit=60)}


@router.post("/config/reset")
def reset_config(request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        _call(blueprint.reset_config, db, principal.tenant_id)
        _audit(db, request, principal, "config.reset", "config", "tenant")
        data = blueprint.get_config(db, principal.tenant_id)
        return {**data, "messages": blueprint.channel_messages(db, principal.tenant_id, limit=60)}


@router.get("/config/conformance")
def config_conformance(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.config_conformance(db, principal.tenant_id)


@router.get("/channels")
def get_channels(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        data = blueprint.get_config(db, principal.tenant_id)
        return {"channels": data["channels"], "messages": blueprint.channel_messages(db, principal.tenant_id, limit=80)}


@router.put("/channels/{channel_id}")
def update_channel(channel_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    with db_session() as db:
        _call(blueprint.update_channel, db, principal.tenant_id, channel_id, body)
        _audit(db, request, principal, "channel.update", "channel", channel_id, {"fields": sorted(body)})
        data = blueprint.get_config(db, principal.tenant_id)
        return {"channels": data["channels"], "messages": blueprint.channel_messages(db, principal.tenant_id, limit=80)}


@router.post("/channels/{channel_id}/send")
def channel_send(channel_id: str, body: dict[str, Any], request: Request,
                 principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """通道出站：按通道配置的 webhook_url 真实推送消息并留痕。"""
    _write(principal)
    text = str(body.get("text") or "").strip()
    if not text:
        raise ApiError(400, "validation_error", "消息 text 不能为空")
    if len(text) > 20_000:
        raise ApiError(400, "validation_error", "消息不能超过 20000 个字符")
    with db_session() as db:
        result = _call(blueprint.send_channel_message, db, principal.tenant_id, channel_id, text,
                       body.get("meta") if isinstance(body.get("meta"), dict) else None)
        _audit(db, request, principal, "channel.send", "channel", channel_id,
               {"status": result.get("status"), "delivered": result.get("delivered")})
        return {**result, "messages": blueprint.channel_messages(db, principal.tenant_id, limit=80)}


def _parse_channel_payload(raw_body: bytes, content_type: str = "") -> dict[str, Any]:
    """解析入站原文：JSON 或企业微信 XML（简单扁平化）或纯文本。"""
    text = raw_body.decode("utf-8", errors="replace").strip() if raw_body else ""
    if not text:
        return {}
    lowered = (content_type or "").lower()
    if "xml" in lowered or text.startswith("<"):
        try:
            import xml.etree.ElementTree as ET

            root = ET.fromstring(text)

            def _walk(node: Any) -> Any:
                children = list(node)
                if not children:
                    return (node.text or "").strip()
                return {child.tag: _walk(child) for child in children}

            parsed = _walk(root)
            return parsed if isinstance(parsed, dict) else {"text": str(parsed)}
        except Exception:  # noqa: BLE001 - 解析失败按纯文本处理
            return {"text": text}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"text": str(parsed)}
    except Exception:  # noqa: BLE001
        return {"text": text}


@router.post("/channels/{channel_id}/inbound", status_code=201)
async def channel_inbound(channel_id: str, request: Request,
                          principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """外部通道入站：按 adapter 验签并归一化文本，落通道消息并在工作区创建会话与运行。"""
    _write(principal)
    raw_body = await request.body()
    body = _parse_channel_payload(raw_body, request.headers.get("content-type", ""))
    run_id: str | None = None
    session_id: str | None = None
    with db_session() as db:
        config = blueprint.get_config(db, principal.tenant_id)
        channel = next((row for row in config["channels"] if row["id"] == channel_id), None)
        if channel is None:
            raise ApiError(404, "not_found", "通道不存在")
        if not channel.get("enabled"):
            raise ApiError(409, "conflict", "通道已停用")
        if channel.get("kind") == "stream":
            raise ApiError(400, "validation_error", "流式通道不支持入站消息投递")
        options = channel.get("options") if isinstance(channel.get("options"), dict) else {}
        adapter = blueprint.get_channel_adapter(channel_id, str(channel.get("kind") or ""))
        verify_options = {**options, "_query": dict(request.query_params)}
        if adapter is not None and not adapter.verify_signature(request.headers, raw_body, verify_options):
            raise ApiError(401, "unauthorized", "通道签名校验失败")
        normalized = adapter.normalize_inbound(body) if adapter is not None else body
        text = str(normalized.get("text") or body.get("text") or "").strip()
        if not text:
            raise ApiError(400, "validation_error", "消息 text 不能为空")
        if len(text) > 20_000:
            raise ApiError(400, "validation_error", "消息不能超过 20000 个字符")
        sender = str(normalized.get("user") or body.get("user") or principal.display_name or principal.email)[:120]
        channel_meta = normalized.get("meta") if isinstance(normalized.get("meta"), dict) else {}
        if isinstance(body.get("meta"), dict):
            channel_meta = {**body["meta"], **channel_meta}
        if repo.budget_exhausted(db, principal.tenant_id):
            raise ApiError(403, "budget_exceeded", "本月模型预算已用完，运行被拒绝")
        workspace: Workspace | None = None
        if body.get("workspace_id"):
            ws_uuid = uuid_or_404(body["workspace_id"], "工作区")
            workspace = db.get(Workspace, ws_uuid)
            if workspace is None or str(workspace.tenant_id) != principal.tenant_id:
                raise ApiError(404, "not_found", "工作区不存在")
        else:
            workspaces = repo.list_workspaces(db, principal.tenant_id)
            workspace = workspaces[0] if workspaces else None
        if workspace is None:
            raise ApiError(400, "validation_error", "当前租户还没有工作区，无法接收通道消息")
        kind = "chat" if channel_id != "webhook" else "task"
        session = repo.create_session(
            db, tenant_id=principal.tenant_id, workspace_id=workspace.id, owner_id=principal.user_id,
            runtime="openhands", title=f"[{channel['name']}] {text[:60]}"[:300], kind=kind,
        )
        session.meta = {"channel": channel_id, "sender": sender, "channel_meta": channel_meta}
        run, _ = repo.create_run(
            db, session=session, owner_id=principal.user_id, input=text, scenario="main",
            sandbox=get_settings().sandbox_backend.value, kind=kind,
        )
        repo.set_run_meta(db, run.id, "channel", {"id": channel_id, "sender": sender, "meta": channel_meta})
        session_id, run_id = str(session.id), str(run.id)
        message = blueprint.log_channel_message(
            db, principal.tenant_id, channel_id, direction="inbound", text=text, user=sender, status="queued",
            session_id=session_id, run_id=run_id, meta=channel_meta,
        )
        _audit(db, request, principal, "channel.inbound", "channel", channel_id,
               {"session_id": session_id, "run_id": run_id, "sender": sender})
        run_payload = run_dict(run)
    job_id = enqueue("start", run_id)
    with db_session() as db:
        repo.update_run_meta(db, run_id, queue_job_id=job_id)
    return {"message": message, "session_id": session_id, "run": run_payload}


@router.post("/channels/{channel_id}/card")
def channel_card(channel_id: str, body: dict[str, Any], request: Request,
                 principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """通道卡片出站：按通道 adapter 发送交互卡片。"""
    _write(principal)
    card = body.get("card") if isinstance(body.get("card"), dict) else body
    if not isinstance(card, dict) or not card:
        raise ApiError(400, "validation_error", "卡片内容不能为空")
    with db_session() as db:
        result = _call(blueprint.send_channel_card, db, principal.tenant_id, channel_id, card)
        _audit(db, request, principal, "channel.card", "channel", channel_id,
               {"status": result.get("status"), "delivered": result.get("delivered")})
        return {**result, "messages": blueprint.channel_messages(db, principal.tenant_id, limit=80)}


@router.post("/runs/{run_id}/feedback")
def submit_run_feedback_route(run_id: str, body: dict[str, Any], request: Request,
                              principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _write(principal)
    run_uuid = uuid_or_404(run_id, "运行")
    with db_session() as db:
        result = _call(blueprint.submit_run_feedback, db, principal.tenant_id, run_uuid, body or {})
        _audit(db, request, principal, "run.feedback", "run", run_id,
               {"score": result["feedback"].get("score"), "labels": result["feedback"].get("labels")})
        return result


# ============================================================ Trace

@router.get("/runs/{run_id}/trace")
def run_trace(run_id: str, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    run_uuid = uuid_or_404(run_id, "运行")
    with db_session() as db:
        run = repo.get_run(db, principal.tenant_id, run_uuid)
        spans = blueprint.spans_for_run(db, principal.tenant_id, run_uuid)
        summary = {
            "spans": len(spans), "errors": sum(1 for span in spans if span.get("status") == "error"),
            "duration_ms": (max((span["end_ms"] for span in spans), default=0) -
                            min((span["start_ms"] for span in spans), default=0)) if spans else 0,
            "kinds": {},
        }
        for span in spans:
            kind = span.get("kind", "event")
            summary["kinds"][kind] = summary["kinds"].get(kind, 0) + 1
        return {
            "run_id": str(run_uuid), "spans": spans, "summary": summary,
            "run": {"id": str(run.id), "status": run.status, "runtime": run.runtime, "title": run.input[:160]} if run else None,
        }


@router.get("/trace")
def trace_overview(limit: int = 20, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    _read(principal)
    with db_session() as db:
        return blueprint.trace_overview(db, principal.tenant_id, limit=limit)
