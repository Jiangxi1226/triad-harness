"""共享的事件 / 会话 / 广播基础设施。"""

from __future__ import annotations

import itertools
import json
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Event:
    seq: int
    ts: float
    kind: str
    agent: str = "main"
    title: str = ""
    body: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "kind": self.kind,
            "agent": self.agent,
            "title": self.title,
            "body": self.body,
            "data": self.data,
        }


class EventBus:
    """线程安全的追加式事件总线，支持多个 SSE 订阅者。"""

    def __init__(self) -> None:
        self._events: list[Event] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()
        self._subs: list[queue.Queue] = []

    def emit(
        self,
        kind: str,
        *,
        agent: str = "main",
        title: str = "",
        body: str = "",
        ts: float | None = None,
        **data,
    ) -> Event:
        ev = Event(
            seq=next(self._seq),
            ts=ts if ts is not None else time.time(),
            kind=kind,
            agent=agent,
            title=title,
            body=body,
            data=data,
        )
        with self._lock:
            self._events.append(ev)
            subs = list(self._subs)
        for q in subs:
            q.put(ev)
        return ev

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def history(self) -> list[dict]:
        with self._lock:
            return [e.to_dict() for e in self._events]


@dataclass
class Session:
    id: str
    runtime: str
    scenario: str
    task: str
    workspace: str
    status: str = "created"
    bus: EventBus = field(default_factory=EventBus)
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    thread: threading.Thread | None = None
    stop_flag: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "runtime": self.runtime,
            "scenario": self.scenario,
            "task": self.task,
            "workspace": self.workspace,
            "status": self.status,
            "created_at": self.created_at,
            "events": len(self.bus.history()),
        }


ASK_MARKER = "__ask_user__"
ASK_PATTERN = re.compile(r'\{[^{}]*"__ask_user__"\s*:\s*true[^{}]*\}', re.S)


def normalize_choice_options(value: Any, limit: int = 4) -> list[str]:
    """把 "A|B|C"、换行分隔或列表规范成 2-4 个不重复的选项文案。"""
    if isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
    else:
        items = re.split(r"[|\n；;]+", str(value or ""))
    out: list[str] = []
    for item in items:
        text = item.strip().lstrip("-• ").strip()
        if text and text not in out:
            out.append(text[:120])
    return out[:limit]


def _ask_texts(value: Any):
    """递归取出文本：工具的 JSON 结果可能被包在 content blocks 里。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _ask_texts(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _ask_texts(item)


def extract_ask_payload(value: Any) -> dict[str, Any] | None:
    """从工具返回值里提取 MCP ask_user 的结构化询问（供 OpenHands / Pi 识别）。"""
    for text in _ask_texts(value):
        match = ASK_PATTERN.search(text)
        if not match:
            continue
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if data.get(ASK_MARKER):
            return data
    return None


def request_user_input(session: Session, question: Any, options: Any, *, multiple: bool = False,
                       allow_custom: bool = True) -> dict[str, Any]:
    """向用户展示 2-4 个选项并结束本轮；用户选择后由前端作为补充消息续跑。"""
    if not session.meta.get("chat"):
        # 任务运行必须自主完成；提问会挂起运行，导致批量任务停在“等待你的选择”。
        raise ValueError("当前是任务运行，不能向用户提问；请按现有材料继续完成，缺失处写待补充")
    prompt = str(question or "").strip()
    labels = normalize_choice_options(options)
    if not prompt or len(labels) < 2:
        raise ValueError("提问需要 question 和至少 2 个选项")
    payload: dict[str, Any] = {
        "question": prompt[:500],
        "options": [{"id": f"o{index + 1}", "label": label} for index, label in enumerate(labels)],
        "multiple": bool(multiple),
        "allow_custom": bool(allow_custom),
    }
    session.bus.emit("ask", title="等待你的选择", body=payload["question"], **payload)
    session.status = "needs_input"
    session.stop_flag.set()
    return payload
