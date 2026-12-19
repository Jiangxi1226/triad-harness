"""产品版运行时适配器：基于 agent-arena 的 OpenHands 适配层。

模型出口为平台直连，办公与企业工具经 MCP 网关统一治理，工作区由沙箱（local / docker）承载。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from agentplatform import quality
from agentplatform.config import Settings, get_settings
from agentplatform.contracts import APPROVAL_DECISION_LABELS, APPROVAL_POLICIES
from agentplatform.identity import (
    TRIAD_IDENTITY_PROMPT,
    TRIAD_PERSONA,
    TRIAD_PROMPT_KWARGS,
    apply_triad_prompt_overrides,
)
from agentplatform import billing
from agentplatform.model_profiles import ResolvedModel
from pydantic import SecretStr

from . import quota

logger = logging.getLogger(__name__)

_ARENA: Any = None


ASK_PROMPT = (
    "默认自主决策：能根据上下文合理假设的细节直接判断并推进，不要为可自行决定的细节追问，也不要输出长表单或连环问题。"
    "只有目标或对象完全无法判断、不同理解会明显影响结果时，才用一句简短问题确认；关键选择可枚举时调用 ask_user 给出 2-4 个选项（单选/多选），"
    "调用后立即结束本轮等待用户选择。信息不足但可以先交付有价值结果时就直接做，并在结尾简短说明还需要哪些信息。"
)

NO_ASK_PROMPT = (
    "当前是任务运行，必须自主完成：不要调用 ask_user / interaction_ask_user，不要向用户提问或等待选择。"
    "信息缺失时按现有材料继续完成，在对应位置写“待补充（已查：年报/季报/联网等来源）”，然后交付；"
    "不要因为缺少某个系统或数据源就停下来。"
)

OH_FINISH_PROMPT = (
    "任务完成或确认无法继续时，调用 finish 工具结束本轮，让运行时的完成检查生效；"
    "不要只发一条普通消息就停止。调用 finish 前先确认：占位符已清零、填写说明已生成、"
    "关键数字带页码/来源、主要章节有实质分析；不要为了结束而提前 finish。"
    "质量目标（高于最低验收线）：正文≥5000 汉字、页码/来源≥45 处、待补充≤5 处且写明原因、"
    "每个模板主题 2-4 句实质分析；营业收入、归母净利润、经营活动现金流净额、总资产、"
    "归母净资产、最新季度营业收入与归母净利润都要带页码/来源。"
    "逐字段取证：每个【】字段先找来源再填；工具列表中有 mcp__finance__* 时，带“天罡”的字段必须调用"
    "（get_company、get_balance_statement、get_income_statement、get_cash_flow_statement、"
    "get_financial_health_models、get_fraud_motivation_analysis 等）；没有 finance 工具时不要询问或等待用户，"
    "直接用年报/季报/联网结果并在文中注明“已查来源：…”。行业/监管/舆情字段先 web_search，"
    "年报/季报字段提取页码；只有报告、天罡、联网都查不到时才写“待补充（已查：…）”，全篇待补充≤5。"
    "任务运行禁止调用 ask_user / interaction_ask_user 或向用户提问；遇到缺失信息按现有材料继续，"
    "不要停下来等待选择。本轮如果还要修改，必须实际调用工具，不能只发一条“接下来我会…”的普通消息就结束。"
    "fill_plan 的键写【占位符】或模板中的 [方括号字段] 原文；标为待填写/系统占位说明的 [...] 也要用内容替换，"
    "不能保留方括号；不要替换模板说明、标签或整段文字；静态段落保留率必须≥95%。"
    "编辑 JSON/MD 时 file_editor 每次必须带 command（view/create/str_replace/insert/undo_edit）和 path；"
    "只给 old_str/new_str 会被拒绝。fill-template 后仍有【】占位符时，可用 word_tool.py "
    "replace-text 定点替换，或更新 fill_plan.json 后从 inbox 模板重新 fill-template 到同一输出。"
)


WEB_SEARCH_PROMPT = (
    "需要最新信息或外部资料时，先调用 web_search 搜索；抓取正文用 web_fetch。"
    "在最终回答末尾列出参考来源（标题 + 链接），不要编造链接。"
)

PLAN_MODE_PROMPT = (
    "当前处于计划模式：只输出可执行的分布骤计划、交付物和验收标准，"
    "不要调用任何写文件、修改文件、执行命令或会改变工作区的工具；等待用户确认计划后再执行。"
)

VISUAL_PROMPT = (
    "需要确认页面或文档的最终视觉效果时，可调用 visual_check（HTML/URL/图片/PDF/Office 文档）；"
    "它会渲染截图并让视觉模型检查是否完整、清晰、无重叠截断。视觉检查会消耗一次视觉模型调用，按需使用。"
)


def session_prompts(session: Any) -> list[str]:
    """会话级附加提示：任务运行禁止提问，聊天才启用追问；其余为记忆、联网、计划模式。"""
    parts: list[str] = [TRIAD_IDENTITY_PROMPT, ASK_PROMPT if session.meta.get("chat") else NO_ASK_PROMPT]
    memory = str(session.meta.get("memory_text") or "").strip()
    if memory:
        parts.append(memory)
    if session.meta.get("web"):
        parts.append(WEB_SEARCH_PROMPT)
    if session.meta.get("visual"):
        parts.append(VISUAL_PROMPT)
    if session.meta.get("plan_mode"):
        parts.append(PLAN_MODE_PROMPT)
    return parts


def template_fill_task(task: str) -> bool:
    """单文档模板填充任务：一个交付物需要连续修改，拆子任务会丢上下文、放大工具开销。

    只看用户本轮输入（prompt_section 以 ``\\n\\n---\\n\\n`` 分隔）：工作区说明/技能文本里常出现
    “模板”“占位符”等字样，拼进来的说明不能参与判定，否则所有任务都会误走模板分支。
    """
    text = str(task or "").split("\n\n---\n\n", 1)[0]
    return "模板" in text and any(word in text for word in ("填写", "填充", "占位符"))


def bootstrap_arena(settings: Settings | None = None) -> Any:
    """把 agent-arena 加入 import 路径，并用环境变量覆盖它的端口常量（避免与验证装置互相干扰）。"""
    global _ARENA
    if _ARENA is not None:
        return _ARENA
    settings = settings or get_settings()
    arena = Path(settings.arena_path).resolve()
    if not (arena / "runtimes.py").is_file():
        raise RuntimeError(f"找不到 agent-arena：{arena}")
    os.environ.setdefault("OFFICE_MCP_PORT", str(settings.office_mcp_port))
    os.environ.setdefault("CORP_MCP_PORT", str(settings.corp_mcp_port))
    os.environ.setdefault("CORP_HTTP_PORT", str(settings.corp_http_port))
    if str(arena) not in sys.path:
        sys.path.insert(0, str(arena))
    import runtimes as RT

    _ARENA = RT
    return RT


def patch_runs_root(runs_root: Path) -> None:
    """arena 的运行目录常量默认指向 agent-arena/_runs，这里改到产品的工作区根目录。"""
    RT = bootstrap_arena()
    RT.RUNS = runs_root


class LlmConfig:
    """模型出口参数，集中在一处。

    未选用模型配置时用平台级配置。协议以配置里的 protocol 为准；平台级配置没有 protocol，按接口地址推断：
    以 ``/anthropic`` 结尾走 Anthropic Messages 协议，否则走 OpenAI 兼容协议。
    """

    def __init__(self, settings: Settings, profile: ResolvedModel | None = None) -> None:
        self.settings = settings
        self.profile = profile
        self.api_key = profile.api_key if profile else settings.litellm_api_key
        self.thinking = bool(settings.llm_thinking_enabled)

    @property
    def anthropic(self) -> bool:
        if self.profile:
            return self.profile.protocol == "anthropic"
        return self.settings.litellm_base_url.rstrip("/").endswith("/anthropic")

    @property
    def base_url(self) -> str:
        return self.profile.base_url if self.profile else self.settings.litellm_base_url

    @property
    def model(self) -> str:
        return self.profile.model if self.profile else self.settings.llm_model

    @property
    def pricing(self) -> billing.PricingRule:
        """本次运行的计费规则：选用了模型配置时用其规则；否则按平台级模型与单价推出。"""
        if self.profile:
            return self.profile.pricing
        return billing.pricing_for_model(self.model, self.settings.input_price, self.settings.output_price)

    def openhands_params(self) -> tuple[str, str, str]:
        return f"{'anthropic' if self.anthropic else 'openai'}/{self.model}", self.base_url, self.api_key

    def model_name(self) -> str:
        return self.model


def _quota_attempts(settings: Settings) -> int:
    """429 重试次数；配额关闭时不做额外重试。"""
    if not settings.model_quota_enabled:
        return 1
    return max(1, int(settings.model_quota_retries))


def _quota_llm_class(base: type, model_name: str, session: Any, settings: Settings) -> type:
    """给 OpenHands LLM 套一层模型并发闸门。"""
    if not settings.model_quota_enabled:
        return base

    class _QuotaLLM(base):  # type: ignore[misc, valid-type]
        def generate(self, *args: Any, **kwargs: Any) -> Any:
            attempts = _quota_attempts(settings)
            for attempt in range(1, attempts + 1):
                try:
                    with quota.model_call(model_name, session, settings):
                        return super().generate(*args, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    if attempt >= attempts or not quota.is_rate_limit_error(exc):
                        raise

        async def agenerate(self, *args: Any, **kwargs: Any) -> Any:
            attempts = _quota_attempts(settings)
            for attempt in range(1, attempts + 1):
                try:
                    with quota.model_call(model_name, session, settings):
                        return await super().agenerate(*args, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    if attempt >= attempts or not quota.is_rate_limit_error(exc):
                        raise

    return _QuotaLLM








def mcp_endpoints(settings: Settings, tenant_id: str, run_id: str, traceparent: str = "") -> dict[str, dict[str, Any]]:
    """OpenHands 使用的企业与办公工具入口（经 MCP 网关）。"""
    from agentplatform.gwauth import issue_tool_token

    base = settings.mcp_gateway_url.rstrip("/")
    headers = {"Authorization": f"Bearer {issue_tool_token(settings, tenant_id=tenant_id, run_id=run_id)}"}
    if traceparent:
        headers["traceparent"] = traceparent
    return {
        "office": {"url": f"{base}/office/mcp", "headers": headers},
        "corp": {"url": f"{base}/corp/mcp", "headers": headers},
        "harness": {"url": f"{base}/harness/mcp", "headers": headers},
        "web": {"url": f"{base}/web/mcp", "headers": headers},
        "visual": {"url": f"{base}/visual/mcp", "headers": headers},
        "interaction": {"url": f"{base}/interaction/mcp", "headers": headers},
        "finance": {"url": f"{base}/finance/mcp", "headers": headers},
    }


def image_data_urls(session: Any) -> list[str]:
    """把本轮图片编码成 data URL；最多 4 张，读不到的文件直接跳过。"""
    import base64
    import mimetypes

    urls: list[str] = []
    for rel in (session.meta.get("images") or [])[:4]:
        path = Path(session.workspace) / str(rel)
        if not path.is_file():
            continue
        mime = mimetypes.guess_type(str(path))[0] or "image/png"
        try:
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError:
            continue
        urls.append(f"data:{mime};base64,{encoded}")
    return urls


# ---------------------------------------------------------------- 审批策略




def approval_policy(session: Any) -> str:
    policy = str(session.meta.get("approval_policy") or "on-request")
    return policy if policy in APPROVAL_POLICIES else "on-request"


def needs_approval(session: Any, scenario_approval: bool) -> bool:
    """审批场景或在 untrusted 策略下启用人工确认；never 始终不确认。"""
    policy = approval_policy(session)
    if policy == "never":
        return False
    return scenario_approval or policy == "untrusted"


def _interrupt_on(session: Any) -> dict[str, bool]:
    """需要人工确认的工具：文件写入、删除、shell，以及会改工作区或执行命令的 harness 工具。"""
    if approval_policy(session) == "never":
        return {}
    rules = {"write_file": True, "edit_file": True}
    if session.meta.get("harness"):
        rules.update({
            "harness_edit_file": True,
            "harness_apply_patch": True,
            "harness_restore": True,
            "harness_run_tests": True,
        })
    if approval_policy(session) == "untrusted":
        rules.update({"delete": True, "execute": True})
        if session.meta.get("harness"):
            rules.update({"harness_checkpoint": True, "harness_update_plan": True})
    return rules






# ---------------------------------------------------------------- openhands


def strip_anthropic_tool_type() -> None:
    """LiteLLM 给 Anthropic 协议的自定义工具固定带上 ``type: custom``，部分兼容端点（如 DeepSeek）只接受不带 type 的写法。

    官方 Anthropic 的自定义工具 type 默认就是 custom，去掉后两类端点都能用。
    """
    from litellm.llms.anthropic.chat.transformation import AnthropicConfig

    original = AnthropicConfig._map_tool_helper
    if getattr(original, "_platform_patched", False):
        return

    def patched(self, tool):
        mapped, mcp_server = original(self, tool)
        if isinstance(mapped, dict) and mapped.get("type") == "custom":
            mapped = {key: value for key, value in mapped.items() if key != "type"}
        return mapped, mcp_server

    patched._platform_patched = True
    AnthropicConfig._map_tool_helper = patched


class PlatformOpenHandsRuntime:
    name = "openhands"
    # critic 在 finish 时负责自迭代；外部验收保留两轮兜底，避免模型提前收尾后直接判失败。
    acceptance_max_rounds = 2

    def __init__(self, sandbox: Any, llm: LlmConfig) -> None:
        RT = bootstrap_arena()
        from runtimes import OpenHandsRuntime

        if llm.anthropic:
            strip_anthropic_tool_type()

        owner = self

        class _Impl(OpenHandsRuntime):
            def _conversation(self_inner, session):  # noqa: ANN001, N805
                if session.id in self_inner._convs:
                    return self_inner._convs[session.id]
                from pydantic import SecretStr

                from openhands.sdk import LLM, Agent, Conversation

                persist = RT.RUNS / session.id / "oh-persist"
                persist.mkdir(parents=True, exist_ok=True)
                from . import harness_runtime

                hook_ctx = harness_runtime.runtime_ctx_for(session, sandbox, self.settings)
                hook_config = harness_runtime.hook_config_for(session, hook_ctx, persist.parent)
                if not isinstance(getattr(self_inner, "_harness_ctxs", None), dict):
                    self_inner._harness_ctxs = {}
                self_inner._harness_ctxs[session.id] = hook_ctx
                model_name, base_url, api_key = llm.openhands_params()
                llm_cls = _quota_llm_class(self_inner._LLM, llm.model, session, llm.settings)
                llm_kwargs: dict[str, Any] = {
                    "model": model_name, "base_url": base_url, "api_key": SecretStr(api_key),
                    "stream": False, "num_retries": self.settings.llm_max_retries,
                    "timeout": self.settings.oh_llm_timeout_seconds,
                    "usage_id": "agent-platform",
                }
                if llm.thinking:
                    if not llm.anthropic and llm.model.lower().startswith(("qwen", "qwq")):
                        llm_kwargs["litellm_extra_body"] = {"enable_thinking": True}
                    elif llm.anthropic and llm.settings.llm_anthropic_thinking:
                        llm_kwargs["extended_thinking_budget"] = 4096
                llm_obj = llm_cls(**llm_kwargs)
                # 模板填充是单交付物任务：默认不挂子代理，避免子代理另写 fill_plan.json 而没落到 docx；
                # 非模板任务保持原生子代理，需要时可用 meta.oh_subagents 覆盖。
                template = template_fill_task(session.task)
                swarm_cfg = session.meta.get("swarm") if isinstance(session.meta.get("swarm"), dict) else {}
                subagents = bool(session.meta.get("oh_subagents", not template)) and bool(swarm_cfg.get("enabled", True))
                # 仅当本会话启用子代理时注册带会话后缀的策略变体（只读/上下文隔离/模型策略/子代理 Hook），
                # 返回 {内置子代理名: 本会话变体名}；不修改 SDK 全局内置定义。
                agent_map = (
                    harness_runtime.prepare_swarm_variants(hook_ctx, persist.parent, session_key=str(session.id))
                    if subagents else {}
                )
                base_tools = self_inner._get_default_tools(enable_browser=False, enable_sub_agents=subagents)
                # 所有任务都套用沙箱策略守卫；docker 后端下 terminal/file_editor 走容器代理。
                from .oh_sandbox_proxy import bind_runtime, guarded_tool_specs

                raw_policy = session.meta.get("sandbox_policy")
                sandbox_policy = raw_policy if isinstance(raw_policy, dict) else {}
                container_backed = bool(getattr(sandbox, "backend", "") == "docker")
                bind_runtime(str(sandbox.workspace), sandbox)
                tools = guarded_tool_specs(
                    base_tools,
                    profile=quality.profile_for_task(session.task, session.meta) if template else "",
                    sandbox_policy=sandbox_policy,
                    container=container_backed,
                    task_agent_map=agent_map,
                )
                if template:
                    # 内部 critic 只在模型主动 finish 时触发；模板任务失败时再由平台
                    # 外部验收回灌一次，保证结构/页码/待补充原因等问题有机会修复。
                    owner.acceptance_continue = "external"
                agent_kwargs: dict[str, Any] = {}
                apply_triad_prompt_overrides()
                agent_kwargs["persona"] = TRIAD_PERSONA
                agent_kwargs["system_prompt_kwargs"] = dict(TRIAD_PROMPT_KWARGS)
                extra_prompts = session_prompts(session)
                if llm.settings.oh_agent_skills or extra_prompts:
                    from agentplatform.context import builtin_skills, office_playbook

                    from openhands.sdk import AgentContext
                    from openhands.sdk.context import Skill

                    skills = []
                    if llm.settings.oh_agent_skills:
                        for item in builtin_skills():
                            try:
                                skills.append(Skill(
                                    name=str(item["name"]), content=str(item["content"]),
                                    description=str(item.get("description") or item["name"]),
                                ))
                            except Exception:  # noqa: BLE001 - 单个技能格式异常不影响运行
                                continue
                    suffix_parts = [
                        part for part in (
                            office_playbook()
                            if session.meta.get("office") and llm.settings.office_playbook_enabled
                            else "",
                        ) if part
                    ]
                    if session.meta.get("office"):
                        # 让 OH 走原生 finish 收尾，critic 才会在最终交付上触发自动复核。
                        suffix_parts.append(OH_FINISH_PROMPT)
                    # 持久化计划（Todo）摘要注入：让模型在续跑/新一轮时看到当前进度
                    plan_path = Path(str(session.meta.get("host_workspace") or session.workspace)) / ".agent" / "harness" / "plan.json"
                    try:
                        if plan_path.is_file():
                            plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
                            steps = plan_data.get("steps") if isinstance(plan_data, dict) else None
                            if isinstance(steps, list) and steps:
                                lines = []
                                for item in steps[:12]:
                                    if not isinstance(item, dict):
                                        continue
                                    mark = {"completed": "[x]", "in_progress": "[~]", "blocked": "[!]", "cancelled": "[-]"}.get(
                                        str(item.get("status") or "pending"), "[ ]")
                                    lines.append(f"{mark} {item.get('id', '')} {item.get('step', '')}".strip())
                                summary = plan_data.get("summary") if isinstance(plan_data.get("summary"), dict) else {}
                                suffix_parts.append(
                                    f"当前任务计划（v{plan_data.get('version', 1)}，完成 {summary.get('completed', 0)}/{summary.get('total', len(steps))}）：\n"
                                    + "\n".join(lines)
                                )
                    except Exception:  # noqa: BLE001 - 计划读取失败不影响运行
                        pass
                    suffix_parts.extend(extra_prompts)
                    agent_kwargs["agent_context"] = AgentContext(
                        skills=skills,
                        system_message_suffix=("\n\n".join(suffix_parts) or None),
                    )
                if llm.settings.oh_condenser_enabled:
                    from .oh_condenser import HarnessCondenser

                    ctx_cfg = session.meta.get("context_config") if isinstance(session.meta.get("context_config"), dict) else {}
                    budget = ctx_cfg.get("budget") if isinstance(ctx_cfg.get("budget"), dict) else {}
                    max_tokens = int(llm.settings.oh_condenser_max_tokens)
                    try:
                        limit = int(budget.get("limit") or 0)
                        hard = float(budget.get("hard") or 0.85)
                    except (TypeError, ValueError):
                        limit, hard = 0, 0.85
                    if limit > 0:
                        hard = min(0.95, max(0.3, hard))
                        max_tokens = min(max_tokens, max(4000, int(limit * hard)))
                    agent_kwargs["condenser"] = HarnessCondenser(
                        llm=llm_obj,
                        max_size=llm.settings.oh_condenser_max_size,
                        max_tokens=max_tokens,
                        harness_ctx=hook_ctx if session.meta.get("harness_hooks") else None,
                        harness_config={
                            "context": budget if isinstance(budget, dict) else {},
                            "compactor": ctx_cfg.get("compactor") if isinstance(ctx_cfg.get("compactor"), dict) else {},
                            "force_compact": bool(session.meta.get("force_compact")),
                        },
                    )
                mcp_config: dict[str, Any] = {}
                traceparent = harness_runtime.traceparent_for(session.meta)
                endpoints = mcp_endpoints(self.settings, str(session.meta.get("tenant_id")),
                                         str(session.meta.get("run_id")), traceparent=traceparent)
                from openhands.sdk.mcp.config import MCPServer

                skill_mcp_policy = session.meta.get("skill_mcp") if isinstance(session.meta.get("skill_mcp"), dict) else {}
                bound_groups = {
                    str(group) for group in (skill_mcp_policy.get("gateway_groups") or []) if str(group).strip()
                }
                for key, flag in (("office", "office"), ("corp", "corp"), ("harness", "harness"),
                                  ("web", "web"), ("visual", "visual"), ("interaction", "interaction"),
                                  ("finance", "finance")):
                    if key == "interaction" and not session.meta.get("chat"):
                        continue  # 任务/办公会话保持自主完成，不暴露 ask_user
                    if session.meta.get(flag, False) or key in bound_groups:
                        ep = endpoints[key]
                        kwargs: dict[str, Any] = {"url": ep["url"], "transport": "http", "headers": ep["headers"]}
                        if key == "harness":
                            kwargs["timeout"] = float(self.settings.mcp_harness_timeout_seconds)
                        elif key == "web":
                            kwargs["timeout"] = float(self.settings.mcp_web_timeout_seconds)
                        elif key == "finance":
                            kwargs["timeout"] = float(self.settings.mcp_finance_timeout_seconds)
                        elif key in ("visual", "interaction"):
                            kwargs["timeout"] = float(self.settings.mcp_harness_timeout_seconds)
                        mcp_config[key] = MCPServer(**kwargs)
                # 租户自定义/导入的 MCP Server：与网关 7 组共存，使用 custom_ 前缀避免 key 冲突；
                # 凭据按 MCPServer 字段类型包装成 SecretStr，仅注入当前运行的 mcp_config，不写日志。
                for index, item in enumerate(session.meta.get("custom_mcp_servers") or []):
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or item.get("id") or f"server_{index}")
                    safe = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in name)[:36] or f"server_{index}"
                    key = f"custom_{index}_{safe}"
                    transport = str(item.get("transport") or "http").lower()
                    try:
                        if transport in ("stdio", "command"):
                            command = str(item.get("command") or "").strip()
                            if not command or any(ch in command for ch in ("\x00", "\n", "\r")) or any(
                                    token in command for token in ("&&", "||", ";", "|", "`", "$(")):
                                logger.warning("自定义 MCP %s command 不合法，跳过", name)
                                continue
                            kwargs = {"transport": "stdio", "command": command,
                                      "args": [str(arg) for arg in (item.get("args") or [])]}
                            env = item.get("env")
                            if isinstance(env, dict) and env:
                                kwargs["env"] = {str(k): SecretStr(str(v)) for k, v in env.items()}
                            mcp_config[key] = MCPServer(**kwargs)
                        else:
                            url = str(item.get("url") or "").strip()
                            if not url or any(ch.isspace() for ch in url):
                                logger.warning("自定义 MCP %s 缺少或非法 url，跳过", name)
                                continue
                            from urllib.parse import urlparse

                            parsed_url = urlparse(url)
                            if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
                                logger.warning("自定义 MCP %s url 协议不支持，跳过", name)
                                continue
                            kwargs = {"url": url, "transport": "sse" if transport == "sse" else "http"}
                            headers = item.get("headers")
                            if isinstance(headers, dict) and headers:
                                kwargs["headers"] = {str(k): SecretStr(str(v)) for k, v in headers.items()}
                            mcp_config[key] = MCPServer(**kwargs)
                    except Exception:  # noqa: BLE001 - 单个自定义 MCP 配置异常不影响主运行
                        logger.warning("自定义 MCP %s 注入失败", name, exc_info=True)
                if mcp_config:
                    agent_kwargs["mcp_config"] = mcp_config
                # 自定义 critic 必须先于会话状态恢复导入：恢复包含它的 base_state 时，
                # 反序列化依赖该类已在 CriticBase 的子类注册表里。
                from .oh_critic import WorkspaceAcceptanceCritic
                if llm.settings.oh_critic_enabled and session.meta.get("office"):
                    from openhands.sdk.critic import IterativeRefinementConfig

                    agent_kwargs["critic"] = WorkspaceAcceptanceCritic(
                        workspace=str(session.workspace),
                        profile=quality.profile_for_task(session.task, session.meta),
                        iterative_refinement=IterativeRefinementConfig(
                            success_threshold=llm.settings.oh_critic_threshold,
                            max_iterations=llm.settings.oh_critic_max_iterations,
                        ),
                    )
                agent = self_inner._Agent(llm=llm_obj, tools=tools, **agent_kwargs)
                conv = self_inner._Conversation(
                    agent=agent,
                    workspace=sandbox.oh_workspace(),
                    persistence_dir=str(persist),
                    conversation_id=self_inner._conversation_id_of(session),
                    hook_config=hook_config,
                    visualizer=None,
                    stuck_detection=bool(llm.settings.oh_stuck_detection),
                )
                if needs_approval(session, session.scenario == "approval"):
                    from openhands.sdk.security.confirmation_policy import AlwaysConfirm

                    conv.set_confirmation_policy(AlwaysConfirm())
                elif session.meta.get("harness_hooks"):
                    from openhands.sdk.security.confirmation_policy import NeverConfirm

                    # on-request 的普通任务全程自主执行：PDP 的 ask 由平台 Hook 记录与审计，
                    # 不接入 OpenHands 确认流，否则每次 shell/写文件动作都会挂起等待人工审批。
                    conv.set_confirmation_policy(NeverConfirm())
                cid = getattr(conv.state, "id", None)
                if cid:
                    session.meta["oh_conversation_id"] = str(cid)
                self_inner._convs[session.id] = conv
                # 恢复的会话：历史事件在上一个作业里已经落库，只推送新增部分
                self_inner._seen[session.id] = len(conv.state.events)
                return conv

            def _conversation_id_of(self_inner, session):  # noqa: ANN001, N805
                raw = session.meta.get("oh_conversation_id")
                if not raw:
                    return None
                import uuid as _uuid

                return _uuid.UUID(str(raw))  # SDK 要求 ConversationID 是 UUID 对象

            def start(self_inner, session):  # noqa: ANN001, N805
                """有图片时发送多模态用户消息；没有图片时走 arena 的默认启动。"""
                images = image_data_urls(session)
                if not images:
                    return super().start(session)
                import threading

                from runtimes import _task_text

                conv = self_inner._conversation(session)
                session.status = "running"
                session.bus.emit("status", body="running", detail=f"conversation created · 图片 {len(images)} 张")

                def runner() -> None:
                    try:
                        from openhands.sdk.llm.message import ImageContent, Message, TextContent

                        conv.send_message(Message(role="user", content=[
                            TextContent(text=_task_text(session)), ImageContent(image_urls=images),
                        ]))
                        conv.run()
                        self_inner._drain(session)
                        if session.status == "running":
                            status = str(getattr(conv.state, "execution_status", "done")).lower()
                            if "finish" in status:
                                session.status = "done"
                            elif "confirm" in status or "wait" in status:
                                session.status = "paused"
                                session.bus.emit("status", body="paused", detail="waiting for confirmation")
                            else:
                                session.status = status
                            session.bus.emit("status", body=session.status, detail="run returned")
                    except Exception as exc:  # noqa: BLE001
                        import traceback

                        session.status = "error"
                        session.bus.emit("error", title=type(exc).__name__, body=str(exc)[:1600])
                        session.bus.emit("error", title="traceback", body=traceback.format_exc()[:2500])

                thread = threading.Thread(target=runner, daemon=True)
                session.thread = thread
                thread.start()

            def interrupt_requests(self_inner, session):  # noqa: ANN001, N805
                from openhands.sdk.conversation.state import ConversationState

                conv = self_inner._convs.get(session.id)
                if conv is None:
                    return []
                requests = []
                for event in ConversationState.get_unmatched_actions(conv.state.active_branch()):
                    args = getattr(event, "action", None)
                    requests.append({"name": getattr(event, "tool_name", "?"),
                                     "args": args.model_dump(exclude_defaults=True) if hasattr(args, "model_dump") else {}})
                return requests

            def _emit(self_inner, session, ev):  # noqa: ANN001, N805
                """把 ActionEvent 的推理内容补成 reasoning 事件、治理事件与循环熔断，并在每次模型调用后上报用量。"""
                from . import harness_runtime

                ctx = getattr(self_inner, "_harness_ctxs", {}).get(session.id)
                name = type(ev).__name__
                tool_name = str(getattr(ev, "tool_name", "") or "")
                is_subagent = tool_name.lower() in ("task", "task_tool", "spawn_subagent", "subagent")
                if name == "ActionEvent":
                    thought = getattr(ev, "thought", None) or []
                    text = " ".join(getattr(item, "text", "") or "" for item in thought).strip()
                    body = text or (getattr(ev, "reasoning_content", None) or "")
                    if body:
                        session.bus.emit("reasoning", title="思考", body=body[:8000])
                    if is_subagent and ctx:
                        harness_runtime.emit_hook_event(ctx, "subagent.start", {"tool": tool_name, "source": "openhands"})
                        swarm_meta = session.meta.get("swarm") if isinstance(session.meta.get("swarm"), dict) else {}
                        try:
                            timeout_s = float(swarm_meta.get("timeout_s") or 0)
                        except (TypeError, ValueError):
                            timeout_s = 0.0
                        if timeout_s > 0:
                            timers = getattr(self_inner, "_subagent_timers", None)
                            if not isinstance(timers, dict):
                                timers = {}
                                self_inner._subagent_timers = timers
                            old = timers.pop(session.id, None)
                            if old is not None:
                                old.cancel()

                            def _on_subagent_timeout(_sid=session.id, _ctx=ctx, _tool=tool_name, _limit=timeout_s):
                                session.status = "error"
                                session.bus.emit("error", title="subagent.timeout",
                                                 body=f"子代理执行超过 {int(_limit)}s，已中断")
                                harness_runtime.emit_hook_event(_ctx, "subagent.timeout",
                                                                {"tool": _tool, "timeout_s": _limit})
                                conv_obj = self_inner._convs.get(_sid)
                                if conv_obj is not None:
                                    try:
                                        conv_obj.interrupt()
                                    except Exception:  # noqa: BLE001
                                        pass

                            timer = threading.Timer(timeout_s, _on_subagent_timeout)
                            timer.daemon = True
                            timers[session.id] = timer
                            timer.start()
                    if ctx:
                        loop = harness_runtime.loop_settings_from_session(session)
                        args_obj = getattr(ev, "action", None)
                        try:
                            sig_args = (
                                json.dumps(args_obj.model_dump(exclude_defaults=True), ensure_ascii=False, sort_keys=True, default=str)
                                if hasattr(args_obj, "model_dump") else str(args_obj)
                            )
                        except Exception:  # noqa: BLE001
                            sig_args = str(args_obj)
                        sig = f"{tool_name}:{sig_args[:2000]}"
                        harness_runtime.record_loop_tool(session, sig)
                        last_sigs = getattr(self_inner, "_last_action_sig", None)
                        if not isinstance(last_sigs, dict):
                            last_sigs = {}
                            self_inner._last_action_sig = last_sigs
                        last_sigs[session.id] = sig
                        state = getattr(self_inner, "_loop_state", None)
                        if not isinstance(state, dict):
                            state = {}
                            self_inner._loop_state = state
                        st = state.setdefault(session.id, {"sig": "", "count": 0})
                        if st["sig"] == sig:
                            st["count"] += 1
                        else:
                            st["sig"], st["count"] = sig, 1
                        if st["count"] >= loop["repeat_threshold"]:
                            st["count"] = 0
                            session.status = "error"
                            session.bus.emit("error", title="loop_guard",
                                             body=f"检测到连续重复调用 {tool_name}，已触发循环熔断")
                            conv = self_inner._convs.get(session.id)
                            if conv is not None:
                                try:
                                    conv.interrupt()
                                except Exception:  # noqa: BLE001
                                    pass
                elif name == "ObservationEvent":
                    if is_subagent and ctx:
                        timers = getattr(self_inner, "_subagent_timers", None)
                        if isinstance(timers, dict):
                            timer = timers.pop(session.id, None)
                            if timer is not None:
                                timer.cancel()
                        harness_runtime.emit_hook_event(ctx, "subagent.stop", {"tool": tool_name})
                    obs = getattr(ev, "observation", None)
                    obs_text = str(getattr(obs, "content", "") or getattr(obs, "text", "") or "") if obs is not None else ""
                    failed = bool(getattr(obs, "is_error", False)) if obs is not None else False
                    if not failed and obs_text:
                        failed = obs_text.lstrip().lower().startswith(("error", "traceback", "failed"))
                    if failed and ctx:
                        harness_runtime.emit_hook_event(ctx, "tool.post_use_failure", {
                            "tool": tool_name,
                            "error": (obs_text or str(obs))[:800],
                        })
                    if ctx:
                        # Loop Guard：按步骤记录可观察进展（工具结果 / 计划文件摘要哈希），
                        # 连续多步输出不变即判定原地打转，由 wait_loop 触发中断。
                        # 进展摘要同时纳入“动作签名 + 输出观测 + 计划文件”，只有同一动作
                        # 反复产生完全相同的观测与计划状态才视为原地打转。
                        plan_file = Path(str(ctx.get("host_workspace") or session.workspace)) / ".agent" / "harness" / "plan.json"
                        plan_snapshot = ""
                        try:
                            if plan_file.is_file():
                                plan_snapshot = plan_file.read_text(encoding="utf-8")[:3000]
                        except OSError:
                            pass
                        last_sig = str((getattr(self_inner, "_last_action_sig", {}) or {}).get(session.id) or "")
                        digest_src = f"{last_sig}|{obs_text[:4000]}|{plan_snapshot}"
                        import hashlib

                        digest = hashlib.sha1(digest_src.encode("utf-8", "ignore")).hexdigest()
                        harness_runtime.record_loop_turn(session, digest=digest)
                        # Plan/Todo Hook：计划步骤新增与完成分别触发 task.created / task.completed
                        if "update_plan" in tool_name and not failed and plan_file.is_file():
                            try:
                                plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
                                steps = plan_data.get("steps") if isinstance(plan_data, dict) else []
                                seen = getattr(self_inner, "_plan_seen", None)
                                if not isinstance(seen, dict):
                                    seen = {}
                                    self_inner._plan_seen = seen
                                prev = seen.setdefault(session.id, {})
                                for item in steps if isinstance(steps, list) else []:
                                    if not isinstance(item, dict):
                                        continue
                                    sid_step = str(item.get("id") or item.get("step") or "")
                                    status = str(item.get("status") or "pending")
                                    if sid_step and sid_step not in prev:
                                        harness_runtime.emit_hook_event(ctx, "task.created", {
                                            "id": sid_step, "title": str(item.get("step") or ""),
                                            "priority": item.get("priority"), "depends_on": item.get("depends_on") or [],
                                        })
                                    if sid_step and status == "completed" and prev.get(sid_step) != "completed":
                                        harness_runtime.emit_hook_event(ctx, "task.completed", {
                                            "id": sid_step, "title": str(item.get("step") or ""),
                                            "artifacts": item.get("artifacts") or [],
                                        })
                                    if sid_step:
                                        prev[sid_step] = status
                            except Exception:  # noqa: BLE001 - 计划解析失败不影响运行
                                pass
                super()._emit(session, ev)
                if name == "MessageEvent":
                    self_inner._report_usage(session)

            def _drain(self_inner, session):  # noqa: ANN001, N805
                super()._drain(session)
                self_inner._report_usage(session)

            def _report_usage(self_inner, session):  # noqa: ANN001, N805
                """OpenHands 把用量记在模型的累计指标里而不是消息上：每次模型调用后上报增量，收尾时再补一次。"""
                llm_obj = getattr(getattr(self_inner._convs.get(session.id), "agent", None), "llm", None)
                records = list(getattr(getattr(llm_obj, "metrics", None), "token_usages", None) or [])
                reported = self_inner._usage_reported.get(session.id, 0)
                for record in records[reported:]:
                    if record.prompt_tokens or record.completion_tokens or getattr(record, "cache_read_tokens", 0):
                        session.bus.emit(
                            "usage", model=llm.model_name(),
                            prompt_tokens=int(record.prompt_tokens), completion_tokens=int(record.completion_tokens),
                            cache_read_tokens=int(getattr(record, "cache_read_tokens", 0) or 0),
                        )
                        try:
                            from . import harness_runtime

                            # Loop Guard 的 token 预算按模型生成量（输出 token）累计；
                            # 输入侧上下文膨胀由 Condenser 压缩负责，避免长会话被重复计费误杀。
                            harness_runtime.record_loop_turn(
                                session, step=False,
                                tokens=int(record.completion_tokens or 0),
                            )
                        except Exception:  # noqa: BLE001 - 统计失败不影响用量上报
                            pass
                self_inner._usage_reported[session.id] = len(records)

            def pause(self_inner, session):  # noqa: ANN001, N805
                """取消/暂停时立即请求中断；pause() 本身放到后台线程，避免卡住收尾。"""
                conv = self_inner._convs.get(session.id)
                if conv is None:
                    return {"result": "no conversation"}
                import threading

                threading.Thread(target=conv.pause, daemon=True).start()
                session.status = "paused"
                session.bus.emit("status", body="pausing", detail="正在中断当前执行")
                return {"result": "pause requested"}

        self.settings = get_settings()
        self.acceptance_continue = "internal" if self.settings.oh_critic_enabled else "external"
        self._impl = _Impl()
        self._impl._usage_reported = {}

    def continue_with(self, session: Any, text: str) -> None:
        """验收失败后，向同一个 Conversation 追加一条用户修复指令。"""
        import threading

        from openhands.sdk.llm.message import Message, TextContent

        conv = self._impl._conversation(session)
        self._impl._join_previous(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="验收回灌：继续执行")

        def runner() -> None:
            try:
                conv.send_message(Message(role="user", content=[TextContent(text=text)]))
                conv.run()
                self._impl._drain(session)
                if session.status == "running":
                    status = str(getattr(conv.state, "execution_status", "done")).lower()
                    if "finish" in status:
                        session.status = "done"
                    elif "confirm" in status or "wait" in status:
                        session.status = "paused"
                        session.bus.emit("status", body="paused", detail="waiting for confirmation")
                    else:
                        session.status = status
                    session.bus.emit("status", body=session.status, detail="验收续跑完成")
            except Exception as exc:  # noqa: BLE001
                import traceback

                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=str(exc)[:1600])
                session.bus.emit("error", title="traceback", body=traceback.format_exc()[:2500])

        thread = threading.Thread(target=runner, daemon=True)
        session.thread = thread
        thread.start()

    def approve(self, session: Any, decision: dict[str, Any] | None = None) -> dict[str, Any]:
        """人工决断后继续执行。

        从 persistence_dir 恢复的会话里，视图会丢弃「尚无结果」的工具调用。如果直接 run()，
        SDK 执行完挂起动作后，模型看不到刚才的工具调用历史，会再次提议同一动作并再次等待确认。
        因此先同步执行挂起动作、重建视图，再交给 run() 续跑。

        「回复并继续」改成把回复作为拒绝理由退给模型：工具不执行，模型拿到回复后继续。
        """
        import threading

        from openhands.sdk.conversation.state import ConversationExecutionStatus, ConversationState

        conv = self._impl._conversation(session)  # 新进程里先从 persistence_dir 恢复会话
        kind = (decision or {}).get("decision", "approve")
        pending = ConversationState.get_unmatched_actions(conv.state.active_branch())
        if pending:
            if kind == "respond":
                conv.reject_pending_actions(str((decision or {}).get("message") or "用户回复"))
                self._impl._drain(session)
                conv.state.rebuild_view()
            else:
                conv._ensure_agent_ready()  # noqa: SLF001
                with conv._state:  # noqa: SLF001
                    conv.agent.step(conv, on_event=conv._on_event)  # noqa: SLF001
                self._impl._drain(session)
                conv.state.rebuild_view()
        if conv.state.execution_status != ConversationExecutionStatus.WAITING_FOR_CONFIRMATION:
            conv.state.transition(ConversationExecutionStatus.WAITING_FOR_CONFIRMATION, "approved, resuming")
        session.stop_flag.clear()
        session.status = "running"
        session.bus.emit("status", body="running", detail=f"人工{APPROVAL_DECISION_LABELS.get(kind, '批准')}，继续执行")

        def runner() -> None:
            try:
                conv.run()
                self._impl._drain(session)
                status = str(getattr(conv.state, "execution_status", "done")).lower()
                if "finish" in status:
                    session.status = "done"
                elif "confirm" in status or "wait" in status:
                    session.status = "paused"
                    session.bus.emit("status", body="paused", detail="waiting for confirmation")
                else:
                    session.status = status
                session.bus.emit("status", body=session.status, detail="approved run returned")
            except Exception as exc:  # noqa: BLE001
                import traceback

                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=str(exc)[:1600])
                session.bus.emit("error", title="traceback", body=traceback.format_exc()[:2500])

        thread = threading.Thread(target=runner, daemon=True)
        session.thread = thread  # arena 的 approve 不回填 thread；执行器靠它等待结束
        thread.start()
        threading.Thread(target=self._impl._watch, args=(session,), daemon=True).start()
        return {"result": "approved"}

    def reject(self, session: Any) -> dict[str, Any]:
        self._impl._conversation(session)
        return self._impl.reject(session)

    def close(self) -> None:
        for conv in getattr(self._impl, "_convs", {}).values():
            try:
                conv.close()
            except Exception:  # noqa: BLE001
                pass

    def __getattr__(self, item: str) -> Any:
        return getattr(self._impl, item)


def build_adapter(runtime: str, sandbox: Any, llm: LlmConfig, checkpoint_dsn: str | None, *, tenant_id: str = "", run_id: str = ""):
    """平台只保留 OpenHands 运行时。"""
    if runtime == "openhands":
        return PlatformOpenHandsRuntime(sandbox, llm)
    raise ValueError(f"平台只支持 openhands 运行时，收到：{runtime}")


