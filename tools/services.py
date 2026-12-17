"""dev 档本机进程管理：启动 / 停止 / 状态 / 日志。bootstrap.ps1 与 bootstrap.sh 共用。

进程以脱离控制台的方式驻留（父脚本退出后继续运行），日志写 .runtime/logs/<name>.log，
PID 写 .runtime/run/<name>.pid。端口以配置为准（.env 里的 PLATFORM_* 变量）。

  python tools/services.py start [name ...]     默认启动全部（mock-llm mcp-gateway worker api web）
  python tools/services.py stop [name ...]      默认停止全部
  python tools/services.py restart [name ...]
  python tools/services.py status
  python tools/services.py logs <name> [-f]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages" / "core"))
sys.path.insert(0, str(ROOT / "tools"))

# 启动前统一解析端口：首选端口被 Windows 保留或被占用时自动切换到相邻可用端口，
# 并把结果注入环境变量，保证 spec() / 数据库 / 前端代理使用同一套端口。
import ports  # noqa: E402

ports.resolve_and_apply()

from agentplatform.config import get_settings  # noqa: E402

RUN_DIR = ROOT / ".runtime" / "run"
LOG_DIR = ROOT / ".runtime" / "logs"
ORDER = ("mock-llm", "mcp-gateway", "worker", "api", "web")
START_TIMEOUT = {"mock-llm": 30, "web": 90, "worker": 30, "mcp-gateway": 120, "api": 90}


def _port(url: str, default: int) -> int:
    return urlsplit(url).port or default


def spec(name: str) -> dict[str, Any]:
    """单个服务的启动命令、端口与健康检查地址。"""
    settings = get_settings()
    py = sys.executable
    arena = str(ROOT / "agent-arena")
    definitions: dict[str, dict[str, Any]] = {
        "mock-llm": {
            "cmd": [py, "-m", "uvicorn", "mock_llm:app", "--app-dir", arena, "--host", "127.0.0.1",
                    "--port", str(settings.mock_llm_port), "--log-level", "warning"],
            "port": settings.mock_llm_port, "ready": f"http://127.0.0.1:{settings.mock_llm_port}/health",
        },
        "mcp-gateway": {
            "cmd": [py, str(ROOT / "services" / "mcp-gateway" / "app.py"), "--log-level", "warning"],
            "port": settings.mcp_gateway_port, "ready": f"http://127.0.0.1:{settings.mcp_gateway_port}/healthz",
        },
        "worker": {
            "cmd": [py, "-m", "apps.worker", "--concurrency", str(settings.worker_concurrency), "--log-level", "WARNING"],
            "port": settings.worker_liveness_port,
            "ready": f"http://127.0.0.1:{settings.worker_liveness_port}/healthz",
        },
        "api": {
            "cmd": [py, "-m", "apps.api", "--port", str(settings.api_port), "--log-level", "warning"],
            "port": settings.api_port, "ready": f"http://127.0.0.1:{settings.api_port}/v1/readyz",
        },
        # 直接用 node 跑 vite（等价于 npm run dev），不经过 shell：Windows 上无需 cmd.exe，两平台同一条命令
        "web": {
            "cmd": [shutil.which("node") or "node", str(ROOT / "apps" / "web" / "node_modules" / "vite" / "bin" / "vite.js"),
                    "--host", "127.0.0.1", "--port", str(settings.web_port), "--strictPort"],
            "cwd": ROOT / "apps" / "web", "port": settings.web_port,
            "ready": f"http://127.0.0.1:{settings.web_port}/",
        },
    }
    return definitions[name]


# ---------------------------------------------------------------- 进程与端口


def _detach_flags() -> dict[str, Any]:
    """让子进程脱离当前作业对象，并给 Windows 服务一个隐藏控制台。

    隐藏控制台很重要：Vite/esbuild、Worker 的沙箱命令等子进程会继承它，
    否则从无控制台的父进程启动时，Windows 会给每个子进程弹出一个 cmd 窗口。
    """
    if os.name == "nt":
        return {"creationflags": 0x01000000 | 0x08000000 | 0x00000200}  # BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    return {"start_new_session": True}


def pid_file(name: str) -> Path:
    return RUN_DIR / f"{name}.pid"


def read_pid(name: str) -> int | None:
    try:
        return int(pid_file(name).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def process_alive(pid: int | None) -> bool:
    if pid is None:
        return False
    import psutil

    try:
        return psutil.Process(pid).is_running() and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def url_ok(url: str) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return 200 <= resp.status < 500
    except Exception:  # noqa: BLE001
        return False


def state(name: str) -> str:
    """running / starting / stopped / orphan（端口被别的进程占用）。"""
    alive = process_alive(read_pid(name))
    if alive:
        return "running"
    return "orphan" if port_open(spec(name)["port"]) else "stopped"


# ---------------------------------------------------------------- 动作


def ensure_database() -> None:
    """api/worker 的就绪检查依赖数据库；机器重启后自动在同一端口拉起本地数据库。"""
    db_port = _port(get_settings().database_admin_url, 5432)
    if port_open(db_port):
        return
    try:
        import dev_up  # noqa: PLC0415

        dev_up.start_postgres()
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"数据库未就绪且自动启动失败：{exc}") from exc


def _service_env() -> dict[str, str]:
    """子进程环境：输出统一 UTF-8；虚拟环境的可执行目录放在 PATH 最前。

    Agent 在本机沙箱里直接敲 python / pip 时拿的是这个 PATH——不前置的话，精简的 Linux 上没有 python 命令，
    Windows 上会落到系统解释器而不是本项目的。
    """
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return {**env, "PATH": str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")}


def start_one(name: str, *, wait: bool = True) -> str:
    current = state(name)
    if current == "running":
        return "running"
    if current == "orphan":
        # 端口被没有 PID 记录的进程占用：如果是本服务且健康检查通过，直接沿用，
        # 避免上次异常退出留下进程时整个 start-dev 启动失败。
        ready = spec(name).get("ready")
        if ready and url_ok(ready):
            return "running (external)"
        raise SystemExit(f"{name}：端口 {spec(name)['port']} 已被其他进程占用（没有本工具记录的 PID），请先释放该端口")
    info = spec(name)
    if info.get("cwd") and not (info["cwd"] / "node_modules").is_dir():
        raise SystemExit(f"{name}：缺少依赖，请先在 {info['cwd']} 执行 npm install")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{name}.log"
    with log_path.open("ab") as out:
        out.write(f"\n===== start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
        out.flush()
        proc = subprocess.Popen(
            info["cmd"], cwd=str(info.get("cwd") or ROOT), env=_service_env(),
            stdin=subprocess.DEVNULL, stdout=out, stderr=out, **_detach_flags(),
        )
    pid_file(name).write_text(str(proc.pid), encoding="utf-8")
    if not wait:
        return "started"
    limit = START_TIMEOUT.get(name, 60)
    deadline = time.monotonic() + limit
    ready = info.get("ready")
    while time.monotonic() < deadline:
        if ready and url_ok(ready):
            return "started"
        if not ready and port_open(info["port"]):
            return "started"
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
            raise SystemExit(f"{name}：进程已退出（exit={proc.returncode}），日志末尾：\n{tail}")
        time.sleep(0.5)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
    raise SystemExit(f"{name}：未在 {limit}s 内就绪，日志末尾：\n{tail}")


def stop_one(name: str) -> str:
    import psutil

    pid = read_pid(name)
    if not process_alive(pid):
        pid_file(name).unlink(missing_ok=True)
        return "stopped" if not port_open(spec(name)["port"]) else "orphan"
    assert pid is not None
    try:
        parent = psutil.Process(pid)
        targets = parent.children(recursive=True) + [parent]
        for proc in targets:
            try:
                proc.terminate()
            except psutil.Error:
                continue
        _, alive = psutil.wait_procs(targets, timeout=10)
        for proc in alive:
            try:
                proc.kill()
            except psutil.Error:
                continue
    except psutil.Error:
        pass
    pid_file(name).unlink(missing_ok=True)
    for _ in range(20):
        if not port_open(spec(name)["port"]):
            break
        time.sleep(0.25)
    return "stopped"


def show_status(names: list[str]) -> dict[str, Any]:
    rows = {}
    for name in names:
        info = spec(name)
        current = state(name)
        rows[name] = {
            "state": current, "pid": read_pid(name) if current == "running" else None, "port": info["port"],
            "ready": info.get("ready"), "healthy": url_ok(info["ready"]) if info.get("ready") and current == "running" else None,
        }
    return rows


def print_status(names: list[str]) -> None:
    rows = show_status(names)
    print(f"{'服务':14s} {'状态':9s} {'PID':>7s} {'端口':>6s}  健康检查")
    for name, row in rows.items():
        health = "-" if row["healthy"] is None else ("ok" if row["healthy"] else "FAIL")
        print(f"{name:14s} {row['state']:9s} {str(row['pid'] or '-'):>7s} {row['port']:>6d}  {health}  {row['ready'] or ''}")
    if all(row["state"] == "stopped" for row in rows.values()):
        print("（全部已停止）")


def tail_log(name: str, follow: bool) -> None:
    path = LOG_DIR / f"{name}.log"
    if not path.is_file():
        raise SystemExit(f"没有日志：{path}")
    with path.open("rb") as fh:
        lines = fh.readlines()[-200:]
        for line in lines:
            sys.stdout.write(line.decode("utf-8", errors="replace"))
        sys.stdout.flush()
        if not follow:
            return
        while True:
            line = fh.readline()
            if line:
                sys.stdout.write(line.decode("utf-8", errors="replace"))
                sys.stdout.flush()
            else:
                time.sleep(0.5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="dev 档本机进程管理")
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "logs", "json", "db"])
    parser.add_argument("names", nargs="*", help=f"服务名，缺省为全部：{' '.join(ORDER)}")
    parser.add_argument("-f", "--follow", action="store_true", help="logs：持续跟踪")
    parser.add_argument("--no-wait", action="store_true", help="start：不等待就绪")
    args = parser.parse_args(argv)
    unknown = [n for n in args.names if n not in ORDER]
    if unknown:
        raise SystemExit(f"未知服务：{unknown}（可选：{' '.join(ORDER)}）")
    if args.action == "db":
        ensure_database()
        print(f"[services] 数据库已就绪（{_port(get_settings().database_admin_url, 5432)}）")
        return 0
    if args.action == "logs":
        if not args.names:
            raise SystemExit("logs 需要指定服务名")
        tail_log(args.names[0], args.follow)
        return 0
    names = [n for n in ORDER if not args.names or n in args.names]
    if args.action == "status":
        print_status(names)
    elif args.action == "json":
        print(json.dumps(show_status(names), ensure_ascii=False, indent=2))
    elif args.action == "start":
        if any(name in names for name in ("api", "worker")):
            ensure_database()
        for name in names:
            print(f"[services] {name}: {start_one(name, wait=not args.no_wait)}")
    elif args.action == "stop":
        for name in reversed(names):
            print(f"[services] {name}: {stop_one(name)}")
    elif args.action == "restart":
        if any(name in names for name in ("api", "worker")):
            ensure_database()
        for name in reversed(names):
            stop_one(name)
        for name in names:
            print(f"[services] {name}: {start_one(name, wait=not args.no_wait)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
