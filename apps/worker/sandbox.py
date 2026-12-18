"""沙箱两档后端：local / docker。

- local：本机目录，无隔离，仅 dev 档使用。
- docker：每会话一个容器，资源配额、非 root、只读根文件系统、默认断网；工作区以绑定挂载共享。

容器内运行 sandbox_agent.py，控制面走 stdio，因此不需要给沙箱开放任何网络端口。
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from agentplatform.config import SandboxBackend, Settings
from agentplatform.process_sandbox import available as sandbox_available
from agentplatform.process_sandbox import normalize_mode

AGENT_SCRIPT = Path(__file__).resolve().parent / "sandbox_agent.py"
SANDBOX_ROOT = "/workspace"


class SandboxError(RuntimeError):
    pass


def _popen_flags() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"start_new_session": True}


def _rel(path: str, workspace: Path) -> str:
    """把绝对路径或相对路径规范为工作区相对路径（统一 / 分隔）。"""
    normalized = str(path).replace("\\", "/")
    root = workspace.resolve().as_posix()
    if normalized.startswith(root):
        normalized = normalized[len(root):]
    return normalized.lstrip("/") or "."


def _rel_to_container(path: str, workspace: Path) -> str:
    """把宿主机绝对路径 / 容器内 /workspace 路径 / 相对路径统一成容器内相对路径。"""
    normalized = str(path).replace("\\", "/").strip()
    if normalized.startswith(SANDBOX_ROOT + "/"):
        normalized = normalized[len(SANDBOX_ROOT) + 1:]
    elif normalized == SANDBOX_ROOT:
        normalized = ""
    return _rel(normalized, workspace)


class StdioChannel:
    """与沙箱内代理之间的请求/响应通道（JSON Lines over stdio）。

    读取放在独立线程：Windows 的 select 不支持管道，不能用事件循环读。
    """

    def __init__(self, cmd: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None) -> None:
        self._cmd = cmd
        self._env = env
        self._cwd = cwd
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._responses: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.stderr_tail: list[str] = []

    def start(self, wait: float = 60.0) -> dict[str, Any]:
        env = {**os.environ, **(self._env or {})}
        self._proc = subprocess.Popen(
            self._cmd, cwd=str(self._cwd) if self._cwd else None, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, **_popen_flags(),
        )
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        pong = self.request("ping", wait=wait)
        if not pong.get("ok"):
            raise SandboxError(f"沙箱代理未就绪：{pong.get('error')}")
        return pong

    def _reader(self) -> None:
        try:
            assert self._proc and self._proc.stdout
            for line in self._proc.stdout:
                try:
                    self._responses.put(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._responses.put(None)

    def _drain_stderr(self) -> None:
        try:
            assert self._proc and self._proc.stderr
            for line in self._proc.stderr:
                self.stderr_tail.append(line.rstrip())
                if len(self.stderr_tail) > 80:
                    del self.stderr_tail[:40]
        except Exception:  # noqa: BLE001
            pass

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _stderr_tail(self) -> str:
        """退出原因通常写在标准错误的最后几行（例如 docker 客户端的连接报错），随异常一并抛出。"""
        time.sleep(0.2)
        return " | ".join(self.stderr_tail[-3:])[-600:]

    def request(self, op: str, *, wait: float = 30.0, **payload: Any) -> dict[str, Any]:
        if not self.alive:
            raise SandboxError(f"沙箱进程已退出：{self._stderr_tail()}")
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            try:
                assert self._proc and self._proc.stdin
                self._proc.stdin.write(json.dumps({"id": rid, "op": op, **payload}) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise SandboxError(f"沙箱通道已断开：{exc}") from exc
            deadline = time.monotonic() + wait
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SandboxError(f"沙箱操作超时：{op}（{wait}s）")
                try:
                    resp = self._responses.get(timeout=min(remaining, 0.5))
                except queue.Empty:
                    if not self.alive:
                        raise SandboxError(f"沙箱进程退出（exit={self._proc.returncode if self._proc else '?'}）：{self._stderr_tail()}") from None
                    continue
                if resp is None:
                    raise SandboxError(f"沙箱通道已关闭：{self._stderr_tail()}")
                if resp.get("id") == rid:
                    return resp

    def close(self, timeout: float = 10.0) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=timeout)
        except Exception:  # noqa: BLE001
            proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass


class Sandbox:
    """一次运行所用的执行环境句柄。"""

    backend = "local"
    python = sys.executable

    def __init__(self, workspace: Path, *, sandbox_mode: str | None = None,
                 network_access: bool | None = None) -> None:
        self.workspace = workspace
        self.sandbox_mode = normalize_mode(sandbox_mode)
        self.network_access = bool(network_access)

    def start(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)

    def stop(self) -> None:
        return None

    def push_workspace(self) -> None:
        return None

    def pull_workspace(self) -> None:
        return None

    def read_bytes(self, rel: str) -> bytes:
        return (self.workspace / _rel(rel, self.workspace)).read_bytes()

    def write_bytes(self, rel: str, data: bytes) -> None:
        target = self.workspace / _rel(rel, self.workspace)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def oh_workspace(self):  # noqa: ANN201
        from openhands.sdk import LocalWorkspace

        return LocalWorkspace(working_dir=str(self.workspace))

    def shell_name(self) -> str:
        """当前本地执行使用的 shell，用于运行状态展示。"""
        if os.name != "nt":
            return "bwrap-sh" if self.sandbox_mode != "danger-full-access" and sandbox_available() else "sh"
        if self.sandbox_mode != "danger-full-access" and sandbox_available():
            return "bwrap-sh"
        return "git-bash" if find_git_bash() else "cmd"

    def describe(self) -> dict[str, Any]:
        data = {"backend": self.backend, "workspace": str(self.workspace), "python": self.python,
                "sandbox_mode": self.sandbox_mode, "network_access": self.network_access,
                "shell": self.shell_name()}
        if self.sandbox_mode != "danger-full-access":
            data["sandbox_engine"] = "bubblewrap" if sandbox_available() else None
        return data


_GIT_BASH: str | None | bool = False


def find_git_bash() -> str | None:
    """Windows 上找 Git Bash：优先常见安装目录，其次用 git 自报的 shell 路径。"""
    global _GIT_BASH
    if _GIT_BASH is not False:
        return _GIT_BASH  # type: ignore[return-value]
    _GIT_BASH = None
    if os.name != "nt":
        _GIT_BASH = None
        return None
    candidates = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_name)
        if root:
            candidates.append(Path(root) / "Git" / "bin" / "bash.exe")
    candidates += [Path(r"C:\Program Files\Git\bin\bash.exe"), Path(r"C:\Program Files (x86)\Git\bin\bash.exe")]
    for path in candidates:
        if path.is_file():
            _GIT_BASH = str(path)
            return _GIT_BASH
    git = shutil.which("git")
    if git:
        try:
            result = subprocess.run([git, "var", "GIT_SHELL_PATH"], capture_output=True, text=True, timeout=8,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            shell = Path(result.stdout.strip())
            if result.returncode == 0 and shell.name.lower() == "sh.exe":
                bash = shell.parent.parent / "bin" / "bash.exe"
                if bash.is_file():
                    _GIT_BASH = str(bash)
                    return _GIT_BASH
        except (OSError, subprocess.SubprocessError):
            pass
    return None


class LocalSandbox(Sandbox):
    backend = "local"


class ContainerSandbox(Sandbox):
    """每会话一个容器；工作区以绑定挂载共享，控制面与容器内代理经 stdio 通信。"""

    backend = "docker"
    python = "python"

    def __init__(self, workspace: Path, *, cmd: list[str], env: dict[str, str] | None = None,
                 sandbox_mode: str | None = None, network_access: bool | None = None) -> None:
        super().__init__(workspace, sandbox_mode=sandbox_mode, network_access=network_access)
        self._cmd = cmd
        self._env = env
        self.channel: StdioChannel | None = None

    def start(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.channel = StdioChannel(self._cmd, env=self._env, cwd=self.workspace)
        self.channel.start(wait=180)

    def stop(self) -> None:
        if self.channel:
            self.channel.close()

    def _req(self, op: str, wait: float = 60.0, **payload: Any) -> dict[str, Any]:
        if self.channel is None:
            raise SandboxError("沙箱未启动")
        resp = self.channel.request(op, wait=wait, **payload)
        if not resp.get("ok"):
            raise SandboxError(f"{op} 失败：{resp.get('error')}")
        return resp

    def exec(self, argv: list[str], *, cwd: str = ".", timeout: float = 120.0, stdin: bytes | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"argv": argv, "cwd": cwd, "timeout": timeout}
        if stdin is not None:
            payload["stdin_b64"] = base64.b64encode(stdin).decode("ascii")
        resp = self._req("exec", wait=timeout + 15, **payload)
        return {
            "returncode": resp.get("returncode"),
            "timed_out": bool(resp.get("timed_out")),
            "stdout": base64.b64decode(resp.get("stdout_b64", "")).decode("utf-8", errors="replace"),
            "stderr": base64.b64decode(resp.get("stderr_b64", "")).decode("utf-8", errors="replace"),
            "truncated": bool(resp.get("stdout_truncated")),
            "duration_ms": int(resp.get("duration_ms") or 0),
        }

    def read_file(self, path: str, *, max_bytes: int = 2 * 1024 * 1024) -> dict[str, Any]:
        """读取工作区内文件（走容器内代理，遵守 /workspace 边界）。"""
        rel = _rel_to_container(path, self.workspace)
        resp = self._req("read_file", path=rel, max_bytes=max_bytes)
        if not resp.get("exists"):
            return {"exists": False, "data": b"", "size": 0, "truncated": False}
        return {
            "exists": True,
            "data": base64.b64decode(resp.get("content_b64") or ""),
            "size": int(resp.get("size") or 0),
            "truncated": bool(resp.get("truncated")),
        }

    def write_file(self, path: str, data: bytes) -> int:
        """写入工作区内文件（走容器内代理，遵守 /workspace 边界）。"""
        rel = _rel_to_container(path, self.workspace)
        resp = self._req("write_file", path=rel, content_b64=base64.b64encode(data).decode("ascii"))
        return int(resp.get("size") or 0)

    def delete_path(self, path: str) -> None:
        rel = _rel_to_container(path, self.workspace)
        self._req("rm", path=rel)

    def shell_name(self) -> str:
        return "container-sh"

    def oh_workspace(self):  # noqa: ANN201
        """OpenHands 会话的 workspace 仍指向宿主机工作区（与容器内 /workspace 绑定挂载）。

        真正的命令执行与文件读写由 Guarded 工具代理到容器内代理进程完成，
        因此不在这里抛错；容器侧路径隔离由 /workspace 边界保证。
        """
        from openhands.sdk import LocalWorkspace

        return LocalWorkspace(working_dir=str(self.workspace))


def _docker_cmd(settings: Settings, workspace: Path, name: str, *, network_access: bool = False) -> list[str]:
    # 默认断网；只有网络策略为 allow/allowlist 时才接入 bridge，并由工具/命令守卫做白名单校验
    return [
        "docker", "run", "--rm", "-i", "--name", name,
        "--network", "bridge" if network_access else "none",
        "--memory", f"{settings.sandbox_memory_mb}m",
        "--cpus", str(settings.sandbox_cpus),
        "--pids-limit", str(settings.sandbox_pids_limit),
        "--user", "1000:1000", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=64m",
        "--mount", f"type=bind,source={workspace},target=/workspace",
        "-w", "/workspace", settings.sandbox_image,
        "python", "-I", "/agent/sandbox_agent.py",
    ]


def build_sandbox(settings: Settings, workspace: Path, name: str, *,
                  sandbox_mode: str | None = None, network_access: bool | None = None) -> Sandbox:
    """按配置选择沙箱后端；sandbox_mode / network_access 可按运行覆盖。"""
    mode = normalize_mode(sandbox_mode or settings.sandbox_mode)
    network = settings.sandbox_network_access if network_access is None else bool(network_access)
    if settings.sandbox_backend == SandboxBackend.local:
        if mode != "danger-full-access" and not sandbox_available():
            raise SandboxError(
                f"Linux 沙箱模式 {mode} 需要 bubblewrap（bwrap），当前环境不可用；"
                "请安装 bubblewrap，或将 sandbox_mode 设为 danger-full-access"
            )
        return LocalSandbox(workspace, sandbox_mode=mode, network_access=network)
    return ContainerSandbox(workspace, cmd=_docker_cmd(settings, workspace, name, network_access=network),
                            sandbox_mode=mode, network_access=network)


def reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
