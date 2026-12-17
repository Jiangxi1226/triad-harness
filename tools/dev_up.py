"""快速启动 dev 档：数据库与服务都脱离控制台，不依赖命令行窗口。

  start-dev.cmd            双击启动（窗口一闪即退）
  python tools/dev_up.py   手动运行

只负责把已经初始化好的环境拉起来；首次使用、依赖变化或需要迁移时仍用 bootstrap.ps1。
"""

from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
PG_BIN = ROOT / ".runtime" / "pg" / "bin" / "postgres.exe"
PG_DATA = ROOT / ".runtime" / "pgdata"
LOG_DIR = ROOT / ".runtime" / "logs"
LOG = LOG_DIR / "dev-up.log"

# 仅 Windows 需要；其他平台保持 0，避免 subprocess 拒绝非零 creationflags
# PostgreSQL 及其子进程会继承这个隐藏控制台；用 DETACHED 反而会让 Windows 新建可见终端窗口
HIDDEN = (0x01000000 | 0x08000000 | 0x00000200) if os.name == "nt" else 0  # BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW | NEW_PROCESS_GROUP
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def db_port() -> int:
    """当前解析出的数据库端口（由 tools/ports.py 写入环境变量）。"""
    url = os.environ.get("PLATFORM_DATABASE_ADMIN_URL", "")
    return urlsplit(url).port or 5432


def is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_port(port: int, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        time.sleep(0.5)
    return False


def start_postgres() -> None:
    if not PG_BIN.is_file() or not (PG_DATA / "PG_VERSION").is_file():
        raise RuntimeError("数据库尚未初始化，请先运行 bootstrap.ps1")
    port = db_port()
    # 上次异常退出可能留下 postmaster.pid；确认进程已不在时清掉，否则 postgres 会拒绝启动
    pid_file = PG_DATA / "postmaster.pid"
    if pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").splitlines()[0].strip())
        except (OSError, ValueError, IndexError):
            pid = 0
        import psutil

        stale = True
        if pid and psutil.pid_exists(pid):
            try:
                proc_name = (psutil.Process(pid).name() or "").lower()
            except psutil.Error:
                proc_name = ""
            # 重启后旧 PID 可能被其他进程复用，只有确实是 postgres 才算仍在运行
            if "postgres" in proc_name:
                stale = False
                if wait_port(port, 10):
                    return
                raise RuntimeError("PostgreSQL 进程仍在运行但端口未开放，请稍后重试")
        if stale:
            pid_file.unlink(missing_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("ab") as out:
        out.write(f"\n===== postgres start {time.strftime('%Y-%m-%d %H:%M:%S')} (port {port}) =====\n".encode("utf-8"))
        out.flush()
        subprocess.Popen(
            [str(PG_BIN), "-D", str(PG_DATA), "-p", str(port), "-h", "127.0.0.1"],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            close_fds=True,
            creationflags=HIDDEN,
        )
    if not wait_port(port, 30):
        raise RuntimeError(f"PostgreSQL 未在端口 {port} 上就绪，见 .runtime/logs/postgres.log")


def alert(message: str) -> None:
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(0, message, "Triad", 0x10)


def main() -> int:
    try:
        if is_admin():
            raise RuntimeError("请勿以管理员身份运行 start-dev.cmd：PostgreSQL 拒绝在管理员权限下启动，请直接双击运行。")
        sys.path.insert(0, str(ROOT / "tools"))
        import ports  # noqa: PLC0415

        resolved, preferred = ports.resolve_and_apply()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if resolved != preferred:
            with LOG.open("ab") as out:
                out.write(
                    f"\n===== ports {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8")
                    + f"首选端口被系统保留或占用，自动切换：{preferred} -> {resolved}\n".encode("utf-8")
                )
                out.flush()
        port = db_port()
        if not port_open(port):
            start_postgres()
        with LOG.open("ab") as out:
            out.write(f"\n===== services start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
            out.write(f"ports: {resolved}\n".encode("utf-8"))
            out.flush()
            result = subprocess.run(
                [str(PYTHON), str(ROOT / "tools" / "services.py"), "start"],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                creationflags=NO_WINDOW,
            )
        if result.returncode != 0:
            raise RuntimeError("服务启动失败，见 .runtime/logs/dev-up.log")
        return 0
    except Exception as exc:  # noqa: BLE001
        alert(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
