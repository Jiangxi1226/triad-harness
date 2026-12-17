"""控制面入口：python -m apps.api            启动 API 服务
                 python -m apps.api db-setup 运维子命令（见 cli.py）
"""

from __future__ import annotations

import argparse
import sys

CLI_COMMANDS = ("db-setup", "store-setup", "seed", "create-tenant", "create-user", "genkey", "check")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in CLI_COMMANDS:
        from apps.api.cli import main as cli_main

        return cli_main(argv)

    parser = argparse.ArgumentParser(prog="apps.api", description="Agent 平台控制面")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--reload", action="store_true", help="代码变更自动重启（仅开发）")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    import uvicorn

    from agentplatform.compat import use_selector_loop
    from agentplatform.config import get_settings

    use_selector_loop()  # psycopg 异步连接（SSE 的 LISTEN）在 Windows 上需要 SelectorEventLoop
    settings = get_settings()
    port = args.port or settings.api_port
    uvicorn.run("apps.api.main:app", host=args.host, port=port, reload=args.reload, log_level=args.log_level,
                timeout_keep_alive=65, workers=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
