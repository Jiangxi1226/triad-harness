"""自动化：按定时计划（cron）或 Webhook 触发运行。

API 负责增删改查与触发入口；Worker 每分钟把到点的计划触发一遍。每次触发都新建一个会话并归属自动化的创建人，
所以审批、产物、用量与手动发起的运行走同一套流程。
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from croniter import croniter
from sqlalchemy import select

from . import repo
from .models import Automation, Run

MAX_PAYLOAD_CHARS = 20_000
WEEKDAY_NAMES = ("周日", "周一", "周二", "周三", "周四", "周五", "周六")
CRON_WEEKDAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, **{str(i): i for i in range(7)}, "7": 0}


def normalize_schedule(expr: str | None) -> str | None:
    """校验并规范化 5 段 cron；为空表示不定时。不合法时抛 ValueError。"""
    text = " ".join(str(expr or "").split())
    if not text:
        return None
    try:
        croniter(text)
    except (ValueError, KeyError) as exc:
        raise ValueError(f"定时表达式不正确：{text}（请使用 5 段 cron，例如每天 09:00 写作 0 9 * * *）") from exc
    return text


def next_run(expr: str | None, after: datetime) -> datetime | None:
    if not expr:
        return None
    return croniter(expr, after.replace(microsecond=0)).get_next(datetime)


def describe_schedule(expr: str | None) -> str:
    """把常见的 cron 写法说成人话；认不出的格式原样返回。"""
    if not expr:
        return "不定时"
    minute, hour, day, month, weekday = (expr.split() + [""] * 5)[:5]
    numeric = hour.isdigit() and minute.isdigit()
    clock = f"{int(hour):02d}:{int(minute):02d}" if numeric else ""
    daily = day == "*" and month == "*" and weekday == "*"
    if daily:
        if minute == "*" and hour == "*":
            return "每分钟"
        if minute.startswith("*/") and minute[2:].isdigit() and hour == "*":
            return f"每 {int(minute[2:])} 分钟"
        if hour.startswith("*/") and hour[2:].isdigit() and minute.isdigit():
            step = int(hour[2:])
            return f"每 {step} 小时" if step > 1 and minute == "0" else f"每 {step} 小时的 {int(minute):02d} 分"
        if clock:
            return f"每天 {clock}"
    elif day == "*" and month == "*" and clock:
        names = [item.lower() for item in weekday.split(",")]
        if all(name in CRON_WEEKDAYS for name in names):
            return f"每{'、'.join(WEEKDAY_NAMES[CRON_WEEKDAYS[name]] for name in names)} {clock}"
    elif weekday == "*" and month == "*" and day != "*" and clock:
        return f"每月 {day} 日 {clock}"
    return expr


def new_token() -> str:
    return secrets.token_urlsafe(32)


def compose_input(prompt: str, payload: Any = None) -> str:
    """Webhook 带来的数据拼在任务后面，模型据此决定这次要处理什么。"""
    if payload is None:
        return prompt
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text) > MAX_PAYLOAD_CHARS:
        text = text[:MAX_PAYLOAD_CHARS] + "\n…（数据过长，已截断）"
    return f"{prompt}\n\n---\n\n本次触发附带的数据：\n```json\n{text}\n```"


def fire(db, automation: Automation, *, text: str, trigger: str, sandbox: str, idempotency_key: str | None = None) -> tuple[Run, bool]:  # noqa: ANN001
    """触发一次运行：新建会话与运行并记到自动化名下。返回 (run, replayed)，入队由调用方完成。"""
    session = repo.create_session(
        db, tenant_id=automation.tenant_id, workspace_id=automation.workspace_id, owner_id=automation.owner_id,
        runtime=automation.runtime, title=f"自动 · {automation.name}"[:300], kind="task",
    )
    session.meta = {"automation_id": str(automation.id)}
    fingerprint = hashlib.sha256(json.dumps({"automation_id": str(automation.id), "input": text}, sort_keys=True).encode()).hexdigest()
    run, replayed = repo.create_run(
        db, session=session, owner_id=automation.owner_id, input=text, scenario=automation.scenario,
        sandbox=sandbox, idempotency_key=idempotency_key, fingerprint=fingerprint,
    )
    repo.set_run_meta(db, run.id, "automation", {"id": str(automation.id), "name": automation.name, "trigger": trigger})
    if not replayed:
        automation.last_run_at, automation.last_run_id, automation.run_count = datetime.now(timezone.utc), run.id, automation.run_count + 1
    return run, replayed


def recent_runs(db, tenant_id: str, automation_id: str, limit: int = 20) -> list[Run]:  # noqa: ANN001
    stmt = (
        select(Run).where(Run.tenant_id == uuid.UUID(tenant_id), Run.meta["automation"]["id"].astext == automation_id)
        .order_by(Run.created_at.desc()).limit(limit)
    )
    return list(db.execute(stmt).scalars().all())
