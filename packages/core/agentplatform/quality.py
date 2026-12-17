"""质量目标配置：验收、critic 和评分共用一份数据，避免阈值散落在各框架里。"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "config" / "quality_profiles.json"

_FALLBACK: dict[str, Any] = {
    "audit_sheet": {
        "stages": [
            {"name": "floor", "min_citations": 6, "min_static_ratio": 0.85,
             "max_extra_headings": 10, "max_bare_pending_ratio": 0.5,
             "min_notes_citations": 2, "max_vague_refs": 0},
            {"name": "target", "min_citations": 30, "min_static_ratio": 0.95,
             "max_extra_headings": 6, "max_bare_pending_ratio": 0.2,
             "min_notes_citations": 4, "max_vague_refs": 0},
        ]
    },
    "docx_template": {
        "stages": [
            {"name": "floor", "min_citations": 3, "min_static_ratio": 0.85,
             "max_extra_headings": 10, "max_bare_pending_ratio": 0.5,
             "min_notes_citations": 1, "max_vague_refs": 0},
            {"name": "target", "min_citations": 10, "min_static_ratio": 0.95,
             "max_extra_headings": 6, "max_bare_pending_ratio": 0.2,
             "min_notes_citations": 2, "max_vague_refs": 0},
        ]
    },
}


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    path = Path(os.environ.get("QUALITY_PROFILES_PATH") or DEFAULT_PATH)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _FALLBACK
    return data if isinstance(data, dict) else _FALLBACK


def profile(name: str) -> dict[str, Any]:
    data = _load()
    value = data.get(name)
    return value if isinstance(value, dict) else _FALLBACK.get(name, {})


def stage(name: str, index: int = 0) -> dict[str, Any]:
    """取第 index 阶段的目标；index 超出时停在最后（最高）阶段。"""
    stages = profile(name).get("stages") or []
    if not stages:
        return _FALLBACK.get(name, {}).get("stages", [{}])[0]
    return stages[max(0, min(int(index), len(stages) - 1))]


def target(name: str) -> dict[str, Any]:
    """最终目标：评分和交付前验收使用最后一阶段。"""
    stages = profile(name).get("stages") or []
    return stages[-1] if stages else {}


def profile_for_task(task: str, meta: dict[str, Any] | None = None) -> str:
    """选质量档案：任务级显式配置优先，其次按任务文本判断；不依赖公司名或具体答案。"""
    explicit = str((meta or {}).get("quality_profile") or "").strip()
    if explicit and profile(explicit):
        return explicit
    text = str(task or "")
    return "audit_sheet" if ("审计" in text or "底稿" in text) else "docx_template"


def profile_for_workspace(ws: str | Path) -> str:
    """没有任务文本时按工作区现有文件判断：出现审计模板/底稿即用审计档案。"""
    root = Path(ws)
    if list(root.glob("审计底稿_*.docx")):
        return "audit_sheet"
    inbox = root / "inbox"
    if inbox.is_dir() and any(inbox.glob("Template*.docx")):
        return "audit_sheet"
    return "docx_template"
