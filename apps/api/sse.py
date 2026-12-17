"""SSE 事件流：支持断线续传（Last-Event-ID / after），NOTIFY 唤醒 + 轮询兜底。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from agentplatform import repo
from agentplatform.config import get_settings
from agentplatform.contracts import TERMINAL_RUN_STATUSES
from agentplatform.db import db_session, tenant_scope
from agentplatform.repo import NOTIFY_CHANNEL

POLL_SECONDS = 2.0
HEARTBEAT_SECONDS = 15.0
PAGE = 500
DELTA_KINDS = frozenset({"text_delta", "thinking_delta"})
DELTA_MAX_CHARS = 240
DELTA_WINDOW_S = 0.1


def _frame(ev: Any) -> str:
    payload = {"seq": ev.seq, "kind": ev.kind, "ts": ev.ts, "agent": ev.agent, "title": ev.title, "body": ev.body, "data": ev.data or {}}
    return f"id: {ev.seq}\nevent: {ev.kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _delta_text(ev: Any) -> str:
    data = ev.data if isinstance(ev.data, dict) else {}
    return str(data.get("delta") or data.get("text") or ev.body or "")


def _merged_frame(events: list[Any]) -> str:
    """把多条 text_delta/thinking_delta 聚合为一条 SSE 帧（节流降噪）。"""
    last = events[-1]
    kind = last.kind
    text = "".join(_delta_text(ev) for ev in events)
    data = dict(last.data or {}) if isinstance(last.data, dict) else {}
    data["delta"] = text
    data["merged"] = len(events)
    payload = {"seq": last.seq, "kind": kind, "ts": last.ts, "agent": last.agent, "title": last.title,
               "body": text, "data": data}
    return f"id: {last.seq}\nevent: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _fetch(tenant_id: str, run_id: str, after: int) -> tuple[list[Any], str | None]:
    with tenant_scope(tenant_id), db_session() as db:
        events = repo.list_events(db, tenant_id, run_id, after_seq=after, limit=PAGE)
        run = repo.get_run(db, tenant_id, run_id)
        return events, (run.status if run else None)


class _Listener:
    """psycopg 异步连接上的 LISTEN；不可用时退化为纯轮询。"""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.conn = None
        self.queue: asyncio.Queue[None] = asyncio.Queue()
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            import psycopg

            self.conn = await psycopg.AsyncConnection.connect(get_settings().psycopg_dsn(), autocommit=True)
            await self.conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
            self.task = asyncio.create_task(self._pump())
        except Exception:  # noqa: BLE001 - 监听只是加速手段，失败不影响正确性
            self.conn = None

    async def _pump(self) -> None:
        assert self.conn is not None
        try:
            while True:
                await self.conn.notifies.get()
                self.queue.put_nowait(None)
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            return

    async def wait(self, timeout: float) -> None:
        try:
            await asyncio.wait_for(self.queue.get(), timeout=timeout)
        except TimeoutError:
            return

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        if self.conn:
            await self.conn.close()


async def event_stream(tenant_id: str, run_id: str, after: int) -> AsyncIterator[str]:
    listener = _Listener(run_id)
    await listener.start()
    last = max(after, 0)
    last_heartbeat = time.monotonic()
    emitted = 0
    kinds: dict[str, int] = {}

    def _count(ev: Any) -> None:
        nonlocal emitted
        emitted += 1
        kinds[ev.kind] = kinds.get(ev.kind, 0) + 1

    try:
        while True:
            events, status = await asyncio.to_thread(_fetch, tenant_id, run_id, last)
            pending: list[Any] = []
            pending_chars = 0
            pending_since = time.monotonic()

            def _flush_pending() -> str:
                nonlocal pending, pending_chars, pending_since
                if not pending:
                    return ""
                frame = _merged_frame(pending)
                for item in pending:
                    _count(item)
                pending = []
                pending_chars = 0
                pending_since = time.monotonic()
                return frame

            for ev in events:
                last = ev.seq
                if ev.kind in DELTA_KINDS:
                    if pending and pending[0].kind != ev.kind:
                        frame = _flush_pending()
                        if frame:
                            yield frame
                    pending.append(ev)
                    pending_chars += len(_delta_text(ev))
                    if pending_chars >= DELTA_MAX_CHARS or time.monotonic() - pending_since >= DELTA_WINDOW_S:
                        frame = _flush_pending()
                        if frame:
                            yield frame
                    continue
                frame = _flush_pending()
                if frame:
                    yield frame
                _count(ev)
                yield _frame(ev)
            frame = _flush_pending()
            if frame:
                yield frame
            if status in TERMINAL_RUN_STATUSES:
                final_payload = {
                    "seq": last, "kind": "final", "ts": time.time(), "agent": "system", "title": "运行结束",
                    "body": f"运行已结束：{status}", "data": {"status": status, "events": emitted, "kinds": kinds,
                                                              "last_seq": last},
                }
                yield f"id: {last}\nevent: final\ndata: {json.dumps(final_payload, ensure_ascii=False)}\n\n"
                yield f"event: eof\ndata: {json.dumps({'status': status})}\n\n"
                return
            now = time.monotonic()
            if now - last_heartbeat >= HEARTBEAT_SECONDS:
                last_heartbeat = now
                yield ": ping\n\n"
            await listener.wait(POLL_SECONDS)
    except asyncio.CancelledError:  # noqa: TRY203
        raise
    finally:
        await listener.stop()
