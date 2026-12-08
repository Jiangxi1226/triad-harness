"""Agent Arena 生态目录：所有可接入项及其状态、优先级与接入形态。

status:
- ready        可在本机 arena 直接运行，且有探针证据
- catalog      已盘点，作为 SDK/配置/控制面入口，不是独立 runtime
- external     需要外部账号、GPU、商业许可或托管服务
- partial      本地已实现，但受外部能力/平台限制
- blocked      环境或依赖缺失，暂不可运行
- experimental 接口/生态早期
- unsupported  平台限制或已弃用（官方不推荐项已从目录移出）
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _npm_root() -> Path:
    env = os.environ.get("NPM_GLOBAL_ROOT")
    if env:
        return Path(env)
    npm = shutil.which("npm")
    if npm:
        try:
            r = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, timeout=15)
            if r.returncode == 0 and r.stdout.strip():
                return Path(r.stdout.strip())
        except Exception:
            pass
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "npm" / "node_modules"
    return Path.home() / ".npm-global" / "lib" / "node_modules"


NPM_ROOT = _npm_root()


def _exists(path: Path) -> bool:
    return path.exists()


def _pi_cli() -> bool:
    return bool(shutil.which("pi")) or _exists(NPM_ROOT / "@earendil-works/pi-coding-agent")


def _omp_cli() -> bool:
    return bool(shutil.which("bun")) and _exists(NPM_ROOT / "@oh-my-pi/pi-coding-agent")


def _jamwil_cli() -> bool:
    return _exists(ROOT / "_pi_variants" / "jamwil" / "node_modules" / "@jamwil" / "pi-coding-agent")


def _oh_my_pi_home() -> bool:
    return (ROOT.parent / "derivative-arena" / "pi_home" / "npm").exists()


P = "pi"
DA = "Deep Agents"
OH = "OpenHands"
ARENA = "Arena"

CATALOG = [
    # ---------------------------------------------------------------- live runtimes
    {
        "key": "deepagents", "label": "Deep Agents", "family": DA, "kind": "runtime",
        "priority": "P0", "status": "ready", "version": "0.7.42", "offline": True,
        "description": "LangGraph 图 + 中间件 + 子代理，默认能力最全。",
        "features": ["HITL", "子代理", "检查点", "MCP 适配"],
        "docs": "https://docs.langchain.com/oss/python/deepagents/overview",
    },
    {
        "key": "openhands", "label": "OpenHands", "family": OH, "kind": "runtime",
        "priority": "P0", "status": "ready", "version": "1.64.1", "offline": True,
        "description": "事件溯源 + 原生 MCP + 工作区抽象，执行边界最完整。",
        "features": ["事件溯源", "MCP", "暂停/恢复", "审批"],
        "docs": "https://docs.openhands.dev/overview/introduction",
    },
    {
        "key": "pi", "label": "pi 1.7.0", "family": P, "kind": "runtime",
        "priority": "P0", "status": "ready" if _pi_cli() else "needs-install", "version": "1.7.0", "offline": True,
        "description": "四工具极简内核，Extensions + 原生 MCP + JSON/RPC。",
        "features": ["read/bash/edit/write", "原生 MCP", "Skills", "JSON/RPC"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "omp", "label": "oh-my-pi / omp", "family": P, "kind": "variant",
        "priority": "P1", "status": "ready" if _omp_cli() else "needs-install", "version": "19.3.0", "offline": True,
        "description": "功能增强 fork，工具增至 11 个，Bun 直跑。",
        "features": ["11 工具", "eval/glob/grep", "task/wait"],
        "docs": "https://github.com/can1357/oh-my-pi",
    },
    {
        "key": "oh_my_pi", "label": "oh-my-pi 扩展", "family": P, "kind": "variant",
        "priority": "P1", "status": "ready" if _oh_my_pi_home() else "needs-install", "version": "0.2.0", "offline": True,
        "description": "pi 扩展包：orchestrator 提示 + delegate/subagent，工具 4→10。",
        "features": ["不 fork", "编排提示", "子代理工具"],
        "docs": "https://github.com/acidsugarx/oh-my-pi",
    },
    {
        "key": "jamwil", "label": "jamwil / 隐私分支", "family": P, "kind": "variant",
        "priority": "P1", "status": "ready" if _jamwil_cli() else "needs-install", "version": "1.6.0", "offline": True,
        "description": "关闭遥测/分享/模型目录刷新的隐私加固 fork，保留四工具。",
        "features": ["隐私加固", "死代理可用", "四工具"],
        "docs": "https://github.com/jamwil/pi",
    },

    # ---------------------------------------------------------------- pi 内核与协议
    {
        "key": "pi_ai", "label": "pi-ai", "family": P, "kind": "sdk",
        "priority": "P1", "status": "ready", "version": "1.7.0", "offline": True,
        "description": "统一 30+ provider 的 LLM API，含流式、工具调用、成本跟踪；探针已用 mock provider 完成补全调用。",
        "features": ["模型抽象", "多 provider", "成本跟踪"],
        "docs": "https://www.npmjs.com/package/@earendil-works/pi-ai",
    },
    {
        "key": "pi_agent_core", "label": "pi-agent-core", "family": P, "kind": "sdk",
        "priority": "P1", "status": "ready", "version": "1.7.0", "offline": True,
        "description": "有状态 Agent 循环、工具执行、事件流，可脱离 CLI 复用；探针已验证 Agent + streamSimple。",
        "features": ["自研 harness", "事件流", "并行工具"],
        "docs": "https://www.npmjs.com/package/@earendil-works/pi-agent-core",
    },
    {
        "key": "pi_mcp", "label": "pi 原生 MCP", "family": P, "kind": "feature",
        "priority": "P0", "status": "ready" if _pi_cli() else "needs-install", "version": "1.7.0", "offline": True,
        "description": "mcp.json + builtin:mcp 暴露工具；探针已通过 corp MCP 真实调用 crm_get_customer。",
        "features": ["HTTP/stdin MCP", "Codemode", "工具发现"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_skills", "label": "Skills / AGENTS.md", "family": P, "kind": "feature",
        "priority": "P0", "status": "ready", "version": "1.7.0", "offline": True,
        "description": "目录级 SKILL.md、分层 AGENTS.md、SYSTEM.md 与 prompt templates；探针已验证技能进入系统提示并被模型读取。",
        "features": ["按需加载", "上下文控制"],
        "docs": "https://agentskills.io/specification",
    },
    {
        "key": "pi_rpc", "label": "pi RPC / JSON 模式", "family": P, "kind": "feature",
        "priority": "P1", "status": "ready", "version": "1.x", "offline": True,
        "description": "无头集成协议：JSON 一次性事件流与 RPC 控制。",
        "features": ["steer/follow-up", "abort", "结构化事件"],
        "docs": "https://crates.io/crates/pi-codes",
    },
    {
        "key": "pi_codes", "label": "pi-codes（Rust SDK）", "family": P, "kind": "sdk",
        "priority": "P2", "status": "ready", "version": "1.7.0", "offline": True,
        "description": "解析 pi JSON/RPC 协议的 Rust SDK；已在 WSL rust 1.100.1 编译，类型化事件解码 + GetState + Bash RPC 往返通过。",
        "features": ["Rust", "Tokio RPC", "类型化事件"],
        "docs": "https://crates.io/crates/pi-codes",
    },
    {
        "key": "pi_mcp_extension", "label": "pi-mcp-extension", "family": P, "kind": "variant",
        "priority": "P2", "status": "ready", "version": "1.16.8", "offline": True,
        "description": "增强 MCP 客户端扩展；探针已验证从 corp MCP 拉到并调用 crm_get_customer。",
        "features": ["多传输", "OAuth 2.1", "工具刷新"],
        "docs": "https://www.npmjs.com/package/pi-mcp-extension",
    },
    {
        "key": "herbertgao_ext", "label": "pi-extensions 聚合", "family": P, "kind": "variant",
        "priority": "P2", "status": "ready", "version": "2026.11", "offline": True,
        "description": "pi-web-access、pi-subagents、pi-cc-extensions、sol-pi、resume-from 等；探针已验证扩展可加载。",
        "features": ["扩展长尾", "Web 访问", "子代理"],
        "docs": "https://www.npmjs.com/package/@herbertgao/pi-extensions",
    },
    {
        "key": "pi_tui", "label": "pi-tui / pi-web-ui", "family": P, "kind": "ui",
        "priority": "P2", "status": "ready", "version": "1.7.0 / 0.75.3", "offline": True,
        "description": "终端差分渲染 UI 与 Web 聊天组件；探针已验证文本渲染与 Vite 构建产物。",
        "features": ["终端 UI", "Web 组件"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_mom", "label": "pi-mom（Slack）", "family": P, "kind": "app",
        "priority": "P3", "status": "external", "version": "1.x", "offline": False,
        "description": "把消息委托给 pi 的 Slack 机器人，需要 Slack 工作区。",
        "features": ["Slack", "消息入口"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_pods", "label": "pi-pods（GPU/vLLM）", "family": P, "kind": "app",
        "priority": "P3", "status": "external", "version": "1.x", "offline": False,
        "description": "管理 GPU pod 上的 vLLM 部署，需要 GPU 资源。",
        "features": ["vLLM", "GPU 管理"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_share_hf", "label": "pi-share-hf", "family": P, "kind": "app",
        "priority": "P3", "status": "external", "version": "1.x", "offline": False,
        "description": "把脱敏会话轨迹发布到 Hugging Face，需账号与合规审查。",
        "features": ["会话数据", "评测/训练"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "openclaw", "label": "OpenClaw", "family": P, "kind": "app",
        "priority": "P3", "status": "external", "version": "下游产品", "offline": False,
        "description": "基于 pi 组件的个人 agent 产品，体量与 onboarding 成本高。",
        "features": ["多通道", "下游产品"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "minimax_code", "label": "MiniMax Code", "family": P, "kind": "app",
        "priority": "P3", "status": "external", "version": "商业", "offline": False,
        "description": "基于 pi 组件构建的编码产品，非开源集成目标。",
        "features": ["商业产品"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_agent_rust", "label": "pi_agent_rust", "family": P, "kind": "port",
        "priority": "P3", "status": "ready", "version": "0.8.0", "offline": True,
        "description": "Rust 语言移植；WSL rust 1.100.1 编译 0.8.0 并用本地 mock 完成 headless 任务。0.9.0 在该工具链下因 ftui 需要 nightly 特性、jaq-core 类型不匹配而无法编译。",
        "features": ["Rust 运行时"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "pi_durable", "label": "Pi Durable", "family": P, "kind": "port",
        "priority": "P3", "status": "ready", "version": "1.6.0", "offline": True,
        "description": "实验性持久化 harness；探针已用 MemoryStorage 完成 submit/wait/commit 闭环。",
        "features": ["durable 执行"],
        "docs": "https://github.com/earendil-works/pi",
    },

    # ---------------------------------------------------------------- Deep Agents
    {
        "key": "deepagentsjs", "label": "deepagentsjs", "family": DA, "kind": "runtime",
        "priority": "P2", "status": "ready", "version": "1.17.1", "offline": True,
        "description": "官方 TypeScript 移植，Node 侧同构能力；探针已用 ChatOpenAI 完成一次 Deep Agent 调用。",
        "features": ["Node", "45 个 npm 包"],
        "docs": "https://github.com/langchain-ai/deepagentsjs",
    },
    {
        "key": "dcode", "label": "Deep Agents Code（dcode）", "family": DA, "kind": "cli",
        "priority": "P3", "status": "ready", "version": "0.1.88", "offline": True,
        "description": "官方终端 agent；探针已验证 CLI/doctor 与 headless 任务（关闭 Responses API 走 chat completions）。",
        "features": ["CLI", "headless", "skills"],
        "docs": "https://docs.langchain.com/build-overview",
    },
    {
        "key": "managed_deep_agents", "label": "Managed Deep Agents", "family": DA, "kind": "platform",
        "priority": "P3", "status": "external", "version": "LangSmith", "offline": False,
        "description": "LangSmith 托管 harness：调度、子代理、虚拟文件系统、长期记忆。",
        "features": ["托管", "调度", "长期记忆"],
        "docs": "https://docs.langchain.com/langsmith/python/managed-deep-agents-overview.md",
    },
    {
        "key": "langsmith_deployment", "label": "LangSmith Deployment", "family": DA, "kind": "platform",
        "priority": "P3", "status": "external", "version": "原 LangGraph Platform", "offline": False,
        "description": "LangGraph Server/Studio/CLI/SDK；Cloud、BYOC、Self-Hosted。",
        "features": ["部署", "流式", "HITL"],
        "docs": "https://docs.langchain.com/langgraph-platform",
    },
    {
        "key": "langgraph_studio", "label": "LangGraph Studio", "family": DA, "kind": "control",
        "priority": "P2", "status": "ready", "version": "langgraph-cli 0.4.44", "offline": True,
        "description": "图可视化、线程/助手管理、时间旅行调试；探针已启动 dev server 并跑通 /runs/wait。",
        "features": ["调试", "时间旅行"],
        "docs": "https://docs.langchain.com/langgraph-platform/langgraph-studio",
    },
    {
        "key": "agent_inbox", "label": "Agent Inbox", "family": DA, "kind": "control",
        "priority": "P2", "status": "ready", "version": "内置 /inbox", "offline": True,
        "description": "Arena 内置 HITL 收件箱：列出 interrupted/paused 会话并批准/拒绝，等价 Accept/Ignore。",
        "features": ["HITL", "人工介入"],
        "docs": "https://deepwiki.com/langchain-ai/agent-inbox-langgraph-example/2.1-component-relationships",
    },
    {
        "key": "langchain_integrations", "label": "LangChain integrations / MCP adapter", "family": DA, "kind": "sdk",
        "priority": "P1", "status": "ready", "version": "mcp-adapters 0.3.2", "offline": True,
        "description": "模型、工具、向量库与 MCP 适配器；探针已用 MultiServerMCPClient 调用 corp MCP 工具。",
        "features": ["工具接入", "MCP 适配"],
        "docs": "https://docs.langchain.com/build-overview",
    },
    {
        "key": "deepagents_ui", "label": "deepagents-ui", "family": DA, "kind": "ui",
        "priority": "P3", "status": "external", "version": "示例", "offline": False,
        "description": "Next.js 前端，需要 LangGraph deployment；本地以 LangGraph Studio + Arena 控制台替代。",
        "features": ["Web UI"],
        "docs": "https://docs.langchain.com/build-overview",
    },
    {
        "key": "deepagents_quickstarts", "label": "deepagents-quickstarts", "family": DA, "kind": "docs",
        "priority": "P3", "status": "ready", "version": "示例集", "offline": True,
        "description": "Notebook 与快速上手示例；探针已用 create_deep_agent 跑通 mock 任务。",
        "features": ["示例"],
        "docs": "https://docs.langchain.com/oss/python/deepagents/overview",
    },

    # ---------------------------------------------------------------- OpenHands
    {
        "key": "agent_canvas", "label": "OpenHands Agent Canvas", "family": OH, "kind": "control",
        "priority": "P2", "status": "ready", "version": "1.46.0", "offline": True,
        "description": "自托管控制中心，ACP 统一驱动 OpenHands、Claude Code、Codex、Gemini、Pi、OpenCode；Demo 已通过（主界面/settings/automation health）。",
        "features": ["ACP", "UI", "Automation"],
        "docs": "https://www.npmjs.com/package/@openhands/agent-canvas",
    },
    {
        "key": "openhands_cloud", "label": "OpenHands Cloud", "family": OH, "kind": "platform",
        "priority": "P3", "status": "external", "version": "SaaS", "offline": False,
        "description": "托管 SaaS：GitHub issue/PR、语音/移动端、并行 agent。",
        "features": ["托管", "GitHub"],
        "docs": "https://docs.openhands.dev/overview/introduction",
    },
    {
        "key": "openhands_enterprise", "label": "OpenHands Enterprise", "family": OH, "kind": "platform",
        "priority": "P3", "status": "external", "version": "0.x", "offline": False,
        "description": "自托管企业版：Enterprise Server、Runtime API、Automation、Skills Marketplace。",
        "features": ["企业权限", "Helm", "持久记忆"],
        "docs": "https://docs.openhands.dev/enterprise/release-notes/0.36.0",
    },
    {
        "key": "runtime_api", "label": "OpenHands Runtime API", "family": OH, "kind": "infra",
        "priority": "P2", "status": "ready", "version": "服务", "offline": True,
        "description": "Docker/K8s 沙箱运行时；探针已通过 WSL Docker 在 --network none 容器内完成隔离执行。",
        "features": ["隔离", "Docker/K8s"],
        "docs": "https://docs.openhands.dev/sdk/guides/agent-server/overview",
    },
    {
        "key": "automation", "label": "OpenHands Automation", "family": OH, "kind": "infra",
        "priority": "P2", "status": "partial", "version": "本地 webhook", "offline": True,
        "description": "Slack/GitHub/Linear 触发；已实现本地 webhook 与 GitHub issue/Slack event 解析，真实应用需外部账号。",
        "features": ["工作流", "Webhook"],
        "docs": "https://docs.openhands.dev/overview/introduction",
    },
    {
        "key": "agent_server", "label": "OpenHands Agent Server", "family": OH, "kind": "service",
        "priority": "P2", "status": "ready", "version": "1.64.1", "offline": True,
        "description": "类型化 OpenAPI、MCP 设置 CRUD、插件 API；探针已启动本地服务并读取 159 条路径。",
        "features": ["OpenAPI", "MCP 设置"],
        "docs": "https://docs.openhands.dev/sdk/guides/agent-server/overview",
    },
    {
        "key": "skills_marketplace", "label": "Skills Marketplace / plugins", "family": OH, "kind": "feature",
        "priority": "P2", "status": "ready", "version": "本地 skills", "offline": True,
        "description": "microagent 已改名 skills；探针已创建 .openhands/skills 并验证加载/触发。",
        "features": ["Skills", "插件"],
        "docs": "https://docs.openhands.dev/enterprise/release-notes/0.36.0",
    },
    {
        "key": "benchmarks", "label": "OpenHands Benchmarks", "family": OH, "kind": "eval",
        "priority": "P3", "status": "partial", "version": "本地 mini-bench", "offline": False,
        "description": "已用 Arena 场景对 Deep Agents/OpenHands 跑 4 项小规模评测；完整 SWE-bench 需 Docker 与数据集。",
        "features": ["评测", "SWE-bench"],
        "docs": "https://github.com/OpenHands/benchmarks",
    },
    {
        "key": "lm32b", "label": "OpenHands LM 32B", "family": OH, "kind": "model",
        "priority": "P3", "status": "external", "version": "32B", "offline": False,
        "description": "Qwen Coder 2.5 32B 微调，SWE-bench Verified 37.2%，需约 24GB 显存。",
        "features": ["本地模型", "128K"],
        "docs": "https://openhands.dev/blog/introducing-openhands-lm-32b-a-strong-open-coding-agent-model",
    },

    # ---------------------------------------------------------------- Arena / cross-cutting
    {
        "key": "real_model", "label": "真实模型模式", "family": ARENA, "kind": "environment",
        "priority": "P1", "status": "external", "version": "OpenAI/Anthropic 兼容", "offline": False,
        "description": "把 Mock 换成真实端点，保留同一任务与事件流；需要外部 API Key。",
        "features": ["DeepSeek/OpenAI", "预算控制"],
        "docs": "https://github.com/earendil-works/pi",
    },
    {
        "key": "audit_export", "label": "审计与事件导出", "family": ARENA, "kind": "feature",
        "priority": "P1", "status": "ready", "version": "内置", "offline": True,
        "description": "会话事件、状态与产物可导出 JSON，用于复核。",
        "features": ["事件导出", "审计"],
        "docs": "",
    },
    {
        "key": "metrics_compare", "label": "三路指标对比", "family": ARENA, "kind": "feature",
        "priority": "P0", "status": "ready", "version": "内置", "offline": True,
        "description": "按 runtime 汇总事件、工具调用、产物与用时。",
        "features": ["对比表", "指标"],
        "docs": "",
    },
    {
        "key": "env_container", "label": "容器 / compose / K8s / CI", "family": ARENA, "kind": "environment",
        "priority": "P0", "status": "ready", "version": "已有", "offline": True,
        "description": "同一套 arena 可在容器、离线 compose、kind 与 GitHub Actions 复跑。",
        "features": ["容器", "CI", "K8s"],
        "docs": "",
    },
]


PRIMARY_KEYS = {"deepagents", "openhands", "pi"}


def catalog_payload() -> dict:
    live = [
        item for item in CATALOG
        if item["status"] == "ready" and item["kind"] in {"runtime", "variant"}
    ]
    primary = [item for item in CATALOG if item["key"] in PRIMARY_KEYS]
    pi_variants = [
        item for item in CATALOG
        if item["family"] == P and item["key"] in {"pi", "omp", "oh_my_pi", "jamwil"}
    ]
    return {
        "primary": primary,
        "variants": {"pi": pi_variants},
        "live": live,
        "catalog": CATALOG,
        "families": [P, DA, OH, ARENA],
        "counts": {
            "total": len(CATALOG),
            "live": len(primary),
            "ready": sum(1 for item in CATALOG if item["status"] == "ready"),
            "partial": sum(1 for item in CATALOG if item["status"] == "partial"),
            "blocked": sum(1 for item in CATALOG if item["status"] == "blocked"),
            "external": sum(1 for item in CATALOG if item["status"] == "external"),
        },
    }
