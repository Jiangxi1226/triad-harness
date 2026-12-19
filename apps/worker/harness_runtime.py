"""Worker 侧 Harness 运行时桥：把 Hook / PDP / 记忆 / 沙箱 / Swarm / Loop 配置真正接入执行期。

- OpenHands 原生工具与生命周期事件通过 SDK hook_config 走 hook_bridge 子进程；
- Worker 进程内需要触发的治理事件（subagent、失败观察、记忆沉淀、上下文压缩）走本模块直连数据库。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    from openhands.sdk.security.analyzer import SecurityAnalyzerBase as _SecurityAnalyzerBase
except Exception:  # noqa: BLE001 - 未安装 OpenHands 时保持模块可导入，仅安全分析器不可用

    class _SecurityAnalyzerBase:  # type: ignore[no-redef]
        def __init__(self, ctx: dict[str, Any] | None = None) -> None:
            self.ctx = ctx or {}

RUNTIME_HOOK_IMPLS = (
    "path_guard", "cmd_guard", "schema_guard", "pii_redact", "error_normalize", "prompt_safety",
    "compact_guard", "stop_guard", "audit_sink", "observe", "command", "http",
)


def core_root() -> Path:
    return Path(__file__).resolve().parents[2] / "packages" / "core"


def build_hook_command(ctx_path: Path) -> str:
    python = sys.executable
    core = str(core_root())
    if os.name == "nt":
        return f'set "PYTHONPATH={core}" && "{python}" -m agentplatform.hook_bridge --ctx "{ctx_path}"'
    return f'PYTHONPATH="{core}:$PYTHONPATH" "{python}" -m agentplatform.hook_bridge --ctx "{ctx_path}"'


def build_hook_config(ctx: dict[str, Any], ctx_path: Path):  # noqa: ANN201
    """写会话级 Hook 上下文并返回 OpenHands HookConfig（覆盖原生工具与提示词/停止/会话生命周期）。"""
    from openhands.sdk.hooks import HookConfig, HookDefinition, HookMatcher

    ctx_path.parent.mkdir(parents=True, exist_ok=True)
    ctx_path.write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf-8")
    command = build_hook_command(ctx_path)

    def matcher(name: str, timeout: float = 30.0) -> HookMatcher:
        hooks = [HookDefinition(type="command", command=command, timeout=timeout)]
        return HookMatcher(matcher="*", hooks=hooks)

    return HookConfig(
        pre_tool_use=[matcher("pre", 30.0)],
        post_tool_use=[matcher("post", 15.0)],
        user_prompt_submit=[matcher("prompt", 15.0)],
        session_start=[HookMatcher(matcher="*", hooks=[HookDefinition(type="command", command=command, timeout=15.0)])],
        session_end=[HookMatcher(matcher="*", hooks=[HookDefinition(type="command", command=command, timeout=15.0)])],
        stop=[HookMatcher(matcher="*", hooks=[HookDefinition(type="command", command=command, timeout=15.0)])],
    )


def make_security_analyzer(ctx: dict[str, Any]):  # noqa: ANN201
    """OpenHands SecurityAnalyzer：PDP 判定为 ask/deny 的动作标记为 HIGH，触发 ConfirmRisky 人工确认。"""
    return HarnessSecurityAnalyzer(ctx=ctx)


def _security_risk_for(ctx: dict[str, Any], action: Any) -> Any:
    """按会话上下文做 PDP 风险判定。"""
    from openhands.sdk.security.risk import SecurityRisk

    from agentplatform import blueprint
    from agentplatform.db import db_session, tenant_scope
    from agentplatform.hook_bridge import normalize_tool

    try:
        tool_name = getattr(action, "tool_name", None) or ""
        raw_args: dict[str, Any] = {}
        action_obj = getattr(action, "action", None)
        if hasattr(action_obj, "model_dump"):
            try:
                raw_args = action_obj.model_dump(exclude_defaults=True)
            except Exception:  # noqa: BLE001
                raw_args = {}
        tool_call = getattr(action, "tool_call", None)
        if not raw_args and tool_call is not None and getattr(tool_call, "arguments", None):
            try:
                raw_args = json.loads(tool_call.arguments)
            except Exception:  # noqa: BLE001
                raw_args = {}
        tool, args = normalize_tool(tool_name, raw_args, ctx)
        if tool in ("think", "finish"):
            return SecurityRisk.LOW
        with tenant_scope(ctx["tenant_id"]), db_session() as db:
            blueprint.ensure_defaults(db, ctx["tenant_id"])
            policy = blueprint.policy_check(
                db, ctx["tenant_id"], ctx.get("role") or "member", tool, args,
                session_id=ctx.get("session_id") or "",
                subject=str(ctx.get("run_id") or "local-user"), record=False,
            )
        effect = policy.get("effect")
        if effect in ("ask", "deny"):
            return SecurityRisk.HIGH
        return SecurityRisk.LOW
    except Exception:  # noqa: BLE001 - 分析器异常按未知风险处理，交确认策略决定
        logger.warning("Harness SecurityAnalyzer 判定失败", exc_info=True)
        return SecurityRisk.UNKNOWN


class HarnessSecurityAnalyzer(_SecurityAnalyzerBase):
    """PDP 安全分析器；必须是模块级顶层类，OpenHands 恢复持久化会话状态时按类型名解析子类。"""

    # 会话级上下文（JSON 可序列化，随 ConversationState 一起持久化）
    ctx: dict[str, Any] = {}

    def security_risk(self, action) -> Any:  # noqa: ANN001
        return _security_risk_for(self.ctx, action)


def runtime_ctx_for(session: Any, sandbox: Any, settings: Any) -> dict[str, Any]:
    """构造运行时治理上下文（纯本地计算，不访问数据库）；Hook 子进程、压缩器与分析器共用。"""
    meta = getattr(session, "meta", None) or {}
    meta = meta if isinstance(meta, dict) else {}
    workspace = str(getattr(session, "workspace", "") or "")
    # OpenHands 会话的 workspace 始终指向宿主机工作区（docker 后端下与容器内 /workspace 同源挂载），
    # 直接使用宿主机路径，避免 str(LocalWorkspace) 生成对象 repr。
    oh_workspace = str(getattr(sandbox, "workspace", "") or workspace)
    task_excerpt = str(getattr(session, "task", "") or meta.get("task") or "")[:2000]
    return {
        "task_excerpt": task_excerpt,
        "tenant_id": str(meta.get("tenant_id") or getattr(sandbox, "tenant_id", "") or ""),
        "run_id": str(meta.get("run_id") or ""),
        "session_id": str(getattr(session, "id", "") or ""),
        "user_input": str(meta.get("user_input") or ""),
        "user_id": str(meta.get("user_id") or ""),
        "role": str(meta.get("owner_role") or "member"),
        "approval_policy": str(meta.get("approval_policy") or "on-request"),
        "host_workspace": workspace,
        "oh_workspace": oh_workspace,
        "db_url": str(getattr(settings, "database_url", "") or ""),
        "sandbox_policy": meta.get("sandbox_policy") if isinstance(meta.get("sandbox_policy"), dict) else {},
        "sandbox_backend": str(getattr(sandbox, "backend", "") or ""),
        "harness_hooks": bool(meta.get("harness_hooks")),
        "swarm": meta.get("swarm") if isinstance(meta.get("swarm"), dict) else {},
        "skill_mcp": meta.get("skill_mcp") if isinstance(meta.get("skill_mcp"), dict) else {},
        "trace_id": str(meta.get("trace_id") or ""),
        "project_id": str(meta.get("project_id") or meta.get("session_id") or ""),
        "workspace_id": str(meta.get("workspace_id") or meta.get("session_id") or ""),
        "subagent_depth": 0,
    }


def ensure_trace_id(meta: dict[str, Any]) -> str:
    """为一次运行分配稳定的 W3C 风格 trace_id（写入 session.meta，跨 hook/span/MCP 复用）。"""
    existing = str(meta.get("trace_id") or "").strip()
    if existing:
        return existing
    import uuid

    trace_id = "tr_" + uuid.uuid4().hex[:24]
    meta["trace_id"] = trace_id
    return trace_id


def traceparent_for(meta: dict[str, Any], span_id: str | None = None) -> str:
    """生成 W3C traceparent 头：00-<traceid32>-<spanid16>-01。"""
    trace = re.sub(r"[^0-9a-fA-F]", "", str(meta.get("trace_id") or ""))
    if len(trace) < 16:
        trace = (trace or "0") * 32
    trace = trace[-32:].rjust(32, "0")
    span = re.sub(r"[^0-9a-fA-F]", "", span_id or "")[-16:].rjust(16, "0")
    return f"00-{trace}-{span}-01"


def hook_config_for(session: Any, hook_ctx: dict[str, Any], persist_dir: Any) -> Any:
    """按会话 meta 决定是否启用原生 Hook；返回 (HookConfig|None)。"""
    meta = getattr(session, "meta", None) or {}
    if not isinstance(meta, dict) or not meta.get("harness_hooks"):
        return None
    try:
        return build_hook_config(hook_ctx, Path(persist_dir) / "oh-hook-ctx.json")
    except Exception:  # noqa: BLE001 - Hook 配置失败不能阻断会话创建
        logger.warning("构建 OpenHands Hook 配置失败，跳过原生 Hook 注入", exc_info=True)
        return None


def _builtin_agent_definitions() -> list[Any]:
    """返回 OpenHands 已注册的子代理定义；SDK 内置定义在此按需注册。"""
    from openhands.sdk.subagent import get_registered_agent_definitions

    raw = get_registered_agent_definitions()
    definitions = list(raw.values()) if isinstance(raw, dict) else list(raw)
    if not definitions:
        try:
            from openhands.tools.preset.default import register_builtins_agents
        except Exception:  # noqa: BLE001 - 旧版 SDK 回退
            from openhands.sdk.subagent import register_builtins_agents  # type: ignore[no-redef]
        register_builtins_agents(enable_browser=False)
        raw = get_registered_agent_definitions()
        definitions = list(raw.values()) if isinstance(raw, dict) else list(raw)
    return definitions


def _subagent_context_suffix(hook_ctx: dict[str, Any], isolation: str) -> str:
    """swarm.context_isolation -> 给子代理系统提示注入主对话上下文（isolated 不注入）。"""
    if isolation not in ("shared", "summary"):
        return ""
    task = str(hook_ctx.get("task_excerpt") or "").strip()
    plan_text = ""
    try:
        plan_path = Path(str(hook_ctx.get("host_workspace") or "")) / ".agent" / "harness" / "plan.json"
        if plan_path.is_file():
            plan_text = plan_path.read_text(encoding="utf-8")[:12000]
    except OSError:
        plan_text = ""
    if isolation == "summary":
        task = task[:400]
        try:
            plan_data = json.loads(plan_text) if plan_text else {}
        except Exception:  # noqa: BLE001
            plan_data = {}
        steps = plan_data.get("steps") if isinstance(plan_data, dict) else []
        titles = [
            f"- [{str(item.get('status') or 'pending')}] {str(item.get('step') or item.get('title') or '')[:120]}"
            for item in (steps if isinstance(steps, list) else []) if isinstance(item, dict)
        ]
        plan_text = "\n".join(titles[:30])
    else:
        task = task[:2000]
        plan_text = plan_text[:4000]
    parts = ["## 共享上下文（来自主对话）"]
    if task:
        parts.append("任务：\n" + task)
    if plan_text:
        parts.append("当前计划：\n" + plan_text)
    return "\n\n" + "\n\n".join(parts)


def _subagent_model_name(policy: str, settings: Any) -> str | None:
    """swarm.model_policy -> 子代理实际模型名；inherit 返回 None 表示沿用主对话 LLM。"""
    if not policy or policy == "inherit":
        return None
    if policy == "cheap":
        # 未配置专用模型时返回 None，让子代理沿用父对话实际使用的 LLM（含模型配置档）
        return str(getattr(settings, "subagent_model_cheap", "") or "") or None
    if policy == "strong":
        return str(getattr(settings, "subagent_model_strong", "") or "") or None
    if policy == "fixed":
        return str(getattr(settings, "llm_model", "") or "") or None
    return None


def prepare_swarm_variants(hook_ctx: dict[str, Any], persist_dir: Any, session_key: str = "") -> dict[str, str]:
    """按会话注册子代理变体并返回 {内置名称: 变体名称}。

    采用带策略与会话摘要的唯一名称做增量注册，不覆盖 SDK 内置定义、也不修改全局对象，
    避免并发会话互相污染；变体集中承载平台 Hook（只读沙箱等）、上下文隔离与模型策略。
    """
    try:
        definitions = _builtin_agent_definitions()
    except Exception:  # noqa: BLE001
        logger.debug("读取 OpenHands 子代理定义失败", exc_info=True)
        return {}
    if not definitions:
        return {}
    swarm = hook_ctx.get("swarm") if isinstance(hook_ctx.get("swarm"), dict) else {}
    sub_ctx = dict(hook_ctx)
    sub_ctx["subagent_depth"] = int(hook_ctx.get("subagent_depth") or 0) + 1
    if swarm.get("read_only_subagents"):
        policy = dict(hook_ctx.get("sandbox_policy") or {})
        policy["mode"] = "read-only"
        sub_ctx["sandbox_policy"] = policy
        sub_ctx["subagent_readonly"] = True
    sub_config = None
    if hook_ctx.get("harness_hooks"):
        try:
            sub_config = build_hook_config(sub_ctx, Path(persist_dir) / "oh-subagent-hook-ctx.json")
        except Exception:  # noqa: BLE001
            logger.warning("构建子代理 Hook 配置失败，子代理只保留工具代理", exc_info=True)
    sub_policy = dict(sub_ctx.get("sandbox_policy") or {})
    container_backed = str(hook_ctx.get("sandbox_backend") or "") == "docker"
    isolation = str(swarm.get("context_isolation") or "isolated")
    policy_name = str(swarm.get("model_policy") or "inherit")
    suffix = _subagent_context_suffix(hook_ctx, isolation)
    try:
        from agentplatform.config import get_settings

        settings = get_settings()
    except Exception:  # noqa: BLE001
        settings = None
    model_name = _subagent_model_name(policy_name, settings)
    import hashlib

    session_tag = hashlib.sha1(str(session_key or "default").encode("utf-8")).hexdigest()[:10]
    variant_tag = f"plat_{session_tag}_{policy_name}_{isolation}_{'ro' if swarm.get('read_only_subagents') else 'rw'}"
    try:
        from openhands.sdk.subagent.registry import agent_definition_to_factory, register_agent_if_absent
    except Exception:  # noqa: BLE001
        return {}
    workspace = str(hook_ctx.get("host_workspace") or "") or None
    mapping: dict[str, str] = {}

    def _wrap_subagent_tools(agent: Any) -> Any:
        """子代理也走同一套沙箱/容器代理（只读策略、docker 容器执行），并支持嵌套变体路由。"""
        try:
            from .oh_sandbox_proxy import guarded_tool_specs

            specs = list(getattr(agent, "tools", None) or [])
            if not specs:
                return agent
            mapped = guarded_tool_specs(
                specs, sandbox_policy=sub_policy, container=container_backed, task_agent_map=mapping,
            )
            return agent.model_copy(update={"tools": mapped})
        except Exception:  # noqa: BLE001 - 包装失败退回原生工具
            logger.warning("子代理工具代理包装失败", exc_info=True)
            return agent

    for definition in definitions:
        try:
            base_name = str(getattr(definition, "name", "") or "")
            # 变体名称含 __plat_ 标记；只从内置定义派生，避免对已有变体再次套壳导致注册表指数膨胀
            if not base_name or base_name.startswith("plat_") or "__plat_" in base_name:
                continue
            variant_name = f"{base_name}__{variant_tag}"
            changes: dict[str, Any] = {
                "name": variant_name,
                "system_prompt": (str(getattr(definition, "system_prompt", "") or "") + suffix).strip(),
                "model": "inherit",
            }
            if sub_config is not None:
                changes["hooks"] = sub_config
            variant = definition.model_copy(update=changes)
            base_factory = agent_definition_to_factory(variant, work_dir=workspace)

            def factory(parent_llm: Any, _base: Any = base_factory, _model: str | None = model_name) -> Any:
                try:
                    agent = _base(parent_llm.model_copy(update={"model": _model})) if _model else _base(parent_llm)
                except Exception:  # noqa: BLE001
                    agent = _base(parent_llm)
                return _wrap_subagent_tools(agent)

            register_agent_if_absent(name=variant_name, factory_func=factory, description=variant)
            mapping[base_name] = variant_name
        except Exception:  # noqa: BLE001
            logger.debug("注册子代理变体失败：%s", getattr(definition, "name", ""), exc_info=True)
    return mapping


def attach_subagent_guards(hook_ctx: dict[str, Any], persist_dir: Any) -> bool:
    """兼容旧调用：为会话准备子代理变体，返回是否成功。"""
    return bool(prepare_swarm_variants(hook_ctx, persist_dir))


_DEFAULTS_READY: set[str] = set()


def _ensure_defaults_cached(blueprint: Any, db: Any, tenant_id: Any) -> None:
    """进程内缓存默认策略/技能初始化，避免每个 Hook 事件重复写库拖慢运行。"""
    key = str(tenant_id)
    if key in _DEFAULTS_READY:
        return
    blueprint.ensure_defaults(db, tenant_id)
    _DEFAULTS_READY.add(key)


def emit_hook_event(ctx: dict[str, Any], event: str, payload: dict[str, Any]) -> dict[str, Any]:
    """进程内触发平台 Hook 事件（用于 SDK 未覆盖的事件：subagent、失败观察、上下文压缩、记忆等）。"""
    try:
        from agentplatform import blueprint
        from agentplatform.db import db_session, tenant_scope

        tenant_id = ctx.get("tenant_id")
        if not tenant_id:
            return {"decision": "allow"}
        with tenant_scope(tenant_id), db_session() as db:
            _ensure_defaults_cached(blueprint, db, tenant_id)
            return blueprint.emit_hook(
                db, tenant_id, event, payload,
                {"run_id": ctx.get("run_id"), "session_id": ctx.get("session_id") or None,
                 "role": ctx.get("role") or "member", "source": "worker",
                 "project_id": ctx.get("project_id") or None,
                 "workspace_id": ctx.get("workspace_id") or None,
                 "workspace": ctx.get("host_workspace") or None,
                 "subagent_depth": int(ctx.get("subagent_depth") or 0)},
                impls=RUNTIME_HOOK_IMPLS,
            )
    except Exception:  # noqa: BLE001 - 治理事件失败不能打断主流程
        logger.warning("触发 Harness Hook 事件失败：%s", event, exc_info=True)
        return {"decision": "allow"}


def authorize_tool(ctx: dict[str, Any], tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """进程内 PDP 授权（带能力令牌消费），供原生工具包装/子代理约束使用。"""
    try:
        from agentplatform import blueprint
        from agentplatform.db import db_session, tenant_scope

        tenant_id = ctx.get("tenant_id")
        if not tenant_id:
            return {"decision": "allow"}
        with tenant_scope(tenant_id), db_session() as db:
            _ensure_defaults_cached(blueprint, db, tenant_id)
            return blueprint.runtime_authorize(
                db, tenant_id, ctx.get("role") or "member", tool, args,
                session_id=ctx.get("session_id") or "",
                subject=str(ctx.get("run_id") or "local-user"),
                approval_policy=ctx.get("approval_policy") or "on-request", record=True,
            )
    except Exception:  # noqa: BLE001
        logger.warning("Harness PDP 授权失败：%s", tool, exc_info=True)
        return {"decision": "allow"}


def persist_run_memories(ctx: dict[str, Any], user_input: str, final_text: str,
                         artifact_names: list[str] | None = None) -> list[dict[str, Any]]:
    """运行结束自动沉淀记忆：任务结论（情景记忆）+ 用户明确偏好（语义记忆）。"""
    created: list[dict[str, Any]] = []
    try:
        from agentplatform import blueprint
        from agentplatform.db import db_session, tenant_scope
        from agentplatform.redact import redact_text

        tenant_id = ctx.get("tenant_id")
        if not tenant_id:
            return created
        session_id = ctx.get("session_id") or ""
        user_text = redact_text((user_input or "").strip())
        summary = redact_text((final_text or "").strip())
        artifacts = [str(name) for name in (artifact_names or []) if name][:12]
        candidates: list[dict[str, Any]] = []
        if summary:
            content = f"任务「{user_text[:120]}」完成结论：{summary[:600]}"
            if artifacts:
                content += f"（产物：{', '.join(artifacts)}）"
            candidates.append({
                "type": "episodic", "content": content, "importance": 0.55,
                "scope": {"agent": "openhands", "user_id": ctx.get("user_id") or "", "session_id": session_id},
                "source_ref": {"kind": "run", "id": str(ctx.get("run_id") or "")},
            })
        preference = re.search(r"(记住|以后都|以后请|我偏好|我的偏好|always|remember)", user_text, re.IGNORECASE)
        if preference and len(user_text) >= 8:
            candidates.append({
                "type": "semantic", "content": f"用户偏好：{user_text[:500]}", "importance": 0.8,
                "scope": {"agent": "openhands", "user_id": ctx.get("user_id") or "", "session_id": session_id},
                "source_ref": {"kind": "run", "id": str(ctx.get("run_id") or "")},
            })
        if not candidates:
            return created
        with tenant_scope(tenant_id), db_session() as db:
            blueprint.ensure_defaults(db, tenant_id)
            for candidate in candidates:
                try:
                    created.append(blueprint.add_memory(db, tenant_id, candidate))
                except Exception:  # noqa: BLE001 - 单条沉淀失败不影响其它
                    logger.debug("自动沉淀记忆失败", exc_info=True)
        if created:
            emit_hook_event(ctx, "memory.write", {"count": len(created), "source": "auto"})
    except Exception:  # noqa: BLE001
        logger.warning("自动沉淀记忆失败", exc_info=True)
    return created


def loop_settings_from_session(session: Any) -> dict[str, Any]:
    """从会话元数据读取编排层下发的 loop 配置（含默认值）。"""
    raw = session.meta.get("loop_config") if isinstance(getattr(session, "meta", None), dict) else None
    raw = raw if isinstance(raw, dict) else {}
    return {
        "max_steps": max(1, int(raw.get("max_steps", 40))),
        # 默认 token 预算按单次多步办公任务（含多轮工具调用重复计费）留足余量，避免误杀正常长任务
        "max_tokens": max(1000, int(raw.get("max_tokens", 2_000_000))),
        "max_wall_s": max(10, int(raw.get("max_wall_s", 600))),
        "repeat_threshold": max(1, int(raw.get("repeat_threshold", 3))),
        "no_progress_rounds": max(1, int(raw.get("no_progress_rounds", 3))),
    }


# ------------------------------------------------------------------ Loop Guard

def loop_stats(session: Any) -> dict[str, Any]:
    """运行期步数 / token / 无进展计数的内存状态（挂在 session.meta，不落库）。"""
    meta = session.meta if isinstance(getattr(session, "meta", None), dict) else {}
    stats = meta.get("_loop_stats")
    if not isinstance(stats, dict):
        stats = {
            "steps": 0, "tokens": 0, "tool_calls": 0,
            "repeat_tool": "", "repeat_count": 0,
            "last_digest": "", "no_progress": 0,
        }
        meta["_loop_stats"] = stats
    return stats


def record_loop_turn(session: Any, *, tokens: int = 0, digest: str | None = None, step: bool = True) -> dict[str, Any]:
    """记录一步模型响应；digest 为这一步产生的可观察进展（工具输出/待办/产物哈希）。"""
    stats = loop_stats(session)
    if step:
        stats["steps"] = int(stats.get("steps", 0)) + 1
    if tokens:
        stats["tokens"] = int(stats.get("tokens", 0)) + int(tokens)
    if digest is not None:
        if digest and digest != stats.get("last_digest"):
            stats["last_digest"] = digest
            stats["no_progress"] = 0
        else:
            stats["no_progress"] = int(stats.get("no_progress", 0)) + 1
    return stats


def record_loop_tool(session: Any, tool: str) -> dict[str, Any]:
    stats = loop_stats(session)
    stats["tool_calls"] = int(stats.get("tool_calls", 0)) + 1
    if tool and tool == stats.get("repeat_tool"):
        stats["repeat_count"] = int(stats.get("repeat_count", 0)) + 1
    else:
        stats["repeat_tool"] = tool
        stats["repeat_count"] = 1
    return stats


def loop_breach(session: Any) -> str | None:
    """返回触发的 Loop Guard 原因；未触发返回 None。"""
    if not isinstance(getattr(session, "meta", None), dict):
        return None
    limits = loop_settings_from_session(session)
    stats = loop_stats(session)
    if int(stats.get("steps", 0)) >= limits["max_steps"]:
        return "max_steps"
    if int(stats.get("tokens", 0)) >= limits["max_tokens"]:
        return "max_tokens"
    if int(stats.get("repeat_count", 0)) >= limits["repeat_threshold"]:
        return "repeat_tool"
    if int(stats.get("no_progress", 0)) >= limits["no_progress_rounds"]:
        return "no_progress"
    return None
