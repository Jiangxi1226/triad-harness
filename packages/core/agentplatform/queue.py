"""队列：PostgreSQL 上的 procrastinate。API 进程只负责入队，Worker 进程消费。"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any

from .config import get_settings

RUNS_QUEUE = "runs"
CONTROL_QUEUE = "control"

TASKS = {
    "start": "apps.worker.tasks.start_run",
    "chat": "apps.worker.tasks.chat_turn",
    "approve": "apps.worker.tasks.approve_run",
    "reject": "apps.worker.tasks.reject_run",
}

_sync_open = False
_open_lock = threading.Lock()


@lru_cache(maxsize=1)
def get_queue_app() -> Any:
    import procrastinate

    settings = get_settings()
    connector = procrastinate.PsycopgConnector(
        conninfo=settings.psycopg_dsn(),
        min_size=1,
        max_size=max(4, settings.db_pool_size),
    )
    return procrastinate.App(
        connector=connector,
        import_paths=["apps.worker.tasks"],
        worker_defaults={
            "listen_notify": True,
            "fetch_job_polling_interval": 2.0,
            "update_heartbeat_interval": 10.0,
            "stalled_worker_timeout": 60.0,
        },
    )


def enqueue(action: str, run_id: str) -> int:
    """同步入队（在 API 的线程池里调用），返回作业 id。同一运行的作业互斥。"""
    if action not in TASKS:
        raise ValueError(f"未知动作：{action}")
    global _sync_open
    app = get_queue_app()
    if not _sync_open:
        with _open_lock:
            if not _sync_open:
                app.open()  # 同步连接池，进程生命周期内保持打开
                _sync_open = True
    return int(app.configure_task(TASKS[action], queue=RUNS_QUEUE, lock=f"run:{run_id}").defer(run_id=str(run_id)))


async def enqueue_async(action: str, run_id: str) -> int:
    """Worker 进程内的入队（定时触发用）：复用 worker 已打开的异步连接池。"""
    if action not in TASKS:
        raise ValueError(f"未知动作：{action}")
    job = await get_queue_app().configure_task(TASKS[action], queue=RUNS_QUEUE, lock=f"run:{run_id}").defer_async(run_id=str(run_id))
    return int(job.id)


def apply_queue_schema() -> None:
    """由迁移账号建 procrastinate 自己的表（在 Alembic 之后执行；已存在则跳过）。"""
    import psycopg
    import procrastinate

    settings = get_settings()
    with psycopg.connect(settings.psycopg_dsn(admin=True), autocommit=True) as conn:
        exists = conn.execute("SELECT to_regclass('public.procrastinate_jobs')").fetchone()[0]
    if exists:
        return
    connector = procrastinate.PsycopgConnector(conninfo=settings.psycopg_dsn(admin=True), min_size=1, max_size=2)
    app = procrastinate.App(connector=connector, import_paths=["apps.worker.tasks"])

    async def _apply() -> None:
        async with app.open_async():
            await app.schema_manager.apply_schema_async()

    from .compat import run_async

    run_async(_apply())


def queue_stats(admin_url: str) -> dict[str, Any]:
    """队列与 worker 心跳（运维页面用）。"""
    import psycopg
    from datetime import timezone, datetime

    with psycopg.connect(admin_url.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT queue_name, status, count(*) FROM procrastinate_jobs GROUP BY 1, 2 ORDER BY 1, 2")
            jobs = [{"queue": q, "status": s, "count": n} for q, s, n in cur.fetchall()]
            cur.execute("SELECT id, last_heartbeat FROM procrastinate_workers ORDER BY last_heartbeat DESC LIMIT 20")
            now = datetime.now(timezone.utc)
            workers = [
                {"name": str(i), "last_heartbeat": h.isoformat() if h else None,
                 "alive": bool(h and (now - h).total_seconds() < 60)}
                for i, h in cur.fetchall()
            ]
    return {"jobs": jobs, "workers": workers}
