"""OpenHands 原生工具的沙箱策略守卫与 Docker 容器代理。

- local 沙箱：在原有工具执行器外层校验只读/网络/路径策略，并应用 timeout_s / max_output_kb。
- docker 沙箱：terminal 与 file_editor 的读写操作经 ContainerSandbox（stdio sandbox_agent）
  代理到一次性加固容器内执行，宿主机与容器共享同一个绑定挂载工作区。
- 模板任务（profile 非空）继续叠加 docx 写入守卫与质量快照。
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from openhands.sdk import Tool
from openhands.sdk.tool import ToolExecutor, register_tool
from openhands.tools.file_editor.definition import FileEditorAction, FileEditorObservation
from openhands.tools.file_editor.impl import FileEditorExecutor
from openhands.sdk.tool import ToolDefinition
from openhands.tools.task.definition import TaskAction, TaskObservation
from openhands.tools.terminal.definition import TerminalAction, TerminalObservation
from openhands.tools.terminal.impl import TerminalExecutor

from agentplatform.docx_guard import docx_file_violation, docx_write_violation
from agentplatform.sandbox_policy import (
    normalize_workspace_path,
    sandbox_command_denial,
    sandbox_file_editor_denial,
)

from .oh_docx_guard import GuardedFileEditorTool, GuardedTerminalTool

_REGISTERED = False
_RUNTIME: dict[str, Any] = {}
_RUNTIME_LOCK = threading.Lock()
_QUALITY_COMMAND = re.compile(
    r"fill-template|word_tool\.py[\"']?\s+validate|office_verify_docx|acceptance_check",
    re.IGNORECASE,
)


def bind_runtime(workspace: str | Path, sandbox: Any) -> None:
    """按工作区绑定当前运行的沙箱对象（docker 后端用于容器代理）。"""
    with _RUNTIME_LOCK:
        _RUNTIME[str(Path(workspace).resolve())] = sandbox


def unbind_runtime(workspace: str | Path) -> None:
    with _RUNTIME_LOCK:
        _RUNTIME.pop(str(Path(workspace).resolve()), None)


def _lookup_sandbox(workspace: str | Path) -> Any:
    with _RUNTIME_LOCK:
        return _RUNTIME.get(str(Path(workspace).resolve()))


def _truncate(text: str, max_output_kb: int) -> str:
    limit = int(max_output_kb or 0) * 1024
    if limit <= 0 or len(text.encode("utf-8", errors="replace")) <= limit:
        return text
    clipped = text.encode("utf-8", errors="replace")[:limit].decode("utf-8", errors="replace")
    return clipped + f"\n... [输出已截断，超过 max_output_kb={int(max_output_kb)} KB]"


def _is_container(sandbox: Any) -> bool:
    return sandbox is not None and all(
        hasattr(sandbox, attr) for attr in ("exec", "read_file", "write_file")
    )


class _ProxyTerminalExecutor(ToolExecutor):
    def __init__(
        self,
        inner: TerminalExecutor,
        workspace: str,
        profile: str,
        sandbox: Any,
        policy: dict[str, Any],
    ) -> None:
        self.inner = inner
        self.workspace = Path(workspace)
        self.profile = profile
        self.sandbox = sandbox
        self.policy = dict(policy or {})
        self._last_digest: str | None = None

    def _quality_feedback(self, command: str) -> str | None:
        if not self.profile or not _QUALITY_COMMAND.search(command):
            return None
        try:
            from .acceptance import progress_check

            report = progress_check(self.workspace, profile=self.profile)
            digest = report.get("digest")
            if digest and digest == self._last_digest:
                return None
            self._last_digest = digest
            return report.get("feedback") or None
        except Exception:  # noqa: BLE001 - 质量快照失败不影响命令结果
            return None

    def __call__(self, action: TerminalAction, conversation: Any = None) -> TerminalObservation:
        reason = sandbox_command_denial(action.command, self.policy)
        if reason:
            return TerminalObservation.from_text(
                reason, is_error=True, command=action.command, exit_code=None,
            )
        if self.profile:
            docx_reason = docx_write_violation(action.command, self.workspace)
            if docx_reason:
                return TerminalObservation.from_text(
                    docx_reason, is_error=True, command=action.command, exit_code=None,
                )
        timeout_s = float(self.policy.get("timeout_s") or 300)
        max_kb = int(self.policy.get("max_output_kb") or 64)
        container = self.sandbox if _is_container(self.sandbox) else None
        if container is not None:
            result = container.exec(["bash", "-lc", action.command], cwd=".", timeout=timeout_s)
            text = str(result.get("stdout") or "")
            stderr = str(result.get("stderr") or "")
            if stderr:
                text = (text + "\n" + stderr) if text else stderr
            timed_out = bool(result.get("timed_out"))
            if timed_out:
                text = (text + f"\n[命令超时：超过 {timeout_s:g}s 已终止]").strip()
            text = _truncate(text, max_kb)
            rc = result.get("returncode")
            obs = TerminalObservation.from_text(
                text, is_error=bool(timed_out) or (rc not in (0, None)),
                command=action.command, exit_code=rc, timeout=timed_out,
            )
        else:
            try:
                action = action.model_copy(update={
                    "timeout": min(float(action.timeout or timeout_s), timeout_s),
                })
            except Exception:  # noqa: BLE001 - timeout 字段兼容旧版 SDK
                pass
            obs = self.inner(action, conversation)
            joined = "\n".join(getattr(item, "text", str(item)) for item in (obs.content or []))
            truncated = _truncate(joined, max_kb)
            if truncated != joined:
                from openhands.sdk.llm import TextContent

                obs = obs.model_copy(update={"content": [TextContent(text=truncated)]})
        feedback = self._quality_feedback(action.command)
        if feedback:
            from openhands.sdk.llm import TextContent

            obs = obs.model_copy(update={"content": [*obs.content, TextContent(text=feedback)]})
        return obs

    def close(self) -> None:
        self.inner.close()

    def interrupt(self) -> None:
        self.inner.interrupt()

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


class _ProxyFileEditorExecutor(ToolExecutor):
    def __init__(
        self,
        inner: FileEditorExecutor,
        workspace: str,
        profile: str,
        sandbox: Any,
        policy: dict[str, Any],
    ) -> None:
        self.inner = inner
        self.workspace = Path(workspace)
        self.profile = profile
        self.sandbox = sandbox
        self.policy = dict(policy or {})
        self._history: dict[str, list[bytes]] = {}

    def _deny(self, action: FileEditorAction, reason: str) -> FileEditorObservation:
        return FileEditorObservation.from_text(
            text=reason, command=action.command, path=action.path, is_error=True,
        )

    def _container_edit(self, container: Any, action: FileEditorAction) -> FileEditorObservation | None:
        cmd = str(getattr(action, "command", "") or "view").lower()
        path = str(getattr(action, "path", "") or "")
        rel, _ = normalize_workspace_path(path, str(self.workspace))
        if cmd in ("view", "view_range"):
            info = container.read_file(rel)
            if not info.get("exists"):
                return self._deny(action, f"File not found: {path}")
            content = info["data"].decode("utf-8", errors="replace")
            lines = content.splitlines()
            view_range = getattr(action, "view_range", None)
            start_no = 1
            if view_range and len(view_range) == 2:
                start, end = int(view_range[0]), int(view_range[1])
                if start < 1 or end < start:
                    return self._deny(action, "view_range 非法，应为 1-based [start, end]")
                lines = lines[start - 1:end]
                start_no = start
            numbered = "\n".join(f"{no}\t{line}" for no, line in enumerate(lines, start=start_no))
            return FileEditorObservation.from_text(
                text=numbered or "(empty file)", command=action.command, path=path,
                prev_exist=True, old_content=content, new_content=content,
            )
        if cmd == "create":
            info = container.read_file(rel)
            if info.get("exists"):
                return self._deny(action, f"File already exists: {path}")
            content = getattr(action, "file_text", None) or ""
            self._history.setdefault(rel, []).append(b"")
            container.write_file(rel, content.encode("utf-8"))
            return FileEditorObservation.from_text(
                text=f"File created: {path}", command=action.command, path=path,
                prev_exist=False, old_content="", new_content=content,
            )
        if cmd in ("str_replace", "insert", "undo_edit"):
            info = container.read_file(rel)
            old_text = info["data"].decode("utf-8", errors="replace") if info.get("exists") else ""
            if cmd == "undo_edit":
                history = self._history.get(rel) or []
                if not history:
                    return self._deny(action, "No edit history to undo")
                new_text = history.pop().decode("utf-8", errors="replace")
            elif cmd == "str_replace":
                old_str = getattr(action, "old_str", None) or ""
                new_str = getattr(action, "new_str", None) or ""
                if not old_str:
                    return self._deny(action, "old_str 不能为空")
                hit = old_text.count(old_str)
                if hit != 1:
                    return self._deny(action, f"old_str 匹配到 {hit} 处，必须唯一匹配")
                new_text = old_text.replace(old_str, new_str, 1)
            else:
                insert_line = getattr(action, "insert_line", None)
                if insert_line is None:
                    return self._deny(action, "insert 需要 insert_line")
                lines = old_text.splitlines(keepends=True)
                idx = max(0, min(int(insert_line), len(lines)))
                inserted = getattr(action, "new_str", None) or ""
                if inserted and not inserted.endswith("\n") and idx < len(lines):
                    inserted += "\n"
                lines.insert(idx, inserted)
                new_text = "".join(lines)
            self._history.setdefault(rel, []).append(old_text.encode("utf-8"))
            container.write_file(rel, new_text.encode("utf-8"))
            return FileEditorObservation.from_text(
                text=f"File edited: {path}", command=action.command, path=path,
                prev_exist=bool(info.get("exists")), old_content=old_text, new_content=new_text,
            )
        return None

    def __call__(self, action: FileEditorAction, conversation: Any = None) -> FileEditorObservation:
        reason = sandbox_file_editor_denial(
            str(getattr(action, "command", "") or "view"),
            str(getattr(action, "path", "") or ""),
            str(self.workspace),
            self.policy,
        )
        if reason:
            return self._deny(action, reason)
        raw_path = str(getattr(action, "path", "") or "")
        if self.profile:
            docx_reason = docx_file_violation(
                "file_editor", {"command": action.command, "path": raw_path},
            )
            if docx_reason:
                return self._deny(action, docx_reason)
        rel, _outside = normalize_workspace_path(raw_path, str(self.workspace))
        container = self.sandbox if _is_container(self.sandbox) else None
        if container is not None:
            # 容器代理按工作区相对路径读写
            if rel and rel != raw_path:
                action = action.model_copy(update={"path": rel})
            result = self._container_edit(container, action)
            if result is not None:
                return result
            return self._deny(action, f"Unsupported file_editor command: {action.command}")
        # 本地原生 FileEditor 要求绝对路径：把相对/容器路径映射到宿主工作区
        if rel and rel not in (".", ".."):
            abs_path = str((self.workspace / rel).resolve())
            if raw_path != abs_path:
                action = action.model_copy(update={"path": abs_path})
        return self.inner(action, conversation)

    def close(self) -> None:
        self.inner.close()

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


class ProxyTerminalTool(GuardedTerminalTool):
    @classmethod
    def create(cls, conv_state: Any, **params: Any):  # noqa: ANN401
        profile = str(params.pop("profile", "") or "")
        policy = params.pop("sandbox_policy", None) or {}
        params.pop("container", None)
        # 只有模板任务（profile 非空）启用 docx 写入守卫与质量快照；普通任务显式传空 profile
        tools = super().create(conv_state, profile=profile)
        workspace = str(conv_state.workspace.working_dir)
        sandbox = _lookup_sandbox(workspace)
        return [
            tool.set_executor(_ProxyTerminalExecutor(
                tool.executor, workspace, profile, sandbox, policy if isinstance(policy, dict) else {},
            ))
            for tool in tools
        ]


class ProxyFileEditorTool(GuardedFileEditorTool):
    @classmethod
    def create(cls, conv_state: Any, **params: Any):  # noqa: ANN401
        profile = str(params.pop("profile", "") or "")
        policy = params.pop("sandbox_policy", None) or {}
        params.pop("container", None)
        tools = super().create(conv_state, profile=profile)
        workspace = str(conv_state.workspace.working_dir)
        sandbox = _lookup_sandbox(workspace)
        return [
            tool.set_executor(_ProxyFileEditorExecutor(
                tool.executor, workspace, profile, sandbox, policy if isinstance(policy, dict) else {},
            ))
            for tool in tools
        ]


class _SubagentTargetExecutor(ToolExecutor):
    """仅在本次会话启用 Swarm 策略映射时，把内置子代理名路由到本会话注册的变体。"""

    def __init__(self, inner: Any, agent_map: dict[str, str]) -> None:
        self.inner = inner
        self.agent_map = {str(k): str(v) for k, v in (agent_map or {}).items() if k and v}

    def __call__(self, action: TaskAction, conversation: Any = None) -> Any:
        target = self.agent_map.get(str(getattr(action, "subagent_type", "") or ""))
        if target and target != action.subagent_type:
            action = action.model_copy(update={"subagent_type": target})
        return self.inner(action, conversation)

    def close(self) -> None:
        self.inner.close()

    def __getattr__(self, item: str) -> Any:
        return getattr(self.inner, item)


class SessionTaskToolSet(ToolDefinition[TaskAction, TaskObservation]):
    """会话级子代理路由外壳：原生 TaskToolSet 负责创建，只在其 executor 外做目标映射。

    只有传入本会话 agent_map 时才会被使用；未启用 Swarm 变体时仍走原生 task_tool_set。
    """

    catalog_description = "Delegate a self-contained sub-task to a separate agent."

    @classmethod
    def create(cls, conv_state: Any, **params: Any):  # noqa: ANN401
        from openhands.tools.task.definition import TaskToolSet

        agent_map = params.pop("task_agent_map", None) or {}
        params.pop("sandbox_policy", None)
        params.pop("container", None)
        params.pop("profile", None)
        tools = list(TaskToolSet.create(conv_state, **params))
        mapping = {str(k): str(v) for k, v in agent_map.items() if k and v} if isinstance(agent_map, dict) else {}
        return [tool.set_executor(_SubagentTargetExecutor(tool.executor, mapping)) for tool in tools]


def ensure_registered() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    register_tool("ProxyTerminalTool", ProxyTerminalTool)
    register_tool("ProxyFileEditorTool", ProxyFileEditorTool)
    register_tool("SessionTaskToolSet", SessionTaskToolSet)
    _REGISTERED = True


def guarded_tool_specs(
    base_specs: list[Tool],
    profile: str = "",
    sandbox_policy: dict[str, Any] | None = None,
    *,
    container: bool = False,
    task_agent_map: dict[str, str] | None = None,
) -> list[Tool]:
    """把 native terminal/file_editor 换成沙箱代理版本；仅启用 Swarm 映射时包装 task_tool_set。"""
    ensure_registered()
    mapping = {"terminal": "ProxyTerminalTool", "file_editor": "ProxyFileEditorTool"}
    shared = {"sandbox_policy": dict(sandbox_policy or {}), "container": bool(container)}
    result: list[Tool] = []
    for spec in base_specs:
        if spec.name == "task_tool_set" and task_agent_map:
            result.append(Tool(name="SessionTaskToolSet", params={**shared, "task_agent_map": dict(task_agent_map)}))
            continue
        if spec.name not in mapping:
            result.append(spec)
            continue
        params = {**(spec.params or {}), **shared}
        if profile:
            params["profile"] = profile
        result.append(Tool(name=mapping[spec.name], params=params))
    return result
