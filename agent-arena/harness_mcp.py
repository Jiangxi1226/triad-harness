"""代码工作流 MCP 服务：把 HarnessWorkspace 暴露成一组工具。

工作区必须位于平台配置的 workspace_root 之下；模型从任务文本里拿到工作区绝对路径后，
调用每个工具时把它作为 ``workspace`` 传入。
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agentplatform.config import get_settings  # noqa: E402
from agentplatform.harness import HarnessWorkspace, is_within, toolchains as probe_toolchains  # noqa: E402
from agentplatform.vision import VisionError, render_target, visual_review  # noqa: E402

mcp = FastMCP("harness")


@lru_cache(maxsize=64)
def _open(path: str) -> HarnessWorkspace:
    """同一个 MCP 进程里复用仓库句柄，避免每次工具调用都重新检查 git 配置。"""
    settings = get_settings()
    return HarnessWorkspace(Path(path), sandbox_mode=settings.sandbox_mode,
                            network_access=settings.sandbox_network_access)


def _workspace(value: str) -> HarnessWorkspace:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("workspace 不能为空；请传入任务中给出的工作区路径")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    root = get_settings().workspace_root.resolve()
    if not is_within(path, root):
        raise ValueError(f"workspace 必须位于 {root} 之下")
    return _open(str(path))


def _fail(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": str(exc)}


@mcp.tool
def harness_status(workspace: str) -> dict:
    """查看工作区变更、当前检查点与分支。"""
    try:
        return {"ok": True, **(_workspace(workspace).status())}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_diff(workspace: str, max_chars: int = 20000) -> dict:
    """查看工作区相对最后一次检查点的 unified diff。"""
    try:
        return {"ok": True, **(_workspace(workspace).diff(max_chars))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_checkpoint(workspace: str, message: str = "") -> dict:
    """把当前工作区保存成一个检查点；message 用来说明这次改动。"""
    try:
        return {"ok": True, **(_workspace(workspace).checkpoint(message))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_checkpoints(workspace: str, limit: int = 20) -> dict:
    """按时间倒序列出检查点。"""
    try:
        items = _workspace(workspace).checkpoints(limit)
        return {"ok": True, "checkpoints": items}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_restore(workspace: str, commit: str = "", clean: bool = False,
                    save_current: bool = True) -> dict:
    """恢复到指定检查点；commit 留空表示 HEAD。默认先保存当前改动，clean 会删除未跟踪文件。"""
    try:
        return {"ok": True, **(_workspace(workspace).restore(commit or None, clean=clean,
                                                              save_current=save_current))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_apply_patch(workspace: str, patch: str) -> dict:
    """应用补丁：支持 unified diff 与 Codex 风格 ``*** Begin Patch``；先校验再写入工作区。"""
    try:
        return {"ok": True, **(_workspace(workspace).apply_patch(patch))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_edit_file(workspace: str, path: str, old: str, new: str,
                      replace_all: bool = False) -> dict:
    """精确字符串替换；默认要求 old 只出现一次。"""
    try:
        return {"ok": True, **(_workspace(workspace).edit_file(path, old, new,
                                                                replace_all=replace_all))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_update_plan(workspace: str, steps: list[dict]) -> dict:
    """更新任务计划并写入 .agent/harness/plan.json。

    steps 是对象数组，字段：id、step、status（pending|in_progress|completed|blocked|cancelled）、
    priority（high|medium|low）、depends_on（依赖步骤 id）、owner、acceptance、artifacts、notes；
    最多一个 in_progress，依赖关系会做 DAG 校验。计划只是进度记录，不会自动执行。
    """
    try:
        return {"ok": True, **(_workspace(workspace).update_plan(steps))}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_plan(workspace: str) -> dict:
    """读取当前任务计划（含汇总、版本与步骤摘要）。"""
    try:
        ws = _workspace(workspace)
        data = ws.read_plan()
        summary = ws.plan_summary_text()
        return {"ok": True, **data, "summary_text": summary}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_run_tests(workspace: str, command: str = "", timeout: int = 600) -> dict:
    """运行测试；command 留空时自动识别 pytest/npm/cargo/go/make。测试失败会返回 ok=false 和输出。"""
    try:
        return _workspace(workspace).run_tests(command or None, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_build(workspace: str, command: str = "", timeout: int = 900) -> dict:
    """编译/构建工作区；command 留空时自动识别 Python/Node/TS/Java/Go/Rust/C#/C/C++ 等工程。"""
    try:
        return _workspace(workspace).run_build(command or None, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def harness_toolchains() -> dict:
    """探测本机可用的编译器、包管理器与测试工具（Python/Node/Java/Go/Rust/.NET/C/C++ 等）。"""
    try:
        return {"ok": True, **probe_toolchains()}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def _visual_dir(workspace: str) -> Path:
    ws = _workspace(workspace).workspace
    out = ws / ".agent" / "visual" / str(int(time.time() * 1000))
    out.mkdir(parents=True, exist_ok=True)
    return ws, out


@mcp.tool
def visual_capture(workspace: str, target: str) -> dict:
    """把 HTML 页面、URL、图片、PDF 或办公文档渲染成截图，返回截图路径。

    target 可以是工作区相对路径、绝对路径或 http(s) 地址；办公文档需要本机 Office。
    """
    try:
        import time

        ws, out = _visual_dir(workspace)
        result = render_target(target, out_dir=out, workspace=ws)
        pages = []
        for page in result.get("pages") or []:
            try:
                pages.append(Path(page).relative_to(ws).as_posix())
            except ValueError:
                pages.append(str(page))
        return {"ok": result.get("ok"), "kind": result.get("kind"), "note": result.get("note"),
                "source": result.get("source"), "pages": pages}
    except (VisionError, Exception) as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def visual_check(workspace: str, target: str, prompt: str = "", model_profile_id: str = "",
                 max_pages: int = 3) -> dict:
    """让视觉模型检查页面/文档/图片是否完整、清晰、无重叠截断；返回 JSON 结论与截图。

    target 支持工作区相对路径、绝对路径或 http(s) 页面；prompt 用来补充本轮检查项。
    """
    try:
        ws, out = _visual_dir(workspace)
        result = visual_review(target, prompt=prompt, model_profile_id=model_profile_id or None,
                               out_dir=out, max_pages=max(1, min(int(max_pages or 3), 4)), workspace=ws)
        for page in result.get("pages") or []:
            try:
                page["path"] = Path(page["path"]).relative_to(ws).as_posix()
            except (ValueError, KeyError):
                pass
        return result
    except (VisionError, Exception) as exc:  # noqa: BLE001
        return _fail(exc)


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1",
            port=int(os.environ.get("HARNESS_MCP_PORT", "8809")), show_banner=False)
