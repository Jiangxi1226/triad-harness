"""探针用 Mock LLM 启动器。"""

from __future__ import annotations

import threading

import uvicorn

from eco.common import wait_http


def start_mock(port: int):
    from mock_llm import app as mock_app

    server = uvicorn.Server(uvicorn.Config(mock_app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    if not wait_http(f"http://127.0.0.1:{port}/health", 20):
        raise RuntimeError("Mock LLM 启动失败")
    return server


def stop_mock(server) -> None:
    server.should_exit = True
