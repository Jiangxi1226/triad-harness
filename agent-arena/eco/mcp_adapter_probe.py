"""langchain-mcp-adapters 探针：用标准适配器接入 corp MCP 并调用 CRM 工具。"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import NO_PROXY, OUT, free_port, tail, write  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = "langchain_integrations"


def start_mcp(port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({"CORP_MCP_PORT": str(port), "NO_PROXY": NO_PROXY, "no_proxy": NO_PROXY, "PYTHONIOENCODING": "utf-8"})
    OUT.mkdir(parents=True, exist_ok=True)
    log = open(OUT / "mcp_adapter_server.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "corp_mcp"],
        cwd=str(ROOT),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def tcp_ready(port: int, timeout: float = 30.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


async def probe(port: int) -> dict:
    from langchain_mcp_adapters.client import MultiServerMCPClient

    client = MultiServerMCPClient(
        {"corp": {"transport": "streamable_http", "url": f"http://127.0.0.1:{port}/mcp"}}
    )
    tools = await client.get_tools()
    names = sorted(t.name for t in tools)
    crm = next(t for t in tools if t.name.endswith("crm_get_customer"))
    result = await crm.ainvoke({"customer_id": "C001"})
    return {"tool_count": len(tools), "tools": names, "crm_result": result}


def main() -> int:
    port = free_port()
    proc = start_mcp(port)
    try:
        if not tcp_ready(port):
            log_path = OUT / "mcp_adapter_server.log"
            output = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
            write(KEY, "blocked", error="corp MCP 未就绪", port=port, output=tail(output))
            return 1
        data = asyncio.run(asyncio.wait_for(probe(port), timeout=90))
        blob = json.dumps(data["crm_result"], ensure_ascii=False, default=str)
        ok = "华东制造集团" in blob and data["tool_count"] >= 4
        write(
            KEY,
            "pass" if ok else "partial",
            adapter="langchain-mcp-adapters",
            transport="streamable_http",
            port=port,
            **data,
        )
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}", port=port)
        return 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
