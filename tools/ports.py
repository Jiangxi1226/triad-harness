"""本机 dev 启动端口解析。

Windows 开机后 Hyper-V / WSL 会随机保留一段 TCP 端口（netsh int ipv4 show excludedportrange），
固定端口可能被划进去，导致 bind 报 Permission denied（WinError 10013）。
这里在每次启动前统一探测：首选配置端口仍可用就固定用它；被系统保留或被其他进程占用时，
按 首选端口+1、+2… 的顺序选定一个可用端口，并把结果写入 .runtime/ports.json。
同一轮启动里的 PostgreSQL、API、Web、MCP 网关与 Worker 都通过环境变量读取同一份结果。
"""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / ".runtime" / "ports.json"
RUN_DIR = ROOT / ".runtime" / "run"
PG_DATA = ROOT / ".runtime" / "pgdata"

_OVERRIDE_KEYS = (
    "PLATFORM_DATABASE_URL",
    "PLATFORM_DATABASE_ADMIN_URL",
    "PLATFORM_API_PORT",
    "PLATFORM_WEB_PORT",
    "PLATFORM_MCP_GATEWAY_PORT",
    "PLATFORM_MCP_GATEWAY_URL",
    "PLATFORM_WORKER_LIVENESS_PORT",
    "VITE_API_PROXY",
)

# 端口键 -> services.py 的 PID 文件名；db 单独读 postmaster.pid
_PID_NAMES = {
    "api": "api",
    "web": "web",
    "mcp_gateway": "mcp-gateway",
    "worker_liveness": "worker",
}


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def can_bind(port: int, host: str = "127.0.0.1") -> bool:
    if not port or port <= 0 or port > 65535:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _pid_alive(pid: int, *, expect: str | None = None) -> bool:
    if not pid:
        return False
    try:
        import psutil

        proc = psutil.Process(pid)
        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if expect and expect not in (proc.name() or "").lower():
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _ours(key: str, port: int) -> bool:
    """该端口是否正由本项目上一轮启动的进程持有。"""
    if not port:
        return False
    if key == "db":
        try:
            pid = int((PG_DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0].strip())
        except (OSError, ValueError, IndexError):
            return False
        return _pid_alive(pid, expect="postgres")
    name = _PID_NAMES.get(key)
    if not name:
        return False
    try:
        pid = int((RUN_DIR / f"{name}.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return _pid_alive(pid)


def _with_port(url: str, port: int) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    userinfo, sep, _ = parts.netloc.rpartition("@")
    netloc = (userinfo + sep if sep else "") + f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _preferred() -> tuple[dict[str, int], dict[str, str]]:
    """从 .env / 默认配置读取首选端口；临时去掉上次注入的覆盖变量避免自己污染自己。"""
    saved = {key: os.environ.pop(key) for key in _OVERRIDE_KEYS if key in os.environ}
    try:
        for path in (str(ROOT), str(ROOT / "packages" / "core")):
            if path not in sys.path:
                sys.path.insert(0, path)
        from agentplatform.config import get_settings  # noqa: PLC0415

        get_settings.cache_clear()
        settings = get_settings()
        preferred = {
            "db": urlsplit(settings.database_admin_url).port or 5432,
            "api": settings.api_port,
            "web": settings.web_port,
            "mcp_gateway": settings.mcp_gateway_port,
            "worker_liveness": settings.worker_liveness_port,
        }
        base = {
            "database_url": settings.database_url,
            "database_admin_url": settings.database_admin_url,
            "mcp_gateway_url": settings.mcp_gateway_url,
        }
        return preferred, base
    finally:
        for key, value in saved.items():
            os.environ[key] = value


def _apply(resolved: dict[str, int], base: dict[str, str]) -> None:
    os.environ["PLATFORM_DATABASE_URL"] = _with_port(base["database_url"], resolved["db"])
    os.environ["PLATFORM_DATABASE_ADMIN_URL"] = _with_port(base["database_admin_url"], resolved["db"])
    os.environ["PLATFORM_API_PORT"] = str(resolved["api"])
    os.environ["PLATFORM_WEB_PORT"] = str(resolved["web"])
    os.environ["PLATFORM_MCP_GATEWAY_PORT"] = str(resolved["mcp_gateway"])
    os.environ["PLATFORM_MCP_GATEWAY_URL"] = _with_port(base["mcp_gateway_url"], resolved["mcp_gateway"])
    os.environ["PLATFORM_WORKER_LIVENESS_PORT"] = str(resolved["worker_liveness"])
    os.environ["VITE_API_PROXY"] = f"http://127.0.0.1:{resolved['api']}"
    try:
        from agentplatform.config import get_settings  # noqa: PLC0415

        get_settings.cache_clear()
    except Exception:  # noqa: BLE001
        pass


def resolve_and_apply(*, persist: bool = True) -> tuple[dict[str, int], dict[str, int]]:
    """解析全部本机端口并写入环境变量；返回 (实际使用端口, 首选端口)。"""
    preferred, base = _preferred()
    try:
        previous = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(previous, dict):
            previous = {}
    except (OSError, ValueError):
        previous = {}

    resolved: dict[str, int] = {}
    taken: set[int] = set()
    for key, pref in preferred.items():
        if key == "worker_liveness" and not pref:
            resolved[key] = 0
            continue
        prev = previous.get(key)
        prev = int(prev) if isinstance(prev, (int, float, str)) and str(prev).isdigit() else None
        if prev and prev not in taken and _ours(key, prev):
            port = prev
        elif pref and pref not in taken and (_ours(key, pref) or can_bind(pref)):
            port = pref
        else:
            port = None
            # 同一轮里已落盘过的备选端口仍可用则沿用，否则顺序探测相邻可用端口
            if prev and prev not in taken and can_bind(prev):
                port = prev
            else:
                for delta in range(1, 200):
                    candidate = pref + delta
                    if candidate in taken or candidate > 65535:
                        continue
                    if can_bind(candidate):
                        port = candidate
                        break
            if port is None:
                raise RuntimeError(f"无法为 {key} 找到可用端口（首选 {pref} 被系统保留或占用）")
        resolved[key] = port
        taken.add(port)

    _apply(resolved, base)
    if persist:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(resolved, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
    return resolved, preferred
