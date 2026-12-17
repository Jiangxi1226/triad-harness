"""视觉识别与校验 MCP 服务：把页面、图片、PDF、Office 文档渲染后交给视觉模型审阅。

工作区必须位于平台 workspace_root 之下；target 支持工作区相对路径、绝对路径或 http(s) 地址。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agentplatform.config import get_settings  # noqa: E402
from agentplatform.vision import render_target, visual_review  # noqa: E402

mcp = FastMCP("visual")


def _workspace(value: str) -> Path:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("workspace 不能为空；请传入任务中给出的工作区路径")
    settings = get_settings()
    root = settings.workspace_root.resolve()
    path = Path(raw).expanduser().resolve()
    if path != root and root not in path.parents:
        raise ValueError(f"工作区超出允许范围：{path}")
    if not path.is_dir():
        raise ValueError(f"工作区不存在：{path}")
    return path


def _out_dir(workspace: Path) -> Path:
    out = workspace / ".agent" / "visual" / str(int(time.time() * 1000))
    out.mkdir(parents=True, exist_ok=True)
    return out


def _relative(workspace: Path, pages: list[Any]) -> list[str]:
    result: list[str] = []
    for page in pages:
        try:
            result.append(Path(page).relative_to(workspace).as_posix())
        except ValueError:
            result.append(str(page))
    return result


def _fail(exc: Exception) -> dict:
    return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:2000]}


@mcp.tool
def visual_capture(workspace: str, target: str) -> dict:
    """把 HTML/URL/图片/PDF/Office 文档渲染成截图，返回截图的工作区相对路径。"""
    try:
        ws = _workspace(workspace)
        result = render_target(target, out_dir=_out_dir(ws), workspace=ws)
        return {"ok": result.get("ok"), "kind": result.get("kind"), "note": result.get("note"),
                "source": result.get("source"), "pages": _relative(ws, result.get("pages") or [])}
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


@mcp.tool
def visual_check(workspace: str, target: str, prompt: str = "", model_profile_id: str = "",
                 max_pages: int = 3) -> dict:
    """让视觉模型检查页面/文档/图片是否完整、清晰、无重叠截断；返回 JSON 结论与截图路径。"""
    try:
        ws = _workspace(workspace)
        result = visual_review(target, prompt=prompt, model_profile_id=model_profile_id or None,
                               out_dir=_out_dir(ws), max_pages=max(1, min(int(max_pages or 3), 4)),
                               workspace=ws)
        for page in result.get("pages") or []:
            try:
                page["path"] = Path(page["path"]).relative_to(ws).as_posix()
            except (ValueError, KeyError):
                pass
        return result
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1",
            port=int(os.environ.get("VISUAL_MCP_PORT", "8812")), show_banner=False)
