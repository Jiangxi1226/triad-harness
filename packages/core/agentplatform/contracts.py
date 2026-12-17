"""事件与接口契约：前后端与运行时的单一来源。

``packages/contracts`` 下的 JSON Schema 与 TypeScript 类型都由这里导出。
"""

from __future__ import annotations

from enum import Enum
from typing import Any

EVENT_VERSION = 1

EVENT_KINDS: tuple[str, ...] = (
    "status",      # 运行状态变化：queued / running / waiting_approval / paused / done / error ...
    "message",     # agent 或用户的自然语言消息
    "tool_call",   # 发起工具调用
    "tool_result", # 工具返回
    "plan",        # todo / 计划更新
    "interrupt",   # 运行时中断，等待人工确认
    "error",       # 错误与异常堆栈
    "subagent",    # 委派子智能体
    "condense",    # 上下文压缩
    "usage",       # token 用量（平台扩展）
    "approval",    # 审批记录变化（平台扩展）
    "artifact",    # 产物归档（平台扩展）
    "reasoning",   # 模型真实思考过程（平台扩展）
    "stage",       # 阶段性反馈/计划说明（平台扩展）
    "citation",    # 联网搜索参考来源（平台扩展）
    "ask",         # AI 结构化追问：单选/多选，等待用户选择（平台扩展）
    "acceptance",  # 产物验收（平台扩展）
    # 流式事件契约（平台扩展，放末尾保持既有顺序兼容）
    "text_delta",    # 正文增量（SSE 层可聚合节流）
    "thinking_delta",  # 思考增量（SSE 层可聚合节流）
    "tool_status",   # 工具执行状态变更（pending/running/done/error）
    "progress",      # 长任务进度（0-100 或阶段说明）
    "final",         # 运行收尾事件（含最终状态与摘要）
)

TERMINAL_RUN_STATUSES = frozenset({"done", "error", "rejected", "cancelled", "expired", "needs_fix"})
ACTIVE_RUN_STATUSES = frozenset({"queued", "running", "waiting_approval", "paused"})


class RunStatus(str, Enum):
    queued = "queued"
    running = "running"
    waiting_approval = "waiting_approval"
    paused = "paused"
    done = "done"
    needs_fix = "needs_fix"
    error = "error"
    rejected = "rejected"
    cancelled = "cancelled"
    expired = "expired"


class ApprovalStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    expired = "expired"
    cancelled = "cancelled"


class Role(str, Enum):
    admin = "admin"
    approver = "approver"
    member = "member"
    viewer = "viewer"


class ErrorCode(str, Enum):
    unauthorized = "unauthorized"
    forbidden = "forbidden"
    not_found = "not_found"
    conflict = "conflict"
    validation = "validation_error"
    budget_exceeded = "budget_exceeded"
    sandbox_unavailable = "sandbox_unavailable"
    upstream = "upstream_error"
    internal = "internal_error"


RUNTIMES: tuple[str, ...] = ("openhands",)
"""产品只保留 OpenHands 一个运行时（历史适配器代码保留但不再对外暴露）。"""

SANDBOX_MODES: tuple[str, ...] = ("read-only", "workspace-write", "danger-full-access")
"""Linux 命令沙箱档位：danger-full-access 不做命令包装。"""

APPROVAL_POLICIES: tuple[str, ...] = ("untrusted", "on-request", "never")
"""审批策略：untrusted 所有变更与命令都要确认；on-request 只在审批场景确认；never 从不确认。"""

LOCAL_ONLY_RUNTIMES: tuple[str, ...] = ("openhands",)
"""只能在本机沙箱运行的运行时：OpenHands 的工具直接操作宿主机工作区，无法路由进容器。"""


def runtimes_for(sandbox_backend: str) -> list[str]:
    """某一沙箱档位对外开放的运行时。"""
    if sandbox_backend == "local":
        return list(RUNTIMES)
    return [name for name in RUNTIMES if name not in LOCAL_ONLY_RUNTIMES]


APPROVAL_DECISIONS: tuple[str, ...] = ("approve", "edit", "reject", "respond")
"""人工介入的四种决断：批准（照原样执行）、修改后执行、拒绝（运行结束）、回复并继续（不执行，把回复交给 Agent）。"""

APPROVAL_DECISION_LABELS: dict[str, str] = {
    "approve": "批准",
    "edit": "修改后执行",
    "reject": "拒绝",
    "respond": "回复并继续",
}

RUNTIME_DECISIONS: dict[str, tuple[str, ...]] = {
    "openhands": ("approve", "reject", "respond"),
}
"""平台只保留 OpenHands 运行时，它不能改写待确认的工具参数。"""


def describe_action(name: str, args: Any) -> str:
    """把一次工具调用说成一句话，用作审批标题与通知主题。"""
    args = args if isinstance(args, dict) else {}
    path = str(args.get("file_path") or args.get("path") or "").strip()
    command = str(args.get("command") or "")
    if name in ("write_file", "create_file"):
        return f"写入文件 {path}".strip()
    if name in ("edit_file", "str_replace_editor"):
        return f"修改文件 {path}".strip()
    if name in ("execute", "shell", "bash", "execute_bash"):
        first_line = command.strip().splitlines()[0] if command.strip() else ""
        return f"执行命令 {first_line[:80]}".strip()
    if name == "file_editor":
        verb = {"create": "新建文件", "edit": "修改文件", "view": "查看文件", "str_replace": "修改文件"}.get(str(args.get("command")), "操作文件")
        return f"{verb} {path}".strip()
    if name == "task":
        return f"委派子任务：{str(args.get('description') or '')[:80]}".rstrip("：")
    if name in ("ls", "glob", "grep", "find", "read_file", "list_files", "view"):
        return f"读取工作区（{name}）"
    if name in ("think", "finish", "message"):
        return f"Agent 请求确认：{name}"
    return f"调用工具 {name}"


SCENARIOS: dict[str, dict[str, Any]] = {
    "main": {
        "title": "通用任务", "seed": None, "flows": ["artifact"],
        "prompt": "在工作区创建 hello.py（greet(name) 返回「你好，<name>」）和 tests/test_hello.py，运行测试确认通过后说明结果。",
    },
    "approval": {
        "title": "敏感操作先确认", "seed": None, "flows": ["approval_approve", "approval_reject"],
        "prompt": "创建 notes.md，写三行周报写作要点。写入文件前会先征求我的确认。",
    },
    "office_budget": {
        "title": "预算偏差分析", "seed": "budget", "flows": ["office"],
        "prompt": "分析工作区里 budget.xlsx 的预算与实际支出，生成《预算偏差分析.xlsx》（逐项列出预算、实际、差额、偏差率）和一页纸的《预算偏差分析.docx》结论。",
    },
    "office_clean": {
        "title": "销售数据清洗", "seed": "sales", "flows": ["office"],
        "prompt": "清洗工作区里 sales_dirty.xlsx 的销售数据：去重、补全缺失值、统一日期与金额格式，输出《清洗后销售数据.xlsx》和一份数据质量报告。",
    },
    "office_pptx": {
        "title": "预算汇报演示", "seed": "budget", "flows": ["office"],
        "prompt": "根据工作区里 budget.xlsx 的数据制作《预算汇报.pptx》，不超过 8 页，每页带备注，含一张图表。",
    },
    "office_folder": {
        "title": "文件整理归档", "seed": "folder", "flows": ["office"],
        "prompt": "把「待整理文件」目录里的文件按类型归入子目录并统一命名，不要删除任何文件，最后生成 index.csv 索引。",
    },
    "office_docs": {
        "title": "文档生成与校验", "seed": None, "flows": ["office", "artifact"],
        "prompt": "按任务要求读取工作区附件，生成 Word/Excel/PPT 产物，并用办公校验工具核对结构与页数。",
    },
    "tools_probe": {"title": "企业工具（CRM 查询）", "seed": None, "flows": ["tools"], "prompt": "调用 CRM 工具查询客户 C001 的信息并汇总。"},
    "chat": {"title": "多轮对话", "seed": None, "flows": ["chat"], "prompt": "你好"},
    "clarify": {"title": "需求确认（单选/多选）", "seed": None, "flows": ["chat"], "prompt": "帮我弄一下"},
}

SCENARIO_PROMPT_FALLBACK = "请按场景要求完成任务"

SANDBOX_LABELS: dict[str, str] = {
    "local": "本机目录（无隔离，仅开发用）",
    "docker": "每会话一个容器（资源配额，默认断网）",
}


def error_body(code: str, message: str, *, request_id: str | None = None, details: Any = None) -> dict[str, Any]:
    """统一错误格式。"""
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if request_id:
        body["error"]["request_id"] = request_id
    if details is not None:
        body["error"]["details"] = details
    return body


def event_envelope(seq: int, kind: str, ts: float, **fields: Any) -> dict[str, Any]:
    return {"seq": seq, "kind": kind, "ts": ts, "agent": fields.pop("agent", "main"),
            "title": fields.pop("title", ""), "body": fields.pop("body", ""), "data": fields or {}}


EVENT_JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://agent-platform.local/schemas/event.json",
    "title": "RunEvent",
    "type": "object",
    "required": ["seq", "kind", "ts", "agent", "title", "body", "data"],
    "properties": {
        "seq": {"type": "integer", "minimum": 1, "description": "运行内单调递增序号"},
        "kind": {"type": "string", "enum": list(EVENT_KINDS)},
        "ts": {"type": "number", "description": "Unix 时间戳（秒）"},
        "agent": {"type": "string"},
        "title": {"type": "string"},
        "body": {"type": "string"},
        "data": {"type": "object"},
    },
    "additionalProperties": False,
}
