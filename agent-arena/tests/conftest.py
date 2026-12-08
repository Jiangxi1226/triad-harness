import os
import socket
import threading
import time
from urllib.parse import urlparse

import httpx
import pytest

import ports

MOCK = os.environ.get("MOCK_BASE", "http://127.0.0.1:8799").rstrip("/")
if MOCK.endswith("/v1"):
    MOCK = MOCK[:-3]


def _mock_ready() -> bool:
    try:
        return httpx.get(f"{MOCK}/health", timeout=1).status_code == 200
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture(scope="session", autouse=True)
def mock_server():
    """优先复用外部 Mock（容器/CI）；本地无服务时再拉起 uvicorn。"""
    if _mock_ready():
        yield
        return

    import uvicorn

    from mock_llm import app as mock_app

    parsed = urlparse(MOCK)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8799
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"外部 Mock 不可达：{MOCK}")

    server = uvicorn.Server(uvicorn.Config(mock_app, host=host, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(30):
        if _mock_ready():
            break
        time.sleep(0.2)
    if not _mock_ready():
        raise RuntimeError(f"Mock LLM 启动失败：{MOCK}")
    yield
    server.should_exit = True


@pytest.fixture(scope="session", autouse=True)
def office_mcp_server(mock_server):
    import office_mcp

    thread = threading.Thread(
        target=lambda: office_mcp.mcp.run(transport="http", host="127.0.0.1", port=ports.OFFICE_MCP, show_banner=False),
        daemon=True,
    )
    thread.start()
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", ports.OFFICE_MCP), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    yield


def _wait_port(port: int, tries: int = 60) -> None:
    for _ in range(tries):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)


@pytest.fixture(scope="session", autouse=True)
def corp_servers(mock_server):
    """企业工具模拟系统：HTTP 8802 + MCP 8803。"""
    import uvicorn

    import corp_mcp
    import corp_system

    server = uvicorn.Server(
        uvicorn.Config(corp_system.app, host="127.0.0.1", port=ports.CORP_HTTP, log_level="error")
    )
    threading.Thread(target=server.run, daemon=True).start()
    threading.Thread(
        target=lambda: corp_mcp.mcp.run(
            transport="http", host="127.0.0.1", port=ports.CORP_MCP, show_banner=False
        ),
        daemon=True,
    ).start()
    _wait_port(ports.CORP_HTTP)
    _wait_port(ports.CORP_MCP)
    yield
    server.should_exit = True
