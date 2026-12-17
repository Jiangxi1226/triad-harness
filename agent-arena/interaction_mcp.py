"""交互 MCP 服务：让 OpenHands / Pi 通过工具向用户提出单选/多选问题。

工具只返回结构化标记，由运行时识别后结束本轮；用户的选择由前端作为补充消息续跑。
"""

from __future__ import annotations

import json

from fastmcp import FastMCP

mcp = FastMCP("interaction")


def _labels(options: str) -> list[str]:
    items = [item.strip().lstrip("-• ").strip() for item in str(options or "").replace("；", "|").replace(";", "|")
             .replace("\n", "|").split("|")]
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item[:120])
    return out[:4]


@mcp.tool
def ask_user(question: str, options: str, multiple: bool = False, allow_custom: bool = True) -> str:
    """向用户展示 2-4 个选项并立即结束本轮，等待用户选择后再继续。

    question: 要确认的问题，一句话说清楚。
    options: 2-4 个选项，用 | 分隔，例如「Excel 表格|Word 文档|PPT」。
    multiple: 是否允许多选。
    allow_custom: 是否允许用户补充其他内容。
    """
    labels = _labels(options)
    prompt = str(question or "").strip()
    if not prompt or len(labels) < 2:
        return json.dumps({"ok": False, "error": "question 不能为空，且 options 至少需要 2 项"}, ensure_ascii=False)
    return json.dumps(
        {
            "ok": True,
            "__ask_user__": True,
            "question": prompt[:500],
            "options": labels,
            "multiple": bool(multiple),
            "allow_custom": bool(allow_custom),
            "note": "选项已展示给用户。本轮立即结束，不要继续执行或猜测用户的选择。",
        },
        ensure_ascii=False,
    )
