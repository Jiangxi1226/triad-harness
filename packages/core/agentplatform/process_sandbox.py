"""Linux 进程沙箱：用 bubblewrap 做 read-only / workspace-write 两档隔离。

平台本身的模型调用不在沙箱内；被包装的是 Agent 发起的 shell / 测试命令。
这样模型仍能联网，但命令默认不能写工作区之外、不能访问网络。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Iterable

MODES = ("read-only", "workspace-write", "danger-full-access")


def normalize_mode(value: str | None) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in MODES else "danger-full-access"


def available() -> bool:
    """只有 Linux（POSIX）且安装了 bwrap 才启用。"""
    return os.name == "posix" and bool(shutil.which("bwrap"))


def wrap_command(cmd: list[str], *, workspace: Path, mode: str, network_access: bool = False,
                 extra_writable: Iterable[Path] = ()) -> list[str]:
    """把命令包进 bubblewrap。

    - read-only：整个文件系统只读，/tmp 可写
    - workspace-write：工作区可写，工作区中的 .git / .agent 重新挂回只读
    - danger-full-access：不包装
    """
    mode = normalize_mode(mode)
    if mode == "danger-full-access":
        return list(cmd)
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise RuntimeError("bwrap 未安装，无法启用 Linux 沙箱；请安装 bubblewrap 或切回 danger-full-access")

    root = Path(workspace).resolve()
    args = [
        bwrap, "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
        "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
    ]
    if not network_access:
        args.append("--unshare-net")
    if mode == "workspace-write":
        args += ["--bind", str(root), str(root)]
        for protected in (root / ".git", root / ".agent"):
            if protected.exists():
                args += ["--ro-bind", str(protected), str(protected)]
        for extra in extra_writable:
            path = Path(extra).resolve()
            if path.exists():
                args += ["--bind", str(path), str(path)]
    args += ["--chdir", str(root), "--", *cmd]
    return args


def describe(mode: str, network_access: bool = False) -> dict[str, object]:
    normalized = normalize_mode(mode)
    return {"mode": normalized, "network_access": bool(network_access),
            "available": available(), "engine": "bubblewrap" if available() else None}
