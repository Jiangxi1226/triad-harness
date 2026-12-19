"""OpenAPA 式反思检查点：推理（规划）与定位（证据）解耦，失败指纹驱动重试/止损。

- ``locate_candidates``：定位阶段只做证据匹配，不混入动作决策（推理/定位双角色解耦）。
- ``ReflectionTracker``：每次动作后记录结果与验收反馈，生成 continue / retry / stop 决策，
  相同失败指纹重复出现或超过重试/步数预算时立即止损，避免长程循环空转。
"""

from __future__ import annotations

import re
from typing import Any

DECISION_CONTINUE = "continue"
DECISION_RETRY = "retry"
DECISION_STOP = "stop"

_LOCATE_PATTERN = re.compile(r"缺少|未找到|不存在|找不到|missing|not\s*found|no such", re.I)


def _failure_fingerprint(verification: dict[str, Any] | None) -> str:
    """把验收失败归一成稳定指纹（数字脱敏），用于判断是否原地打转。"""
    if not isinstance(verification, dict) or verification.get("ok"):
        return ""
    items = verification.get("failures") or verification.get("diffs") or verification.get("findings") or []
    if isinstance(items, str):
        items = [items]
    normalized: list[str] = []
    for item in items:
        if isinstance(item, dict):
            text = " ".join(str(item.get(key) or "") for key in ("rule", "message", "reason", "name"))
        else:
            text = str(item)
        normalized.append(re.sub(r"\d+", "#", text.strip())[:120])
    return "|".join(sorted(set(normalized))) or "failed"


def locate_candidates(items: list[dict[str, Any]], keyword: str, limit: int = 5) -> list[str]:
    """定位阶段：按名称/说明/表头与关键词的重合度返回候选标识，不直接决定执行动作。"""
    query = str(keyword or "").strip().lower()
    if not query:
        return []
    tokens = [token for token in re.split(r"[\s,，、/]+", query) if token]
    scored: list[tuple[float, str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or item.get("name") or item.get("sheet") or "").strip()
        if not ident:
            continue
        haystack = " ".join(
            str(item.get(key) or "") for key in ("id", "name", "title", "description", "sheet", "headers", "columns")
        ).lower()
        score = 0.0
        if ident.lower() == query:
            score += 5.0
        elif query in ident.lower():
            score += 3.0
        elif ident.lower() in haystack:
            score += 2.0
        for token in tokens:
            if token and token in haystack:
                score += 1.0
        if score > 0:
            scored.append((score, ident, str(item.get("description") or item.get("title") or "")))
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [ident for _, ident, _ in scored[:limit]]


class ReflectionTracker:
    """长程任务的动态反思检查点：规划/定位/执行/反思分层记录，失败时不盲目重试。"""

    def __init__(self, goal: str = "", *, max_retries: int = 2, max_steps: int = 12) -> None:
        self.goal = str(goal or "")[:500]
        self.max_retries = max(1, int(max_retries))
        self.max_steps = max(1, int(max_steps))
        self.steps = 0
        self.retries = 0
        self.entries: list[dict[str, Any]] = []
        self._failure_counts: dict[str, int] = {}

    def record(self, phase: str, action: str, result: dict[str, Any] | None = None,
               verification: dict[str, Any] | None = None) -> dict[str, Any]:
        self.steps += 1
        entry = {
            "step": self.steps, "phase": str(phase or "act")[:40], "action": str(action or "")[:160],
            "ok": bool(result.get("ok", True)) if isinstance(result, dict) else True,
            "verification_ok": bool(verification.get("ok")) if isinstance(verification, dict) else None,
            "fingerprint": _failure_fingerprint(verification),
        }
        if isinstance(result, dict) and result.get("error"):
            entry["error"] = str(result["error"])[:200]
        self.entries.append(entry)
        return entry

    def decide(self, verification: dict[str, Any] | None = None) -> dict[str, Any]:
        """根据验收反馈给出下一决策：continue / retry / stop，并标注聚焦阶段与提示。"""
        fingerprint = _failure_fingerprint(verification)
        if not fingerprint:
            return {"decision": DECISION_STOP, "phase": "verify", "retry": False, "reason": "验收通过",
                    "hint": "", "fingerprint": "", "steps": self.steps, "retries": self.retries}
        failures = (verification or {}).get("failures") or (verification or {}).get("diffs") or []
        hint = "；".join(str(item)[:120] for item in failures[:3]) if isinstance(failures, list) else str(failures)[:200]
        if self.steps >= self.max_steps:
            return {"decision": DECISION_STOP, "phase": "reflect", "retry": False, "reason": "达到步数上限，停止以免循环",
                    "hint": hint, "fingerprint": fingerprint, "steps": self.steps, "retries": self.retries}
        count = self._failure_counts.get(fingerprint, 0) + 1
        self._failure_counts[fingerprint] = count
        if count > 1:
            return {"decision": DECISION_STOP, "phase": "reflect", "retry": False,
                    "reason": "相同失败重复出现，判定为停滞并止损，转人工或换策略",
                    "hint": hint, "fingerprint": fingerprint, "steps": self.steps, "retries": self.retries}
        if self.retries >= self.max_retries:
            return {"decision": DECISION_STOP, "phase": "reflect", "retry": False, "reason": "超过重试预算，停止并上报",
                    "hint": hint, "fingerprint": fingerprint, "steps": self.steps, "retries": self.retries}
        self.retries += 1
        phase = "locate" if _LOCATE_PATTERN.search(hint) else "act"
        reason = "证据定位失败，重试定位阶段" if phase == "locate" else "验收未通过，调整动作后重试"
        return {"decision": DECISION_RETRY, "phase": phase, "retry": True, "reason": reason, "hint": hint,
                "fingerprint": fingerprint, "steps": self.steps, "retries": self.retries}

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal, "steps": self.steps, "retries": self.retries,
            "max_steps": self.max_steps, "max_retries": self.max_retries, "entries": list(self.entries),
        }
