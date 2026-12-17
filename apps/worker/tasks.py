"""procrastinate 任务定义。API 与 Worker 共用同一个 App 实例定义。"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, text, update

from agentplatform import repo
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.contracts import TERMINAL_RUN_STATUSES
from agentplatform.db import db_session
from agentplatform.models import Approval, Artifact, Automation, IdempotencyKey, Run, Session, SessionFile
from agentplatform.queue import CONTROL_QUEUE, RUNS_QUEUE, enqueue_async, get_queue_app
from agentplatform.storage import build_store

from apps.worker import executor

logger = logging.getLogger(__name__)

app = get_queue_app()
BATCH = 500


@app.task(queue=RUNS_QUEUE, pass_context=True, retry=False)
async def start_run(context, run_id: str) -> None:  # noqa: ANN001, RUF029
    """启动一次运行（也负责 worker 中断后的续跑）。阻塞部分放到线程里，事件循环保持可响应。"""
    await asyncio.to_thread(executor.run_job, run_id, "start", job_id=context.job.id)


@app.task(queue=RUNS_QUEUE, pass_context=True, retry=False)
async def chat_turn(context, run_id: str) -> None:  # noqa: ANN001, RUF029
    await asyncio.to_thread(executor.run_job, run_id, "start", job_id=context.job.id)


@app.task(queue=RUNS_QUEUE, pass_context=True, retry=False)
async def approve_run(context, run_id: str) -> None:  # noqa: ANN001, RUF029
    await asyncio.to_thread(executor.run_job, run_id, "approve", job_id=context.job.id)


@app.task(queue=RUNS_QUEUE, pass_context=True, retry=False)
async def reject_run(context, run_id: str) -> None:  # noqa: ANN001, RUF029
    await asyncio.to_thread(executor.run_job, run_id, "reject", job_id=context.job.id)


# ---------------------------------------------------------------- 控制队列：巡检


def _prune_workspaces() -> int:
    """清理已结束运行的本机工作区目录。"""
    settings = get_settings()
    root = settings.workspace_root
    if not root.is_dir():
        return 0
    cutoff = time.time() - settings.workspace_retention_hours * 3600
    with db_session(admin=True) as db:
        ids = [
            (str(r.tenant_id), str(r.session_id), str(r.id))
            for r in db.execute(
                select(Run.tenant_id, Run.session_id, Run.id)
                .where(Run.status.in_([s for s in TERMINAL_RUN_STATUSES]), Run.finished_at.is_not(None))
            ).all()
        ]
    removed = 0
    for tenant_id, session_id, run_id in ids:
        path = root / tenant_id / session_id / run_id
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def _expire_approvals() -> int:
    """超时未决的审批：审批置为过期，运行以 expired 结束，并落事件与审计。"""
    now = datetime.now(timezone.utc)
    expired = 0
    with db_session(admin=True) as db:
        pending = db.execute(
            select(Approval).where(Approval.status == "pending", Approval.expires_at.is_not(None), Approval.expires_at < now)
        ).scalars().all()
        for approval in pending:
            tid, rid = str(approval.tenant_id), str(approval.run_id)
            repo.decide_approval(db, tenant_id=tid, approval_id=str(approval.id), decision="expired", decided_by=None)
            run = repo.get_run(db, tid, rid)
            if run is not None and run.status == "waiting_approval":
                repo.set_run_status(db, rid, "expired", error="审批超时未处理，运行已结束", finished=True)
            repo.append_event(
                db, run_id=rid, tenant_id=tid, session_id=str(approval.session_id), kind="approval", agent="system",
                title="审批超时", body="超过审批时限仍未处理，运行已结束", data={"approval_id": str(approval.id), "status": "expired"},
                ts=time.time(),
            )
            audit(db, tenant_id=tid, action="approval.expired", resource_type="approval", resource_id=str(approval.id),
                  actor_type="worker", detail={"run_id": rid, "expires_at": approval.expires_at.isoformat()})
            expired += 1
    return expired


def _close_orphan_approvals() -> int:
    """运行已结束却仍待处理的审批（worker 崩溃、被取消等来不及收尾的情况）：置为已关闭并落事件。"""
    closed = 0
    with db_session(admin=True) as db:
        orphans = db.execute(
            select(Approval).where(Approval.status == "pending")
            .join(Run, Run.id == Approval.run_id)
            .where(Run.status.in_([s for s in TERMINAL_RUN_STATUSES]))
        ).scalars().all()
        for approval in orphans:
            tid, rid = str(approval.tenant_id), str(approval.run_id)
            run_status = db.execute(select(Run.status).where(Run.id == approval.run_id)).scalar_one()
            repo.decide_approval(db, tenant_id=tid, approval_id=str(approval.id), decision="cancelled", decided_by=None,
                                 note=f"所属运行已结束（{run_status}），审批自动关闭")
            repo.append_event(
                db, run_id=rid, tenant_id=tid, session_id=str(approval.session_id), kind="approval", agent="system",
                title="审批已自动关闭", body=approval.title, data={"approval_id": str(approval.id), "status": "cancelled"},
                ts=time.time(),
            )
            audit(db, tenant_id=tid, action="approval.cancelled", resource_type="approval", resource_id=str(approval.id),
                  actor_type="worker", detail={"run_id": rid, "run_status": run_status})
            closed += 1
    return closed


def _finalize_cancelled_runs() -> int:
    """已请求取消但宽限期内仍未收尾的运行：强制置为 cancelled。

    正常取消由执行器在数秒内收尾；worker 崩溃或运行时线程卡死时没人做这一步，
    运行会永远停在 running，这里兜底（取消时间缺失的也视为可强制结束）。
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=60)
    finished = 0
    with db_session(admin=True) as db:
        rows = db.execute(
            select(Run.id, Run.tenant_id, Run.session_id, Run.meta)
            .where(Run.status == "running", Run.cancel_requested.is_(True))
        ).all()
        for row in rows:
            requested_at = (row.meta or {}).get("cancel_requested_at")
            if requested_at:
                try:
                    if datetime.fromisoformat(str(requested_at)) > cutoff:
                        continue
                except ValueError:
                    pass
            run_id, tenant_id, session_id = str(row.id), str(row.tenant_id), str(row.session_id)
            repo.set_run_status(db, run_id, "cancelled", finished=True)
            repo.append_event(
                db, run_id=run_id, tenant_id=tenant_id, session_id=session_id, kind="status", agent="system",
                title="运行已取消", body="停止请求已强制生效（执行进程未在宽限期内收尾）",
                data={"forced": True}, ts=time.time(),
            )
            audit(db, tenant_id=tenant_id, action="run.cancel", resource_type="run", resource_id=run_id,
                  actor_type="worker", detail={"forced": True})
            finished += 1
    return finished


def _reclaim_zombie_runs() -> int:
    """回收执行进程异常中断（worker 崩溃/重启）遗留的 running 运行。

    判定条件：运行开始时间早于最大预算 + 宽限期，且最近 5 分钟没有任何事件心跳。
    被回收的运行落成 error 并写明原因，同时关闭仍挂起的审批，避免任务永久悬挂。
    """
    from sqlalchemy import func

    from agentplatform.models import RunEvent

    settings = get_settings()
    grace = max(600, int(max(settings.max_run_seconds, settings.office_max_run_seconds)) + 300)
    now_dt = datetime.now(timezone.utc)
    cutoff = now_dt - timedelta(seconds=grace)
    now_ts = time.time()
    reclaimed = 0
    with db_session(admin=True) as db:
        rows = db.execute(
            select(Run.id, Run.tenant_id, Run.session_id, Run.started_at)
            .where(Run.status == "running", Run.cancel_requested.is_not(True))
        ).all()
        for row in rows:
            started = row.started_at
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if started is not None and started > cutoff:
                continue
            last_ts = db.execute(select(func.max(RunEvent.ts)).where(RunEvent.run_id == row.id)).scalar()
            if last_ts is not None and now_ts - float(last_ts) < 300:
                continue
            run_id, tenant_id, session_id = str(row.id), str(row.tenant_id), str(row.session_id)
            message = "执行进程异常中断（worker 崩溃或重启），运行已自动回收"
            repo.set_run_status(db, run_id, "error", error=message, finished=True)
            repo.close_pending_approvals(db, tenant_id=tenant_id, run_id=run_id, note="运行异常中断，审批自动关闭")
            repo.append_event(
                db, run_id=run_id, tenant_id=tenant_id, session_id=session_id, kind="error",
                agent="system", title="运行已回收", body=message, data={"reclaimed": True}, ts=now_ts,
            )
            audit(db, tenant_id=tenant_id, action="run.reclaimed", resource_type="run", resource_id=run_id,
                  actor_type="worker", detail={"reason": "zombie_running"})
            reclaimed += 1
    return reclaimed


def _fire_due_automations() -> list[str]:
    """到点的定时计划：各触发一次运行并推算下一次时间。行锁保证多副本下不会重复触发；返回待入队的运行 id。"""
    from agentplatform import automations

    settings = get_settings()
    now = datetime.now(timezone.utc)
    run_ids: list[str] = []
    with db_session(admin=True) as db:
        due = db.execute(
            select(Automation).where(Automation.enabled.is_(True), Automation.schedule.is_not(None), Automation.next_run_at <= now)
            .with_for_update(skip_locked=True)
        ).scalars().all()
        for auto in due:
            auto.next_run_at = automations.next_run(auto.schedule, now)
            if repo.budget_exhausted(db, str(auto.tenant_id)):
                logger.warning("自动化「%s」所在租户本月预算已用完，跳过触发", auto.name)
                continue
            run, replayed = automations.fire(db, auto, text=auto.prompt, trigger="schedule", sandbox=settings.sandbox_backend.value)
            if not replayed:
                run_ids.append(str(run.id))
                audit(db, tenant_id=str(auto.tenant_id), action="automation.trigger", resource_type="automation", resource_id=str(auto.id),
                      actor_type="worker", detail={"run_id": str(run.id), "trigger": "schedule"})
    return run_ids


def _prune_rows() -> int:
    """幂等键与已过期的令牌撤销记录的例行清理（审计与工具调用记录不在清理范围内）。"""
    now = datetime.now(timezone.utc)
    with db_session(admin=True) as db:
        old_keys = db.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at < now - timedelta(days=7))).rowcount
        old_tokens = repo.prune_revoked_tokens(db, now)
    return int(old_keys or 0) + int(old_tokens or 0)


def _apply_retention() -> dict[str, int]:
    """数据保留策略：过期的快照、产物、上传文件从对象存储删除；过期的月度事件分区整表删除。

    跨租户执行，使用迁移账号。审计记录与工具调用记录永不清理。
    """
    settings = get_settings()
    store = build_store()
    now = datetime.now(timezone.utc)
    counts = {"snapshots": 0, "artifacts": 0, "files": 0, "partitions": 0}
    with db_session(admin=True) as db:
        if settings.snapshot_retention_days > 0:
            cutoff = now - timedelta(days=settings.snapshot_retention_days)
            rows = db.execute(
                select(Session.id, Session.snapshot_key).where(Session.snapshot_key.is_not(None), Session.updated_at < cutoff)
            ).all()
            for session_id, key in rows:
                store.delete(key)
                counts["snapshots"] += 1
            for offset in range(0, len(rows), BATCH):
                db.execute(update(Session).where(Session.id.in_([r[0] for r in rows[offset:offset + BATCH]])).values(snapshot_key=None))

        if settings.artifact_retention_days > 0:
            cutoff = now - timedelta(days=settings.artifact_retention_days)
            run_ids = db.execute(select(Run.id).where(Run.finished_at.is_not(None), Run.finished_at < cutoff)).scalars().all()
            for offset in range(0, len(run_ids), BATCH):
                chunk = run_ids[offset:offset + BATCH]
                keys = db.execute(select(Artifact.storage_key).where(Artifact.run_id.in_(chunk))).scalars().all()
                for key in keys:
                    store.delete(key)
                db.execute(delete(Artifact).where(Artifact.run_id.in_(chunk)))
                counts["artifacts"] += len(keys)
            files = db.execute(
                select(SessionFile.id, SessionFile.storage_key).where(SessionFile.created_at < cutoff)
            ).all()
            for _, key in files:
                store.delete(key)
                counts["files"] += 1
            for offset in range(0, len(files), BATCH):
                db.execute(delete(SessionFile).where(SessionFile.id.in_([r[0] for r in files[offset:offset + BATCH]])))

        if settings.event_retention_months > 0:
            year, month = now.year, now.month - settings.event_retention_months
            while month < 1:
                year, month = year - 1, month + 12
            boundary = f"{year:04d}_{month:02d}"
            names = db.execute(text(
                "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "WHERE i.inhparent = 'public.run_events'::regclass"
            )).scalars().all()
            for name in names:
                suffix = name.removeprefix("run_events_")
                # 分区名由迁移程序生成（YYYY_MM）；校验格式后才拼进 DDL
                if len(suffix) == 7 and suffix[:4].isdigit() and suffix[5:].isdigit() and suffix < boundary:
                    db.execute(text(f'DROP TABLE public."run_events_{suffix}"'))
                    counts["partitions"] += 1
    return counts


@app.periodic(cron="* * * * *", queue=CONTROL_QUEUE, periodic_id="minute-tick")
@app.task(queue=CONTROL_QUEUE, retry=False)
async def minute_tick(timestamp: int) -> None:  # noqa: ANN001, ARG001
    """每分钟一次：到点的自动化触发、审批超时与收尾。"""
    try:
        for run_id in await asyncio.to_thread(_fire_due_automations):
            await enqueue_async("start", run_id)
    except Exception:  # noqa: BLE001
        logger.exception("自动化定时触发失败")
    for step in (_expire_approvals, _close_orphan_approvals, _finalize_cancelled_runs, _reclaim_zombie_runs):
        try:
            result = await asyncio.to_thread(step)
        except Exception:  # noqa: BLE001 - 巡检失败不影响其他步骤，下一轮再试
            logger.exception("巡检步骤失败：%s", step.__name__)
            continue
        logger.info("巡检 %s：%s", step.__name__, result)


@app.periodic(cron="17 */6 * * *", queue=CONTROL_QUEUE, periodic_id="housekeeping")
@app.task(queue=CONTROL_QUEUE, retry=False)
async def housekeeping(timestamp: int) -> None:  # noqa: ANN001, ARG001
    """每 6 小时一次：工作区清理、行清理、数据保留。"""
    for step in (_prune_workspaces, _prune_rows, _apply_retention):
        try:
            result = await asyncio.to_thread(step)
        except Exception:  # noqa: BLE001 - 巡检失败不影响其他步骤，下一轮再试
            logger.exception("巡检步骤失败：%s", step.__name__)
            continue
        logger.info("巡检 %s：%s", step.__name__, result)
