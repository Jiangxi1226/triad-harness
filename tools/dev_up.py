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

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
PG_BIN = ROOT / ".runtime" / "pg" / "bin" / "postgres.exe"
PG_DATA = ROOT / ".runtime" / "pgdata"
LOG_DIR = ROOT / ".runtime" / "logs"
LOG = LOG_DIR / "dev-up.log"
DB_PORT = 5432

# 仅 Windows 需要；其他平台保持 0，避免 subprocess 拒绝非零 creationflags
# PostgreSQL 及其子进程会继承这个隐藏控制台；用 DETACHED 反而会让 Windows 新建可见终端窗口
HIDDEN = (0x01000000 | 0x08000000 | 0x00000200) if os.name == "nt" else 0  # BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW | NEW_PROCESS_GROUP
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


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
                if wait_port(DB_PORT, 10):
                    return
                raise RuntimeError("PostgreSQL 进程仍在运行但端口未开放，请稍后重试")
        if stale:
            pid_file.unlink(missing_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("ab") as out:
        out.write(f"\n===== postgres start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
        out.flush()
        subprocess.Popen(
            [str(PG_BIN), "-D", str(PG_DATA), "-p", str(DB_PORT), "-h", "127.0.0.1"],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            close_fds=True,
            creationflags=HIDDEN,
        )
    if not wait_port(DB_PORT, 30):
        raise RuntimeError("PostgreSQL 未在 30 秒内就绪，见 .runtime/logs/postgres.log")


def alert(message: str) -> None:
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(0, message, "Triad", 0x10)


def main() -> int:
    try:
        if not port_open(DB_PORT):
            start_postgres()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG.open("ab") as out:
            out.write(f"\n===== services start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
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
