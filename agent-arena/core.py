"""共享的事件 / 会话 / 广播基础设施。"""

from __future__ import annotations

import itertools
import queue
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
