"""OpenHands 模板任务的工具级守卫。

默认工具是 Tool spec，由 SDK 在会话初始化时调用对应工具类的 create()。
这里注册两个同名能力的受控工具：terminal 与 file_editor。命中 python-docx
写 docx 时直接返回错误观察结果，不执行命令；fill-template 仍然放行。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openhands.sdk import Tool
from openhands.sdk.tool import ToolExecutor, register_tool
from openhands.tools.file_editor.definition import (
    FileEditorAction,
    FileEditorObservation,
    FileEditorTool,
)
from openhands.tools.file_editor.impl import FileEditorExecutor
from openhands.tools.terminal.definition import (
    TerminalAction,
    TerminalObservation,
    TerminalTool,
)
from openhands.tools.terminal.impl import TerminalExecutor

from agentplatform.docx_guard import docx_file_violation, docx_write_violation

_REGISTERED = False
# 这些命令会改写或复核 docx；执行后立即做一次质量快照，把 critic 的反馈
# 绑定到每一次成稿动作，而不是只在 finish 时检查一次。
_QUALITY_COMMAND = re.compile(
    r"fill-template|word_tool\.py[\"']?\s+validate|office_verify_docx|acceptance_check",
    re.IGNORECASE,
)


class _GuardedTerminalExecutor(ToolExecutor):
    def __init__(self, inner: TerminalExecutor, workspace: str, profile: str = "audit_sheet") -> None:
        self.inner = inner
        self.workspace = Path(workspace)
        self.profile = profile
        self._last_digest: str | None = None

    def __call__(self, action: TerminalAction, conversation: Any = None) -> TerminalObservation:
        reason = docx_write_violation(action.command, self.workspace) if self.profile else None
        if reason:
            return TerminalObservation.from_text(
                reason, is_error=True, command=action.command, exit_code=None,
            )
        result = self.inner(action, conversation)
        if _QUALITY_COMMAND.search(action.command):
            try:
                from .acceptance import progress_check

                report = progress_check(self.workspace, profile=self.profile)
                digest = report.get("digest")
                if digest and digest == self._last_digest:
                    return result
                self._last_digest = digest
                if report.get("feedback"):
                    from openhands.sdk.llm import TextContent

                    return result.model_copy(update={
                        "content": [*result.content, TextContent(text=report["feedback"])],
                    })
            except Exception:  # noqa: BLE001 - 质量快照失败不影响命令结果
                pass
        return result

    def close(self) -> None:
        self.inner.close()

    def interrupt(self) -> None:
        self.inner.interrupt()

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


class _GuardedFileEditorExecutor(ToolExecutor):
    def __init__(self, inner: FileEditorExecutor, profile: str = "audit_sheet") -> None:
        self.inner = inner
        self.profile = profile

    def __call__(self, action: FileEditorAction, conversation: Any = None) -> FileEditorObservation:
        reason = docx_file_violation(
            "file_editor", {"command": action.command, "path": action.path},
        ) if self.profile else None
        if reason:
            return FileEditorObservation.from_text(
                text=reason, command=action.command, is_error=True,
            )
        return self.inner(action, conversation)

    def close(self) -> None:
        self.inner.close()

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


def infer_file_editor_command(arguments: dict[str, Any]) -> dict[str, Any]:
    """模型经常省略必填的 command；按传入字段补全，避免整轮文件写入失败。"""
    args = dict(arguments)
    if not args.get("command"):
        if args.get("old_str") is not None or args.get("new_str") is not None:
            args["command"] = "str_replace"
        elif args.get("file_text") is not None:
            args["command"] = "create"
        elif args.get("insert_line") is not None:
            args["command"] = "insert"
        else:
            args["command"] = "view"
    return args


class GuardedTerminalTool(TerminalTool):
    """在 TerminalTool 外层加 docx 写入守卫。"""

    @classmethod
    def create(cls, conv_state: Any, **params: Any):  # noqa: ANN401
        # profile 只用于质量快照，不是 TerminalTool 的原生参数。
        profile = str(params.pop("profile", "audit_sheet"))
        tools = super().create(conv_state, **params)
        workspace = str(conv_state.workspace.working_dir)
        return [tool.set_executor(_GuardedTerminalExecutor(tool.executor, workspace, profile))
                for tool in tools]


class GuardedFileEditorTool(FileEditorTool):
    """在 FileEditorTool 外层加 docx 写入守卫。"""

    @classmethod
    def create(cls, conv_state: Any, **params: Any):  # noqa: ANN401
        profile = str(params.pop("profile", "audit_sheet"))
        tools = super().create(conv_state)
        return [tool.set_executor(_GuardedFileEditorExecutor(tool.executor, profile)) for tool in tools]

    def action_from_arguments(self, arguments: dict[str, Any]):  # noqa: ANN201
        return super().action_from_arguments(infer_file_editor_command(arguments))


def ensure_registered() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    register_tool("GuardedTerminalTool", GuardedTerminalTool)
    register_tool("GuardedFileEditorTool", GuardedFileEditorTool)
    _REGISTERED = True


def guarded_tool_specs(base_specs: list[Tool], profile: str = "audit_sheet") -> list[Tool]:
    """保留框架原生工具清单，只把 terminal/file_editor 换成带守卫的版本。

    task_tracker、子代理工具组等保持原样，避免为了守卫而收窄模型可用的能力。
    """
    ensure_registered()
    mapping = {"terminal": "GuardedTerminalTool", "file_editor": "GuardedFileEditorTool"}
    return [
        Tool(name=mapping.get(spec.name, spec.name),
             params={**(spec.params or {}), **({"profile": profile} if spec.name == "terminal" else {})})
        for spec in base_specs
    ]
