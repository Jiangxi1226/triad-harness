"""执行器入口：python -m apps.worker [--concurrency 2] [--once]"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
from typing import Any


def _serve_liveness(port: int) -> None:
    """在独立端口上提供一个只返回存活的探活地址，供进程管理脚本判断就绪。"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = b'{"ok": true, "service": "worker"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # 探活请求不写访问日志

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="liveness").start()


async def _run(args: argparse.Namespace) -> None:
    import asyncio

    from apps.worker.tasks import _reclaim_zombie_runs, app

    try:
        await asyncio.to_thread(_reclaim_zombie_runs)
    except Exception:  # noqa: BLE001 - 启动回收失败不能阻止 worker 启动
        logging.getLogger(__name__).warning("启动时回收僵尸运行失败", exc_info=True)
    queues = [q.strip() for q in args.queues.split(",") if q.strip()]
    async with app.open_async():
        await app.run_worker_async(
            concurrency=args.concurrency,
            queues=queues,
            wait=not args.once,
            name=f"worker-{os.getpid()}",
            install_signal_handlers=os.name != "nt",
            shutdown_graceful_timeout=30,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Agent 平台执行器（procrastinate worker）")
    parser.add_argument("--concurrency", type=int, default=None, help="并发作业数，默认取 PLATFORM_WORKER_CONCURRENCY")
    parser.add_argument("--queues", default="runs,control")
    parser.add_argument("--once", action="store_true", help="处理完当前队列后退出（测试用）")
    parser.add_argument("--liveness-port", type=int, default=None, help="探活端口，0 表示关闭")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from agentplatform.compat import run_async
    from agentplatform.config import get_settings

    settings = get_settings()
    args.concurrency = args.concurrency or settings.worker_concurrency
    port = args.liveness_port if args.liveness_port is not None else settings.worker_liveness_port
    if port > 0:
        _serve_liveness(port)
    run_async(_run(args))


if __name__ == "__main__":
    sys.exit(main())
