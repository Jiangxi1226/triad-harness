"""PG 版事件总线：与 agent-arena 的 ``core.EventBus`` 同接口（emit / history / subscribe）。

运行时适配器只依赖这三个方法与几个属性，因此可以原样复用；这里把事件落到 PostgreSQL
（只追加、运行内 seq 连续）并通过 NOTIFY 唤醒 API 的 SSE 订阅者。
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from agentplatform.db import db_session, tenant_scope
from agentplatform import billing, repo
from agentplatform.redact import redact_text

logger = logging.getLogger(__name__)

MAX_BODY = 64_000


def _unescape_json(value: str) -> str:
    try:
        return str(json.loads(f'"{value}"'))
    except (TypeError, ValueError):
        return value


def _citation_payload(title: str, body: str) -> dict[str, Any] | None:
    """从联网工具的 JSON 返回里提取可展示的参考来源。

    工具结果可能因为长度上限被截断成不完整的 JSON，这里再退化用正则提取标题与链接。
    """
    name = str(title or "").replace(" 返回", "").strip()
    if name not in ("web_search", "web_fetch"):
        return None
    try:
        data = json.loads(body or "")
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict) and data.get("ok"):
        if name == "web_search":
            sources: list[dict[str, str]] = []
            seen: set[str] = set()
            for item in data.get("results") or []:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                if not url or url in seen or not url.startswith(("http://", "https://")):
                    continue
                seen.add(url)
                sources.append({
                    "title": str(item.get("title") or url).strip()[:300],
                    "url": url,
                    "snippet": str(item.get("snippet") or "").strip()[:500],
                    "source": urlparse(url).netloc,
                })
            if sources:
                return {"sources": sources, "query": str(data.get("query") or "").strip()[:300]}
            return None
        url = str(data.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return None
        return {"sources": [{"title": url, "url": url, "snippet": "", "source": urlparse(url).netloc}], "query": url}
    text = body or ""
    if name == "web_search":
        sources = []
        seen = set()
        for raw_title, raw_url in re.findall(
            r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"url"\s*:\s*"((?:[^"\\]|\\.)*)"', text
        ):
            url = _unescape_json(raw_url).strip()
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            sources.append({"title": _unescape_json(raw_title).strip()[:300] or url, "url": url,
                            "snippet": "", "source": urlparse(url).netloc})
        return {"sources": sources, "query": ""} if sources else None
    match = re.search(r'"url"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if not match:
        return None
    url = _unescape_json(match.group(1)).strip()
    if not url.startswith(("http://", "https://")):
        return None
    return {"sources": [{"title": url, "url": url, "snippet": "", "source": urlparse(url).netloc}], "query": url}


@dataclass
class Event:
    """与 agent-arena ``core.Event`` 同构（字段与 to_dict 一致），避免模块级耦合。"""

    seq: int
    ts: float
    kind: str
    agent: str = "main"
    title: str = ""
    body: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "ts": self.ts, "kind": self.kind, "agent": self.agent,
                "title": self.title, "body": self.body, "data": self.data}


class PgEventBus:
    def __init__(self, *, run_id: str, tenant_id: str, session_id: str, model: str = "",
                 pricing: billing.PricingRule | None = None, owner_id: str | None = None,
                 trace_id: str = "") -> None:
        self.run_id = str(run_id)
        self.tenant_id = str(tenant_id)
        self.session_id = str(session_id)
        self.model = model
        self.pricing = pricing  # 本次运行的计费规则（阶梯价、缓存折扣；人民币元 / 百万 token）
        self.owner_id = owner_id  # 运行的发起人；用量记录按人归属
        self.trace_id = str(trace_id or "")  # 运行级 trace_id（由执行器传入，与 Span/MCP traceparent 对齐）
        self._events: list[Event] = []
        self._subs: list[queue.Queue] = []
        self._lock = threading.Lock()
        self.interrupted = False
        self.awaiting_confirmation = False
        self.last_error: str | None = None
        self.last_interrupt_body: str | None = None
        self.last_tool_call: dict[str, Any] = {}
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "requests": 0}
        self.tool_calls = 0
        self.status_history: list[str] = []
        self.failed_events = 0
        # 卡顿看门狗：最近一次产生事件的时间（单调时钟），wait_loop 据此判断运行时是否失联
        self.last_activity = time.monotonic()

    def emit(self, kind: str, *, agent: str = "main", title: str = "", body: str = "", ts: float | None = None,
             **data: Any) -> Event:
        now = ts if ts is not None else time.time()
        body = redact_text(body or "")[:MAX_BODY]
        title = redact_text(title or "")[:2000]
        try:
            with tenant_scope(self.tenant_id), db_session() as db:
                if kind == "usage":
                    cost = repo.record_usage(
                        db, tenant_id=self.tenant_id, run_id=self.run_id, session_id=self.session_id,
                        model=str(data.get("model") or self.model),
                        prompt_tokens=int(data.get("prompt_tokens") or 0), completion_tokens=int(data.get("completion_tokens") or 0),
                        cache_read_tokens=int(data.get("cache_read_tokens") or 0),
                        pricing=self.pricing,
                        owner_id=self.owner_id,
                    )
                    data["cost_usd"] = round(cost, 6)
                seq = repo.append_event(
                    db, run_id=self.run_id, tenant_id=self.tenant_id, session_id=self.session_id, kind=kind,
                    agent=agent, title=title, body=body, data=data, ts=now,
                )
                # Trace：把运行事件转为 Span 留痕（失败不影响事件主链路）
                if kind not in ("citation", "interrupt"):
                    try:
                        from agentplatform import blueprint

                        blueprint.record_event_span(
                            db, self.tenant_id, run_id=self.run_id, session_id=self.session_id, kind=kind,
                            title=title, body=body, ts=now, data=data, trace_id=self.trace_id or None,
                        )
                    except Exception:  # noqa: BLE001
                        logger.warning("Trace Span 写入失败 kind=%s", kind, exc_info=True)
        except Exception as exc:  # noqa: BLE001 - 事件落库失败不能拖垮正在执行的 agent
            self.failed_events += 1
            logger.exception("事件落库失败 kind=%s: %s", kind, exc)
            seq = -1
        ev = Event(seq=seq, ts=now, kind=kind, agent=agent, title=title, body=body, data=data)
        with self._lock:
            self._events.append(ev)
            self.last_activity = time.monotonic()
            subs = list(self._subs)
            if kind == "interrupt":
                self.interrupted = True
                self.last_interrupt_body = body
            if kind == "status" and "confirmation" in str(data.get("detail", "")):
                self.awaiting_confirmation = True
            if kind == "error":
                self.last_error = f"{title}: {body[:800]}"
            if kind == "tool_call":
                self.tool_calls += 1
                self.last_tool_call = {"title": title, "body": body[:2000]}
            if kind == "status":
                self.status_history.append(str(data.get("body", "")))
            if kind == "usage":
                self.usage["prompt_tokens"] += int(data.get("prompt_tokens") or 0)
                self.usage["completion_tokens"] += int(data.get("completion_tokens") or 0)
                self.usage["cost_usd"] += float(data.get("cost_usd") or 0)
                self.usage["requests"] += 1
        for q in subs:
            q.put(ev)
        if kind == "tool_result":
            citation = _citation_payload(title, body)
            if citation is not None:
                self.emit(
                    "citation", agent="system", title="参考来源",
                    body=f"本次搜索命中 {len(citation['sources'])} 条资料",
                    **citation,
                )
        return ev

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in self._events]

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)
