"""技能（SkillHub）与 MCP（MCPServer）协同的纯函数。

- 规范化技能声明的 MCP 服务依赖 ``mcp_servers``；
- 根据技能 ``allowed_tools`` 解析其绑定的 MCP 工具范围；
- 生成运行期协同计划：哪些网关组/自定义服务被启用技能引用、每个服务的工具白名单；
- 供技能目录、MCP 目录、Worker 注入与 Hook 桥接共用，不访问数据库。
"""

from __future__ import annotations

import re
from typing import Any

MCP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MCP_BINDING_LIMIT = 20


def normalize_mcp_bindings(value: Any) -> list[str]:
    """把列表或逗号分隔字符串规范化为去重后的 MCP 服务名列表。"""
    raw = value if isinstance(value, list) else ([value] if isinstance(value, str) else [])
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        for part in item.split(","):
            name = part.strip()
            if not name or not MCP_NAME_RE.match(name) or name in out:
                continue
            out.append(name)
            if len(out) >= MCP_BINDING_LIMIT:
                return out
    return out


def _tool_short_name(token: str, server_id: str, server_tools: list[str]) -> str | None:
    """把工具引用解析成归属于 ``server_id`` 的短工具名；不属于该服务返回 None。"""
    text = str(token or "").strip()
    if not text:
        return None
    prefixes = (
        f"mcp__{server_id}__",
        f"mcp_{server_id}_",
        f"{server_id}.",
        f"{server_id}__",
        f"{server_id}_",
    )
    for prefix in prefixes:
        if text.startswith(prefix) and len(text) > len(prefix):
            name = text[len(prefix):]
            if not server_tools or name in server_tools:
                return name
            return None
    # 明确限定到其它服务（带点/双下划线前缀）的引用不作为本服务的裸工具名
    if "." in text or text.startswith("mcp__"):
        return None
    if not server_tools or text in server_tools:
        return text
    return None


def resolve_binding_tools(allowed_tools: list[Any], server_id: str, server_tools: list[Any]) -> list[str]:
    """从技能的 allowed_tools 中解析出作用于指定 MCP 服务的工具短名列表。"""
    tools = [str(item) for item in (server_tools or []) if str(item).strip()]
    out: list[str] = []
    for token in allowed_tools or []:
        name = _tool_short_name(str(token or ""), server_id, tools)
        if name and name not in out:
            out.append(name)
    return out


def tool_matches_skill(skill: dict[str, Any], tool_name: str, server_id: str = "",
                       server_tools: list[Any] | None = None) -> bool:
    """技能是否显式允许使用某工具（用于工具目录展示技能关联）。"""
    allowed = [str(item).strip() for item in (skill.get("allowed_tools") or []) if str(item).strip()]
    if not allowed:
        return False
    text = str(tool_name or "").strip()
    if not text:
        return False
    short = text.split(".", 1)[1] if "." in text else text
    tools = [str(item) for item in (server_tools or []) if str(item).strip()]
    for token in allowed:
        if token in (text, short):
            return True
        if server_id and _tool_short_name(token, server_id, tools) == short:
            return True
    return False


def server_skill_index(skills: list[dict[str, Any]]) -> dict[str, list[str]]:
    """MCP 服务 id → 引用它的已启用技能名列表。"""
    index: dict[str, list[str]] = {}
    for skill in skills or []:
        if not isinstance(skill, dict) or not skill.get("enabled", True):
            continue
        name = str(skill.get("name") or "").strip()
        if not name:
            continue
        for server_id in normalize_mcp_bindings(skill.get("mcp_servers")):
            names = index.setdefault(server_id, [])
            if name not in names:
                names.append(name)
    return index


def build_skill_mcp_plan(skills: list[dict[str, Any]], servers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """从生效技能与 MCP 服务注册表推导运行期协同计划。

    ``servers`` 结构：``{server_id: {id, name, type: gateway|custom, available, tools: [...]}}``。
    返回 ``bindings``（每个被引用服务对应的技能、工具白名单、可用性）以及网关组/自定义服务/缺失服务清单。
    """
    aggregated: dict[str, dict[str, Any]] = {}
    for skill in skills or []:
        if not isinstance(skill, dict) or not skill.get("enabled", True):
            continue
        skill_name = str(skill.get("name") or "").strip()
        allowed = list(skill.get("allowed_tools") or [])
        for server_id in normalize_mcp_bindings(skill.get("mcp_servers")):
            entry = aggregated.setdefault(server_id, {"skills": [], "tools": [], "scoped": False})
            if skill_name and skill_name not in entry["skills"]:
                entry["skills"].append(skill_name)
            server = servers.get(server_id)
            if not server:
                continue
            server_tools = list(server.get("tools") or [])
            scoped = resolve_binding_tools(allowed, server_id, server_tools)
            if scoped:
                entry["scoped"] = True
                for name in scoped:
                    if name not in entry["tools"]:
                        entry["tools"].append(name)

    bindings: dict[str, dict[str, Any]] = {}
    gateway_groups: list[str] = []
    custom_servers: list[str] = []
    missing: list[str] = []
    unavailable: list[str] = []
    for server_id, entry in aggregated.items():
        server = servers.get(server_id)
        if not server:
            missing.append(server_id)
            continue
        available = bool(server.get("available", True))
        server_type = str(server.get("type") or "gateway")
        if not available:
            unavailable.append(server_id)
        elif server_type == "gateway":
            gateway_groups.append(server_id)
        else:
            custom_servers.append(server_id)
        bindings[server_id] = {
            "id": server_id,
            "name": str(server.get("name") or server_id),
            "type": server_type,
            "skills": list(entry["skills"]),
            "tools": list(entry["tools"]) if entry["scoped"] else None,
            "available": available,
            "status": "ok" if available else ("disabled" if server_type == "custom" else "unavailable"),
        }
    return {
        "bindings": bindings,
        "gateway_groups": gateway_groups,
        "custom_servers": custom_servers,
        "missing": sorted(set(missing)),
        "unavailable": sorted(set(unavailable)),
    }


def prompt_section(plan: dict[str, Any] | None) -> str:
    """把技能与 MCP 的协同关系拼成提示词片段，帮助模型按绑定范围选工具。"""
    bindings = (plan or {}).get("bindings") if isinstance(plan, dict) else None
    if not isinstance(bindings, dict) or not bindings:
        return ""
    lines: list[str] = []
    for entry in bindings.values():
        if not isinstance(entry, dict):
            continue
        skills = "、".join(str(item) for item in (entry.get("skills") or []))
        label = f"{entry.get('name') or entry.get('id')}（{entry.get('id')}）"
        tools = entry.get("tools")
        if isinstance(tools, list) and tools:
            scope = f"仅允许工具：{', '.join(str(t) for t in tools)}"
        else:
            scope = "工具不额外收窄"
        status = "" if entry.get("available", True) else "（当前不可用）"
        lines.append(f"- 已启用技能 {skills} 绑定 MCP 服务 {label}{status}，{scope}")
    if not lines:
        return ""
    return "## 技能与 MCP 协同\n\n" + "\n".join(lines)
