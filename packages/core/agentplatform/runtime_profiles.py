"""OpenHands 运行时的调研口径。

平台已收敛为 OpenHands 单运行时；这里记录其原生能力与平台补充能力，供控制台展示。
"""

from __future__ import annotations

from typing import Any

REPORT_REF = ""

RUNTIME_PROFILES: dict[str, dict[str, Any]] = {
    "openhands": {
        "label": "OpenHands 1.64.1",
        "positioning": "生产级 agent 基础设施",
        "orchestration": "Conversation 驱动 + 不可变事件流",
        "state_recovery": {
            "native": "事件溯源 + persistence_dir",
            "platform": "平台按会话保存 persistence_dir，并从事件流恢复",
        },
        "model_support": "100+ 模型（LiteLLM），含本地模型",
        "extension": "Tool / MCP / TaskToolSet / Skills / 确认策略",
        "mcp": {"native": True, "platform": "原生 HTTP MCP，直接挂载网关"},
        "sandbox": ["local", "docker"],
        "sandbox_note": "docker 后端下 OpenHands 的 terminal/file_editor 经容器工具代理执行（一次性容器、默认断网），会话工作区与容器 /workspace 同源挂载",
        "service_layer": "需自建 API，事件模型可直接外露",
        "costs": ["依赖重（browser-use / Playwright / LiteLLM）", "单步开销高"],
        "fault_behavior": {
            "tool_error": "显式 AgentErrorEvent",
            "llm_5xx_429": "适配层 num_retries=0 时直接失败",
        },
        "evidence": {
            "input_tokens_6_files": 29116,
            "latency_seconds": {
                "基础任务": 9.95, "Memory": 3.34, "人工审批": 7.27, "跨实例续跑": 3.29,
                "办公清洗": 3.70, "文件整理": 3.40, "预算分析": 3.60,
            },
            "workspace_isolation": "本地后端无隔离",
            "tool_call_result_pairing": "100% 配对",
        },
        "harness_capabilities": {
            "checkpoint": "native（事件溯源 + persistence_dir）",
            "mcp_tools": "native（HTTP MCP）",
            "approval": "native（AlwaysConfirm / 未匹配动作）",
            "sandbox": "local（bwrap）/ docker（容器内工具代理，平台提供）",
        },
    },
}

# 平台统一补上的能力：它们不属于框架的“原生能力”，展示时单独标注
PLATFORM_ADDITIONS = [
    "统一事件流与审计",
    "统一会话/运行/产物/审批控制面",
    "影子 git 检查点、diff、restore",
    "harness_* 工具（经 MCP 网关）",
    "路径校验、命令黑名单与运行级工具令牌",
]


def runtime_profiles() -> dict[str, Any]:
    from .contracts import RUNTIMES

    return {
        "report": REPORT_REF,
        "platform_additions": PLATFORM_ADDITIONS,
        "runtimes": {key: value for key, value in RUNTIME_PROFILES.items() if key in RUNTIMES},
    }
