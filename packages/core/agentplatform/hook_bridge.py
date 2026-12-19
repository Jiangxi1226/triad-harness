"""OpenHands 生命周期 Hook 桥：把 SDK 的 command hook 事件接入平台 Hook 中心与 PDP。

由 Worker 在会话级 hook_config 中以 ``python -m agentplatform.hook_bridge --ctx <json>``
调用；事件 JSON 从 stdin 传入，决策 JSON 写到 stdout（decision/reason/additionalContext）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

MCP_GROUPS = ("office", "corp", "harness", "web", "visual", "interaction", "finance")
# 原生命令级 Hook 允许的 impl；schema_guard 只在平台目录能查到该工具 schema 时校验，
# 查不到（如子代理自定义工具、自定义 MCP）时放行，避免误杀 OpenHands 原生动作。
BRIDGE_HOOK_IMPLS = (
    "path_guard", "cmd_guard", "schema_guard", "pii_redact", "error_normalize", "prompt_safety",
    "compact_guard", "stop_guard", "audit_sink", "observe", "command", "http",
)


def _ctx_from_args() -> dict[str, Any]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--ctx", required=True)
    known, _ = parser.parse_known_args()
    with open(known.ctx, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _norm_path(raw: str, ctx: dict[str, Any]) -> str:
    path = str(raw or "").replace("\\", "/")
    oh_root = str(ctx.get("oh_workspace") or "").replace("\\", "/").rstrip("/")
    if oh_root and path.startswith(oh_root + "/"):
        path = path[len(oh_root) + 1:]
    elif oh_root and path == oh_root:
        path = ""
    host_root = str(ctx.get("host_workspace") or "").replace("\\", "/").rstrip("/")
    if host_root and path.startswith(host_root + "/"):
        path = path[len(host_root) + 1:]
    return path


def normalize_tool(tool_name: str | None, tool_input: dict[str, Any] | None, ctx: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """把 OpenHands 原生工具 / MCP 工具映射到平台工具目录里的名字与参数。"""
    name = str(tool_name or "").strip()
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    # SDK 会把 Action 模型里未使用的可选字段序列化成 null；对 schema 校验等价于缺省
    raw = {key: value for key, value in tool_input.items() if value is not None}
    # 平台给原生 terminal/file_editor 套了代理壳：proxy_terminal / proxy_file_editor / guard_*
    for prefix in ("proxy_", "guard_"):
        if name.lower().startswith(prefix):
            name = name[len(prefix):]
            break
    lowered = name.lower()
    if lowered in ("terminal", "execute_bash", "bash", "shell", "run_shell"):
        return "terminal", {"command": str(raw.get("command") or raw.get("cmd") or "")}
    if lowered in ("file_editor", "str_replace_editor", "file_edit"):
        command = str(raw.get("command") or "")
        if not command:
            if raw.get("old_str") is not None or raw.get("new_str") is not None:
                command = "str_replace"
            elif raw.get("file_text") is not None:
                command = "create"
            elif raw.get("insert_line") is not None:
                command = "insert"
            else:
                command = "view"
        args = {"command": command, "path": _norm_path(raw.get("path") or raw.get("file_path") or "", ctx)}
        for key in ("old_str", "new_str", "file_text", "view_range", "insert_line"):
            if key in raw:
                args[key] = raw[key]
        return "file_editor", args
    if lowered in ("task", "task_tool", "delegate", "spawn_subagent", "agent"):
        return "spawn_subagent", {"prompt": str(raw.get("prompt") or raw.get("description") or ""),
                                  "subagent_type": str(raw.get("subagent_type") or raw.get("type") or "")}
    if lowered in ("task_tracker",):
        return "task_tracker", dict(raw)
    if lowered in ("finish", "finish_tool"):
        return "finish", {"message": str(raw.get("message") or "")}
    if lowered.startswith("think"):
        return "think", dict(raw)
    # MCP 工具在 OpenHands SDK 里命名成 {server}_{tool}（with_server_prefix），这里还原成平台目录的 {group}.{tool}
    for group in MCP_GROUPS:
        if lowered.startswith(group + "_"):
            rest = name[len(group) + 1:]
            if rest:
                # MCPToolAction 的模型把真实参数包在 data 里，kind 是动作类型标记，均非业务入参
                if isinstance(raw.get("data"), dict):
                    mcp_args = dict(raw["data"])
                else:
                    mcp_args = {key: value for key, value in raw.items() if key not in ("data", "kind")}
                return f"{group}.{rest}", mcp_args
    return name, dict(raw)


NETWORK_EGRESS_PATTERNS = (
    "curl ", "curl.exe", "wget ", "invoke-webrequest", "invoke-restmethod", "http://", "https://",
    "pip install", "pip3 install", "npm install", "pnpm install", "yarn add", "git clone",
    "ssh ", "scp ", "rsync ", "nc ", "ncat ", "telnet ", "ftp ", "openssl s_client",
    "requests.", "urllib.request", "urlopen(", "socket.socket", "http.client", "aiohttp", "httpx",
)
READONLY_CMD_PREFIXES = (
    "ls", "dir", "cat", "type ", "head", "tail", "grep", "findstr", "find ", "pwd", "cd ",
    "echo ", "wc ", "sort ", "uniq ", "git status", "git log", "git diff", "git show", "sed -n",
)


def _sandbox_decision(tool: str, args: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
    """按租户 Sandbox 策略约束原生工具：只读模式禁写、禁网/白名单校验。"""
    from .sandbox_policy import sandbox_command_denial, sandbox_file_editor_denial, sandbox_path_denial

    policy = ctx.get("sandbox_policy") if isinstance(ctx.get("sandbox_policy"), dict) else {}
    workspace = str(ctx.get("host_workspace") or "")
    if tool == "terminal":
        reason = sandbox_command_denial(str(args.get("command") or ""), policy)
        return {"decision": "deny", "reason": reason} if reason else None
    if tool == "file_editor":
        reason = sandbox_file_editor_denial(
            str(args.get("command") or "view"), str(args.get("path") or ""), workspace, policy,
        )
        return {"decision": "deny", "reason": reason} if reason else None
    if tool in ("write_file", "edit_file", "read_file"):
        reason = sandbox_path_denial(
            str(args.get("path") or ""), workspace, policy, write=tool != "read_file",
        )
        return {"decision": "deny", "reason": reason} if reason else None
    return None


def _skill_mcp_decision(tool: str, ctx: dict[str, Any]) -> dict[str, Any] | None:
    """技能↔MCP 协同约束：已启用技能绑定 MCP 服务并声明工具范围时，只放行范围内的工具。"""
    if "." not in tool:
        return None
    policy = ctx.get("skill_mcp") if isinstance(ctx.get("skill_mcp"), dict) else {}
    bindings = policy.get("bindings") if isinstance(policy.get("bindings"), dict) else {}
    group, short = tool.split(".", 1)
    entry = bindings.get(group)
    if not isinstance(entry, dict):
        return None
    tools = entry.get("tools")
    if tools is None:
        return None
    allowed = [str(item) for item in tools]
    if short in allowed:
        return None
    suffix = "、".join(allowed) if allowed else "无"
    return {"decision": "deny", "reason": f"MCP 工具 {tool} 不在已启用技能绑定的允许范围内（允许：{suffix}）"}


def _swarm_decision(db: Any, ctx: dict[str, Any], tool: str) -> dict[str, Any] | None:
    """Swarm 约束：关闭时禁止派生；限制并发数、嵌套深度与子代理总数。"""
    if tool != "spawn_subagent":
        return None
    swarm = ctx.get("swarm")
    if not isinstance(swarm, dict):
        return None
    if not swarm.get("enabled", True):
        return {"decision": "deny", "reason": "多智能体已关闭，禁止派生子代理"}
    try:
        max_concurrent = int(swarm.get("max_concurrent", 4))
    except (TypeError, ValueError):
        max_concurrent = 4
    if max_concurrent <= 0:
        return {"decision": "deny", "reason": "子代理并发上限为 0"}
    try:
        max_depth = min(3, max(1, int(swarm.get("max_depth", 3) or 3)))
    except (TypeError, ValueError):
        max_depth = 3
    depth = int(ctx.get("subagent_depth") or 0)
    if depth >= max_depth:
        return {"decision": "deny", "reason": f"子代理嵌套深度已达上限 {max_depth}"}
    try:
        max_total = max(1, int(swarm.get("max_total_subagents", 12) or 12))
    except (TypeError, ValueError):
        max_total = 12
    run_uuid = ctx.get("_run_uuid")
    if run_uuid is None:
        return None
    from sqlalchemy import func, select

    from .models import HarnessLog

    base = [HarnessLog.tenant_id == ctx.get("_tenant_uuid"), HarnessLog.run_id == run_uuid]
    starts = db.execute(select(func.count()).select_from(HarnessLog).where(
        *base, HarnessLog.event == "subagent.start")).scalar() or 0
    stops = db.execute(select(func.count()).select_from(HarnessLog).where(
        *base, HarnessLog.event == "subagent.stop")).scalar() or 0
    if int(starts) >= max_total:
        return {"decision": "deny", "reason": f"子代理总数已达上限 {max_total}"}
    if int(starts) - int(stops) >= max_concurrent:
        return {"decision": "deny", "reason": f"活跃子代理数已达上限 {max_concurrent}"}
    return None


def _merge_decision(*results: dict[str, Any]) -> dict[str, Any]:
    decision = "allow"
    reason = ""
    additional: list[str] = []
    for result in results:
        if result.get("decision") == "deny":
            decision = "deny"
            reason = str(result.get("reason") or reason)
        elif result.get("decision") == "ask" and decision == "allow":
            decision = "ask"
            reason = str(result.get("reason") or reason)
        if result.get("reason") and not reason:
            reason = str(result["reason"])
        raw_ctx = result.get("additional_context")
        if raw_ctx is None:
            raw_ctx = result.get("additionalContext")
        if isinstance(raw_ctx, list):
            additional.extend(str(item) for item in raw_ctx if str(item).strip())
        elif raw_ctx:
            additional.append(str(raw_ctx))
    out: dict[str, Any] = {"decision": decision, "reason": reason[:1000]}
    if additional:
        out["additionalContext"] = "\n".join(additional)[:4000]
    return out


def handle(event: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    from . import blueprint
    from .db import db_session, tenant_scope

    tenant_id = ctx["tenant_id"]
    run_id = ctx.get("run_id") or None
    session_id = ctx.get("session_id") or ""
    role = ctx.get("role") or "member"
    approval_policy = ctx.get("approval_policy") or "on-request"
    event_type = str(event.get("event_type") or "")
    hook_ctx = dict(ctx)
    hook_ctx.update({"run_id": run_id, "session_id": session_id or None, "role": role, "source": "openhands"})
    with tenant_scope(tenant_id), db_session() as db:
        blueprint.ensure_defaults(db, tenant_id)
        if event_type == "PreToolUse":
            tool, args = normalize_tool(event.get("tool_name"), event.get("tool_input"), ctx)
            ctx["_tenant_uuid"] = blueprint._uuid(tenant_id)
            ctx["_run_uuid"] = blueprint._uuid(run_id)
            for guard in (_sandbox_decision(tool, args, ctx), _swarm_decision(db, ctx, tool), _skill_mcp_decision(tool, ctx)):
                if guard and guard.get("decision") == "deny":
                    return guard
            payload: dict[str, Any] = {"tool": tool, "args": args}
            schema = blueprint.tool_input_schema(db, tenant_id, tool)
            if schema:
                payload["tool_def"] = {"name": tool, "input_schema": schema}
            hooks = blueprint.emit_hook(db, tenant_id, "tool.pre_use", payload,
                                        hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            if hooks["decision"] == "deny":
                return _merge_decision(hooks)
            auth = blueprint.runtime_authorize(
                db, tenant_id, role, tool, args, session_id=session_id,
                subject=str(run_id or ctx.get("user_id") or "local-user"),
                approval_policy=approval_policy, record=True,
            )
            deny = {"decision": "deny", "reason": auth["reason"]} if auth["decision"] == "deny" else {"decision": "allow"}
            merged = _merge_decision(hooks, deny)
            if merged["decision"] == "ask":
                # ask 交给 OpenHands 的 SecurityAnalyzer + ConfirmRisky 弹人工确认；never 策略运行期自动放行
                merged["decision"] = "allow"
            return merged
        if event_type == "PostToolUse":
            tool, args = normalize_tool(event.get("tool_name"), event.get("tool_input"), ctx)
            hooks = blueprint.emit_hook(db, tenant_id, "tool.post_use", {
                "tool": tool, "args": args, "result": event.get("tool_response") or {},
            }, hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            return _merge_decision(hooks)
        if event_type == "UserPromptSubmit":
            # SDK 提交的是平台拼接后的完整任务文本（含技能/安全/技能-MCP 说明），
            # 提示注入检测只应针对用户原始输入，避免平台自带说明触发误拦截。
            message = str(ctx.get("user_input") or event.get("message") or "")
            hooks = blueprint.emit_hook(db, tenant_id, "user.prompt_submit", {"text": message},
                                        hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            return _merge_decision(hooks)
        if event_type == "SessionStart":
            blueprint.emit_hook(db, tenant_id, "session.start", {"source": "openhands", "workspace": ctx.get("host_workspace")},
                                hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            return {"decision": "allow"}
        if event_type == "SessionEnd":
            blueprint.emit_hook(db, tenant_id, "session.end", {}, hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            return {"decision": "allow"}
        if event_type == "Stop":
            message = str(event.get("message") or event.get("metadata", {}).get("last_message") or "")
            if not message:
                # SDK 的 Stop 事件不带正文，回查本轮最后一条 agent 消息再交给 stop_guard 判定
                ctx["_tenant_uuid"] = blueprint._uuid(tenant_id)
                ctx["_run_uuid"] = blueprint._uuid(run_id)
                run_uuid = ctx.get("_run_uuid")
                if run_uuid is not None:
                    from sqlalchemy import select

                    from .models import RunEvent

                    message = str(db.execute(
                        select(RunEvent.body).where(RunEvent.run_id == run_uuid, RunEvent.kind == "message")
                        .order_by(RunEvent.seq.desc()).limit(1)
                    ).scalar() or "")
            hooks = blueprint.emit_hook(db, tenant_id, "stop", {"text": message}, hook_ctx, impls=BRIDGE_HOOK_IMPLS)
            return _merge_decision(hooks)
    return {"decision": "allow"}


def main() -> int:
    try:
        ctx = _ctx_from_args()
        if ctx.get("db_url"):
            os.environ["PLATFORM_DATABASE_URL"] = str(ctx["db_url"])
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            payload = {}
        result = handle(payload, ctx)
    except Exception as exc:  # noqa: BLE001 - Hook 桥失败时按事件类型保守处理（工具前拦截，其余放行）
        event_type = ""
        try:
            event_type = str(payload.get("event_type") or "")  # type: ignore[name-defined]
        except Exception:  # noqa: BLE001
            event_type = ""
        if event_type in ("PreToolUse", "UserPromptSubmit"):
            result = {"decision": "deny", "reason": f"Hook 桥异常，保守拒绝：{type(exc).__name__}: {exc}"[:500]}
        else:
            result = {"decision": "allow", "reason": f"Hook 桥异常：{type(exc).__name__}"[:300]}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
