"""跨平台运行时辅助：psycopg 的异步连接在 Windows 上需要 SelectorEventLoop。"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Coroutine
from typing import Any


def use_selector_loop() -> None:
    """让后续 new_event_loop() 创建 SelectorEventLoop（uvicorn / asyncio.run 共用）。"""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    if os.name == "nt":
        return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coro)
