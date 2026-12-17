"""代码工作流 Harness：影子 git、补丁、检查点与测试执行。

所有版本信息写在 ``.agent/harness/git``，工作树仍是原工作区，不碰用户自己的 ``.git``。
三个运行时共用这一层；MCP 适配器只负责把方法暴露成工具。
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .process_sandbox import normalize_mode, wrap_command

MAX_OUTPUT = 20_000
MAX_PATCH = 2_000_000
MAX_STATUS = 500

_GIT_LOCK = threading.RLock()
_TEXT_ENCODINGS = ("utf-8", "gb18030", "gbk")


def _decode_text(raw: bytes) -> tuple[str, str, bool]:
    """按 BOM / UTF-8 / GB18030 依次解码，返回 (文本, 编码, 是否带 BOM)。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8", True
    for encoding in _TEXT_ENCODINGS:
        try:
            return raw.decode(encoding), encoding, False
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1", False


def _encode_text(text: str, encoding: str, bom: bool) -> bytes:
    """按原编码写回；目标编码存不下新字符时退回 UTF-8。"""
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError:
        data = text.encode("utf-8")
        encoding = "utf-8"
    if bom and encoding == "utf-8":
        data = b"\xef\xbb\xbf" + data
    return data

# 影子仓库自己维护排除规则：不把平台目录、用户 .git、虚拟环境与构建缓存纳入检查点
_EXCLUDE = """\
.agent/
.git/
.hg/
.svn/
.venv/
venv/
env/
node_modules/
__pycache__/
*.py[cod]
.pytest_cache/
.mypy_cache/
.ruff_cache/
.coverage
htmlcov/
dist/
build/
*.egg-info/
.DS_Store
Thumbs.db
"""

# 只拦明显会破坏主机的命令；工作区内的破坏性操作仍由检查点/审批兜底
_DANGEROUS = re.compile(
    r"(rm\s+-rf\s+/(?:\s|$)|rm\s+-rf\s+~|mkfs|diskpart|format\s+[a-z]:|"
    r"shutdown|reboot|poweroff|del\s+/[fsq].*[a-z]:\\|rd\s+/s\s+/q\s+[a-z]:\\)|"
    r"(?:rm|del|rd|rmdir)\s+.*(?:\.git|\.agent)(?:\s|/|\\|$)|"
    r"git\s+(?:reset\s+--hard|clean\s+-[a-z]*(?:f[a-z]*x|x[a-z]*f))",
    re.IGNORECASE,
)


class HarnessError(RuntimeError):
    """Harness 操作失败；消息会直接返回给模型或 CLI。"""


def is_within(path: Path, root: Path) -> bool:
    """路径是否在 root 之下（跟随符号链接后比较，Windows 大小写不敏感）。"""
    try:
        left = os.path.normcase(str(path.resolve()))
        right = os.path.normcase(str(root.resolve()))
        return os.path.commonpath([left, right]) == right
    except (ValueError, OSError):
        return False


def _truncate(text: str, limit: int = MAX_OUTPUT, *, middle: bool = False) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    if middle and limit > 200:
        half = limit // 2 - 20
        return f"{text[:half]}\n…（中间省略）…\n{text[-half:]}", True
    return f"{text[:limit]}\n…（已截断，共 {len(text)} 字符）", True


def _popen_flags() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_AUTHOR_NAME"] = "Harness"
    env["GIT_AUTHOR_EMAIL"] = "harness@local"
    env["GIT_COMMITTER_NAME"] = "Harness"
    env["GIT_COMMITTER_EMAIL"] = "harness@local"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _unquote_path(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def _patch_paths(patch: str) -> list[str]:
    """从统一 diff 中取出所有可能被写入的路径。"""
    paths: list[str] = []
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            try:
                parts = shlex.split(line[len("diff --git "):], posix=True)
            except ValueError:
                parts = line[len("diff --git "):].split()
            paths.extend(parts[:2])
        elif line.startswith(("--- ", "+++ ")):
            raw = line[4:].split("\t", 1)[0].strip()
            if raw:
                paths.append(raw)
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            paths.append(line.split(" ", 2)[2].strip())
    return [_unquote_path(path) for path in paths if path and path != "/dev/null"]


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:  # noqa: BLE001
            proc.kill()
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:  # noqa: BLE001
        proc.kill()


def _run_process(cmd: str | list[str], *, cwd: Path, timeout: int, shell: bool) -> dict[str, Any]:
    started = time.monotonic()
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), shell=shell, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            **_popen_flags(),
        )
    except OSError as exc:
        raise HarnessError(f"无法启动测试命令：{exc}") from exc

    timed_out = False
    try:
        raw, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        raw, _ = proc.communicate()

    text = (raw or b"").decode("utf-8", errors="replace")
    text, truncated = _truncate(text.strip(), middle=True)
    display = cmd if isinstance(cmd, str) else " ".join(shlex.quote(str(part)) for part in cmd)
    return {
        "command": display,
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "output": text,
        "truncated": truncated,
    }


def _python_exe(workspace: Path) -> str:
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python", "venv/Scripts/python.exe", "venv/bin/python"):
        candidate = workspace / rel
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _needs_shell(command: list[str] | str) -> bool:
    """Windows 上的 npm/mvn/gradlew 等 .cmd/.bat 需要经由 shell 启动。"""
    if os.name != "nt" or not isinstance(command, list) or not command:
        return False
    return Path(str(command[0])).suffix.lower() in (".cmd", ".bat")


def detect_test_command(workspace: Path) -> dict[str, Any] | None:
    """按项目文件识别测试命令；识别不到时返回 None。"""
    def read(name: str) -> str:
        path = workspace / name
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    pytest_reason = ""
    if (workspace / "pytest.ini").is_file():
        pytest_reason = "发现 pytest.ini"
    elif "[tool.pytest" in read("pyproject.toml"):
        pytest_reason = "pyproject.toml 配置了 pytest"
    elif "[pytest]" in read("tox.ini"):
        pytest_reason = "tox.ini 配置了 pytest"
    elif "[tool:pytest]" in read("setup.cfg"):
        pytest_reason = "setup.cfg 配置了 pytest"
    if pytest_reason:
        return {"command": [_python_exe(workspace), "-m", "pytest", "-q"], "kind": "pytest", "reason": pytest_reason}

    package_json = workspace / "package.json"
    if package_json.is_file():
        try:
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, json.JSONDecodeError):
            scripts = {}
        if isinstance(scripts.get("test"), str) and scripts["test"].strip():
            npm = shutil.which("npm")
            if npm:
                return {"command": [npm, "test"], "kind": "npm", "reason": "package.json 定义了 test 脚本"}

    if (workspace / "tests").is_dir():
        pytest_reason = "发现 tests/ 目录"
    elif list(workspace.glob("test_*.py")) or list(workspace.glob("*_test.py")):
        pytest_reason = "发现 test_*.py"
    if pytest_reason:
        return {"command": [_python_exe(workspace), "-m", "pytest", "-q"], "kind": "pytest", "reason": pytest_reason}

    if (workspace / "Cargo.toml").is_file():
        cargo = shutil.which("cargo")
        if cargo:
            return {"command": [cargo, "test"], "kind": "cargo", "reason": "发现 Cargo.toml"}

    if (workspace / "go.mod").is_file():
        go = shutil.which("go")
        if go:
            return {"command": [go, "test", "./..."], "kind": "go", "reason": "发现 go.mod"}

    if (workspace / "pom.xml").is_file():
        mvn = shutil.which("mvn") or shutil.which("mvn.cmd")
        if mvn:
            return {"command": [mvn, "-q", "test"], "kind": "maven", "reason": "发现 pom.xml"}
    if (workspace / "gradlew").is_file() or (workspace / "build.gradle").is_file() or (workspace / "build.gradle.kts").is_file():
        gradle = _gradle_exe(workspace)
        if gradle:
            return {"command": [gradle, "test"], "kind": "gradle", "reason": "发现 Gradle 工程"}
    if list(workspace.glob("*.csproj")) or list(workspace.glob("*.sln")):
        dotnet = shutil.which("dotnet")
        if dotnet:
            return {"command": [dotnet, "test"], "kind": "dotnet", "reason": "发现 .NET 工程"}
    ctest_file = workspace / ".agent" / "build" / "CTestTestfile.cmake"
    if ctest_file.is_file():
        ctest = shutil.which("ctest")
        if ctest:
            return {"command": [ctest, "--test-dir", str(ctest_file.parent), "--output-on-failure"],
                    "kind": "ctest", "reason": "发现 CMake 构建目录"}
    phpunit = workspace / "vendor" / "bin" / "phpunit"
    if phpunit.is_file():
        php = shutil.which("php")
        if php:
            return {"command": [php, str(phpunit)], "kind": "phpunit", "reason": "发现 vendor/bin/phpunit"}
    if (workspace / "spec").is_dir() and (workspace / "Gemfile").is_file():
        bundle = shutil.which("bundle")
        if bundle:
            return {"command": [bundle, "exec", "rspec"], "kind": "rspec", "reason": "发现 RSpec 工程"}

    makefile = workspace / "Makefile"
    if makefile.is_file() and re.search(r"(?m)^test\s*:", read("Makefile")):
        make = shutil.which("make")
        if make:
            return {"command": [make, "test"], "kind": "make", "reason": "Makefile 定义了 test 目标"}

    return None


def _gradle_exe(workspace: Path) -> str | None:
    for name in ("gradlew.bat", "gradlew"):
        candidate = workspace / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("gradle") or shutil.which("gradle.bat")


def detect_build_command(workspace: Path) -> dict[str, Any] | None:
    """按工程文件识别编译/构建命令，覆盖常见语言；识别不到时返回 None。"""
    def read(name: str) -> str:
        path = workspace / name
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    package_json = workspace / "package.json"
    if package_json.is_file():
        try:
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, json.JSONDecodeError):
            scripts = {}
        npm = shutil.which("npm")
        if npm and isinstance(scripts.get("build"), str) and scripts["build"].strip():
            return {"command": [npm, "run", "build"], "kind": "npm-build", "reason": "package.json 定义了 build 脚本"}
        if (workspace / "tsconfig.json").is_file():
            tsc = workspace / "node_modules" / "typescript" / "bin" / "tsc"
            if tsc.is_file():
                return {"command": [shutil.which("node") or "node", str(tsc), "--noEmit"],
                        "kind": "tsc", "reason": "发现 tsconfig.json 与本地 TypeScript"}

    python_exe = _python_exe(workspace)
    other_manifest = any((workspace / name).is_file() for name in (
        "package.json", "pom.xml", "go.mod", "Cargo.toml", "CMakeLists.txt", "build.gradle", "build.gradle.kts",
    )) or bool(list(workspace.glob("*.csproj")))
    if not other_manifest and (
        any((workspace / name).is_file() for name in ("pyproject.toml", "setup.py", "requirements.txt"))
        or list(workspace.glob("*.py"))
    ):
        return {
            "command": [python_exe, "-m", "compileall", "-q", "-x",
                        r"(^|[\\/])(\.venv|venv|node_modules|\.git|\.agent|build|dist)", "."],
            "kind": "python-compile", "reason": "Python 工程：编译全部源码",
        }

    if (workspace / "pom.xml").is_file():
        mvn = shutil.which("mvn") or shutil.which("mvn.cmd")
        if mvn:
            return {"command": [mvn, "-q", "-DskipTests", "compile"], "kind": "maven-build", "reason": "发现 pom.xml"}
    if (workspace / "gradlew").is_file() or (workspace / "build.gradle").is_file() or (workspace / "build.gradle.kts").is_file():
        gradle = _gradle_exe(workspace)
        if gradle:
            return {"command": [gradle, "build", "-x", "test"], "kind": "gradle-build", "reason": "发现 Gradle 工程"}
    if (workspace / "go.mod").is_file():
        go = shutil.which("go")
        if go:
            return {"command": [go, "build", "./..."], "kind": "go-build", "reason": "发现 go.mod"}
    if (workspace / "Cargo.toml").is_file():
        cargo = shutil.which("cargo")
        if cargo:
            return {"command": [cargo, "build"], "kind": "cargo-build", "reason": "发现 Cargo.toml"}
    if list(workspace.glob("*.csproj")) or list(workspace.glob("*.sln")):
        dotnet = shutil.which("dotnet")
        if dotnet:
            return {"command": [dotnet, "build"], "kind": "dotnet-build", "reason": "发现 .NET 工程"}
    if (workspace / "CMakeLists.txt").is_file():
        cmake = shutil.which("cmake")
        if cmake:
            build_dir = workspace / ".agent" / "build"
            if (build_dir / "CMakeCache.txt").is_file():
                return {"command": [cmake, "--build", str(build_dir)], "kind": "cmake-build", "reason": "发现 CMake 构建目录"}
            return {"command": [cmake, "-S", str(workspace), "-B", str(build_dir)],
                    "kind": "cmake-configure", "reason": "发现 CMakeLists.txt，先配置构建目录"}
    makefile = workspace / "Makefile"
    if makefile.is_file() and re.search(r"(?m)^(?:all|build)\s*:", read("Makefile")):
        make = shutil.which("make")
        if make:
            return {"command": [make], "kind": "make-build", "reason": "Makefile 定义了默认构建目标"}
    if list(workspace.glob("*.php")):
        php = shutil.which("php")
        if php:
            files = [str(path.name) for path in sorted(workspace.glob("*.php"))[:50]]
            return {"command": [php, "-l", *files], "kind": "php-lint", "reason": "PHP 工程：语法检查"}
    if list(workspace.glob("*.rb")):
        ruby = shutil.which("ruby")
        if ruby:
            files = [str(path.name) for path in sorted(workspace.glob("*.rb"))[:50]]
            return {"command": [ruby, "-c", *files], "kind": "ruby-syntax", "reason": "Ruby 工程：语法检查"}
    return None


_TOOLCHAIN_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_TOOLCHAIN_SPECS = (
    ("python", "Python", lambda: [sys.executable, "--version"]),
    ("node", "Node.js", lambda: ["node", "--version"]),
    ("npm", "npm", lambda: ["npm", "--version"]),
    ("java", "Java", lambda: ["java", "-version"]),
    ("mvn", "Maven", lambda: ["mvn", "-v"]),
    ("gradle", "Gradle", lambda: ["gradle", "--version"]),
    ("go", "Go", lambda: ["go", "version"]),
    ("cargo", "Rust / Cargo", lambda: ["cargo", "--version"]),
    ("dotnet", ".NET", lambda: ["dotnet", "--version"]),
    ("gcc", "GCC", lambda: ["gcc", "--version"]),
    ("g++", "G++", lambda: ["g++", "--version"]),
    ("clang", "Clang", lambda: ["clang", "--version"]),
    ("make", "Make", lambda: ["make", "--version"]),
    ("cmake", "CMake", lambda: ["cmake", "--version"]),
    ("ruby", "Ruby", lambda: ["ruby", "--version"]),
    ("php", "PHP", lambda: ["php", "--version"]),
    ("git", "Git", lambda: ["git", "--version"]),
)


def toolchains(*, max_age_seconds: float = 300.0) -> dict[str, Any]:
    """探测本机可用的编译/测试工具链；结果缓存几分钟，避免每次调用都起子进程。"""
    now = time.monotonic()
    cached = _TOOLCHAIN_CACHE.get("data")
    if cached is not None and now - float(_TOOLCHAIN_CACHE.get("at") or 0) < max_age_seconds:
        return cached
    items: list[dict[str, Any]] = []
    for key, label, build in _TOOLCHAIN_SPECS:
        command = build()
        exe = shutil.which(command[0])
        item: dict[str, Any] = {"id": key, "label": label, "available": bool(exe), "path": exe, "version": None}
        if exe:
            try:
                run_command = [exe, *command[1:]]
                proc = subprocess.run(
                    run_command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=8, shell=_needs_shell(run_command), **_popen_flags(),
                )
                text = (proc.stdout or proc.stderr or "").strip().splitlines()
                item["version"] = text[0][:200] if text else None
            except Exception:  # noqa: BLE001 - 探测失败只影响版本展示
                item["version"] = None
        items.append(item)
    data = {
        "toolchains": items,
        "available": [item["id"] for item in items if item["available"]],
        "languages": {
            "python": ["python"],
            "javascript": ["node", "npm"],
            "typescript": ["node", "npm"],
            "java": ["java", "mvn", "gradle"],
            "go": ["go"],
            "rust": ["cargo"],
            "csharp": ["dotnet"],
            "c": ["gcc", "clang", "make", "cmake"],
            "cpp": ["g++", "clang", "make", "cmake"],
            "ruby": ["ruby"],
            "php": ["php"],
        },
    }
    _TOOLCHAIN_CACHE.update({"at": now, "data": data})
    return data


class HarnessWorkspace:
    """一个工作区的 Harness 句柄；构造时只校验目录，不创建仓库。"""

    def __init__(self, workspace: str | Path, *, sandbox_mode: str | None = None,
                 network_access: bool | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        if not self.workspace.is_dir():
            raise HarnessError(f"工作区不存在或不是目录：{self.workspace}")
        self.git_dir = self.workspace / ".agent" / "harness" / "git"
        self._git_exe: str | None = None
        self._ready = False
        raw_mode = sandbox_mode if sandbox_mode is not None else os.environ.get("PLATFORM_SANDBOX_MODE")
        self.sandbox_mode = normalize_mode(raw_mode)
        raw_network = os.environ.get("PLATFORM_SANDBOX_NETWORK_ACCESS")
        self.network_access = (network_access if network_access is not None
                               else str(raw_network).strip().lower() in ("1", "true", "yes", "on"))

    # ---------------------------------------------------------------- 仓库

    def _ensure_repo(self) -> None:
        with _GIT_LOCK:
            if self._ready and (self.git_dir / "HEAD").is_file():
                return
            self._ready = False
            git = shutil.which("git")
            if not git:
                raise HarnessError("找不到 git 可执行文件，无法使用检查点与 diff")
            self._git_exe = git
            if not is_within(self.git_dir, self.workspace):
                raise HarnessError("影子仓库路径超出工作区，已拒绝初始化")

            self.git_dir.parent.mkdir(parents=True, exist_ok=True)
            # 早期实现用 git init <dir> 会在 git_dir 下再套一层 .git；发现后清掉，重建成独立 git-dir
            legacy = self.git_dir / ".git"
            if legacy.is_dir() and not (self.git_dir / "HEAD").is_file():
                shutil.rmtree(legacy, ignore_errors=True)
            if not (self.git_dir / "HEAD").is_file():
                proc = subprocess.run(
                    [git, "init", "--bare", "--quiet", str(self.git_dir)],
                    cwd=str(self.workspace), env=_git_env(), capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=120, **_popen_flags(),
                )
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout).strip()[:2000]
                    raise HarnessError(f"初始化影子仓库失败：{detail}")
                self._config("core.bare", "false")
                self._config("core.worktree", str(self.workspace))
                self._config("user.name", "Harness")
                self._config("user.email", "harness@local")
                self._config("commit.gpgsign", "false")
                self._config("tag.gpgsign", "false")
                self._config("gc.auto", "0")
                self._raw_git(["symbolic-ref", "HEAD", "refs/heads/main"])

            self._config("core.autocrlf", "false")
            self._config("core.safecrlf", "false")
            self._config("core.quotepath", "false")
            # 快照恢复到新的运行目录后，core.worktree 仍指向上一次路径；统一改到当前工作区
            self._config("core.bare", "false")
            self._config("core.worktree", str(self.workspace))
            self._write_exclude()
            self._ready = True

    def _config(self, key: str, value: str) -> None:
        assert self._git_exe is not None
        subprocess.run(
            [self._git_exe, f"--git-dir={self.git_dir}", "config", key, value],
            env=_git_env(), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, **_popen_flags(),
        )

    def _raw_git(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        assert self._git_exe is not None
        cmd = [self._git_exe, f"--git-dir={self.git_dir}", *args]
        proc = subprocess.run(
            cmd, cwd=str(self.workspace), env=_git_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, **_popen_flags(),
        )
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:2000]
            raise HarnessError(f"git {' '.join(args)} 失败（exit={proc.returncode}）：{detail}")
        return proc

    def _git(self, args: list[str], *, check: bool = True, timeout: int = 120,
             input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        assert self._git_exe is not None
        cmd = [
            self._git_exe,
            "-c", "core.autocrlf=false",
            "-c", "core.safecrlf=false",
            "-c", "core.quotepath=false",
            f"--git-dir={self.git_dir}",
            f"--work-tree={self.workspace}",
            *args,
        ]
        try:
            proc = subprocess.run(
                cmd, cwd=str(self.workspace), env=_git_env(), input=input_text,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, **_popen_flags(),
            )
        except subprocess.TimeoutExpired as exc:
            raise HarnessError(f"git 命令超时（{timeout}s）：{' '.join(args)}") from exc
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:2000]
            raise HarnessError(f"git {' '.join(args)} 失败（exit={proc.returncode}）：{detail}")
        return proc

    def _write_exclude(self) -> None:
        info = self.git_dir / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "exclude").write_text(_EXCLUDE, encoding="utf-8")

    def _head(self) -> str | None:
        proc = self._git(["rev-parse", "--verify", "HEAD"], check=False)
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None

    # ---------------------------------------------------------------- 查询

    def _status_entries(self) -> list[dict[str, str]]:
        proc = self._git(["status", "--porcelain=v1", "--untracked-files=all"], check=False)
        entries: list[dict[str, str]] = []
        for line in proc.stdout.splitlines():
            if len(line) < 4:
                continue
            status, raw = line[:2], line[3:]
            if " -> " in raw and ("R" in status or "C" in status):
                old, new = raw.split(" -> ", 1)
                entries.append({"status": status, "path": new, "from": old})
            else:
                entries.append({"status": status, "path": raw})
        return entries

    def status(self) -> dict[str, Any]:
        """返回工作区变更、HEAD 与检查点数量。"""
        self._ensure_repo()
        with _GIT_LOCK:
            entries = self._status_entries()
            head = self._head()
            branch = self._git(["symbolic-ref", "--short", "HEAD"], check=False).stdout.strip() or None
            count = 0
            if head:
                count = int(self._git(["rev-list", "--count", "HEAD"], check=False).stdout.strip() or 0)
            counts: dict[str, int] = {"modified": 0, "added": 0, "deleted": 0, "renamed": 0, "untracked": 0}
            for item in entries:
                code = item["status"]
                if code == "??":
                    counts["untracked"] += 1
                else:
                    counts["modified"] += "M" in code
                    counts["added"] += "A" in code
                    counts["deleted"] += "D" in code
                    counts["renamed"] += "R" in code or "C" in code
        return {
            "workspace": str(self.workspace),
            "git_dir": str(self.git_dir),
            "branch": branch,
            "head": head[:7] if head else None,
            "head_full": head,
            "checkpoint_count": count,
            "dirty": bool(entries),
            "counts": counts,
            "changes": entries[:MAX_STATUS],
            "changes_truncated": len(entries) > MAX_STATUS,
        }

    def diff(self, max_chars: int = MAX_OUTPUT) -> dict[str, Any]:
        """返回工作区相对最后一次检查点的 unified diff；未跟踪文件也包含在内。"""
        self._ensure_repo()
        limit = max(1000, min(int(max_chars or MAX_OUTPUT), 200_000))
        with _GIT_LOCK:
            head = self._head()
            self._git(["add", "-N", "--", "."], check=False)
            try:
                proc = self._git(["diff", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/"], check=False)
            finally:
                # 还原索引，避免 diff 调用改变 status 的显示
                if head:
                    self._git(["reset", "-q", "--mixed", "HEAD"], check=False)
                else:
                    self._git(["read-tree", "--empty"], check=False)
        patch, truncated = _truncate(proc.stdout, limit)
        return {
            "head": head[:7] if head else None,
            "patch": patch,
            "truncated": truncated,
        }

    # ---------------------------------------------------------------- 检查点

    def checkpoint(self, message: str = "") -> dict[str, Any]:
        """把当前工作区保存成一个影子 git 提交。"""
        self._ensure_repo()
        text = (message or "").strip()[:200] or datetime.now().strftime("checkpoint %Y-%m-%d %H:%M:%S")
        with _GIT_LOCK:
            self._git(["add", "-A", "--", "."])
            self._git(["commit", "--allow-empty", "-m", text], timeout=120)
            head = self._head()
            assert head is not None
            files_proc = self._git(["show", "--pretty=format:", "--name-only", "HEAD"], check=False)
            files = [line.strip() for line in files_proc.stdout.splitlines() if line.strip()]
            ts = int(self._git(["show", "-s", "--format=%ct", "HEAD"], check=False).stdout.strip() or 0)
        return {
            "commit": head,
            "short": head[:7],
            "message": text,
            "timestamp": datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None,
            "files": files[:MAX_STATUS],
            "file_count": len(files),
        }

    def checkpoints(self, limit: int = 20) -> list[dict[str, Any]]:
        """按时间倒序返回检查点。"""
        self._ensure_repo()
        count = max(1, min(int(limit or 20), 100))
        with _GIT_LOCK:
            if not self._head():
                return []
            proc = self._git(["log", f"-n{count}", "--format=%H%x1f%h%x1f%ct%x1f%s"], check=False)
        result: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            commit, short, ts, subject = parts[0], parts[1], parts[2], "\x1f".join(parts[3:])
            result.append({
                "commit": commit,
                "short": short,
                "timestamp": datetime.fromtimestamp(int(ts), timezone.utc).isoformat() if ts.isdigit() else None,
                "message": subject,
            })
        return result

    def restore(self, commit: str | None = None, *, clean: bool = False,
                save_current: bool = True) -> dict[str, Any]:
        """恢复到指定检查点；默认 HEAD。save_current 会先把当前改动存成新检查点。"""
        self._ensure_repo()
        with _GIT_LOCK:
            previous = self._head()
            target = (commit or "").strip() or "HEAD"
            if target.startswith("-"):
                raise HarnessError(f"非法检查点：{target}")
            if not previous and target == "HEAD":
                raise HarnessError("还没有任何检查点，无法恢复")
            rev_proc = self._git(["rev-parse", "--verify", f"{target}^{{commit}}"], check=False)
            if rev_proc.returncode != 0:
                raise HarnessError(f"找不到检查点：{target}")
            rev = rev_proc.stdout.strip()

            saved = None
            if save_current and self._status_entries():
                saved = self.checkpoint("restore 前自动保存")

            self._git(["reset", "--hard", rev], timeout=120)
            removed: list[str] = []
            if clean:
                dry = self._git(["clean", "-f", "-d", "-n"], check=False).stdout
                for line in dry.splitlines():
                    if line.startswith("Would remove "):
                        removed.append(line[len("Would remove "):])
                self._git(["clean", "-f", "-d"], check=False)
        return {
            "target": target,
            "commit": rev,
            "previous": previous[:7] if previous else None,
            "saved": saved,
            "clean": clean,
            "removed_untracked": removed,
        }

    # ---------------------------------------------------------------- 编辑与补丁

    def resolve_path(self, path: str, *, must_exist: bool = False) -> Path:
        """把路径规范到工作区内，并拒绝平台目录与越界路径。"""
        raw = str(path or "").strip()
        if not raw or "\x00" in raw:
            raise HarnessError("路径不能为空")
        candidate = Path(raw).expanduser()
        resolved = candidate.resolve() if candidate.is_absolute() else (self.workspace / candidate).resolve()
        if not is_within(resolved, self.workspace):
            raise HarnessError(f"路径超出工作区：{raw}")
        rel = resolved.relative_to(self.workspace)
        if rel.parts and rel.parts[0] in (".git", ".agent"):
            raise HarnessError(f"该路径由平台管理，不能修改：{rel.as_posix()}")
        if must_exist and not resolved.exists():
            raise HarnessError(f"文件不存在：{rel.as_posix()}")
        return resolved

    def edit_file(self, path: str, old: str, new: str, *, replace_all: bool = False) -> dict[str, Any]:
        """精确字符串替换；默认要求 old 只出现一次。"""
        if not old:
            raise HarnessError("old 不能为空")
        target = self.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise HarnessError(f"不是文件：{path}")
        raw = target.read_bytes()
        text, encoding, bom = _decode_text(raw)
        count = text.count(old)
        if count == 0:
            raise HarnessError("未找到要替换的文本")
        if count > 1 and not replace_all:
            raise HarnessError(f"要替换的文本出现 {count} 次；请提供更多上下文或设置 replace_all")
        updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        out = _encode_text(updated, encoding, bom)
        target.write_bytes(out)
        return {
            "path": target.relative_to(self.workspace).as_posix(),
            "replacements": count if replace_all else 1,
            "encoding": encoding,
            "bytes_before": len(raw),
            "bytes_after": len(out),
        }

    def _validate_patch(self, patch: str) -> list[str]:
        paths: list[str] = []
        for raw in _patch_paths(patch):
            path = raw
            if path.startswith(("a/", "b/")):
                path = path[2:]
            if not path:
                continue
            if "\\" in path:
                raise HarnessError(f"补丁路径不能包含反斜杠：{raw}")
            if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
                raise HarnessError(f"补丁路径必须是相对路径：{raw}")
            normalized = posixpath.normpath(path)
            if normalized in ("", "."):
                continue
            if normalized == ".." or normalized.startswith("../"):
                raise HarnessError(f"补丁路径超出工作区：{raw}")
            if normalized.split("/", 1)[0] in (".git", ".agent"):
                raise HarnessError(f"补丁不能修改平台目录：{raw}")
            resolved = (self.workspace / normalized).resolve()
            if not is_within(resolved, self.workspace):
                raise HarnessError(f"补丁路径超出工作区：{raw}")
            paths.append(normalized)
        return sorted(set(paths))

    def apply_patch(self, patch: str) -> dict[str, Any]:
        """应用补丁：支持 Codex 的 ``*** Begin Patch`` 格式与 unified diff。"""
        if not patch or not patch.strip():
            raise HarnessError("补丁不能为空")
        if len(patch) > MAX_PATCH:
            raise HarnessError(f"补丁超过大小上限（{MAX_PATCH} 字符）")
        if patch.lstrip().startswith("*** Begin Patch"):
            return self._apply_codex_patch(patch)
        files = self._validate_patch(patch)
        self._ensure_repo()
        with _GIT_LOCK:
            self._git(["apply", "--check", "--whitespace=nowarn", "-p1"], input_text=patch)
            self._git(["apply", "--whitespace=nowarn", "-p1"], input_text=patch)
            entries = self._status_entries()
        return {
            "files": files,
            "change_count": len(entries),
            "changes": entries[:MAX_STATUS],
        }

    def _apply_codex_hunks(self, text: str, hunks: list[list[str]]) -> str:
        newline = "\r\n" if "\r\n" in text else "\n"
        trailing = text.endswith(("\n", "\r"))
        lines = text.splitlines()
        cursor = 0
        for hunk in hunks:
            old: list[str] = []
            new: list[str] = []
            for raw in hunk:
                if raw.startswith(" "):
                    old.append(raw[1:])
                    new.append(raw[1:])
                elif raw.startswith("-"):
                    old.append(raw[1:])
                elif raw.startswith("+"):
                    new.append(raw[1:])
                elif raw == "":
                    old.append("")
                    new.append("")
            if old:
                found = next((index for index in range(cursor, len(lines) - len(old) + 1)
                              if lines[index:index + len(old)] == old), None)
                if found is None:
                    raise HarnessError("Codex 补丁的上下文与当前文件不匹配")
            else:
                found = cursor
            lines[found:found + len(old)] = new
            cursor = found + len(new)
        return newline.join(lines) + (newline if trailing else "")

    def _apply_codex_patch(self, patch: str) -> dict[str, Any]:
        lines = patch.splitlines()
        if not lines or lines[0].strip() != "*** Begin Patch":
            raise HarnessError("Codex 补丁必须以 *** Begin Patch 开头")
        index = 1
        changed: list[str] = []
        while index < len(lines):
            line = lines[index]
            if line.strip() == "*** End Patch":
                break
            if line.startswith("*** Add File:"):
                raw_path = line.split(":", 1)[1].strip()
                target = self.resolve_path(raw_path)
                if target.exists():
                    raise HarnessError(f"要新增的文件已存在：{raw_path}")
                index += 1
                content: list[str] = []
                while index < len(lines) and not lines[index].startswith("*** "):
                    if not lines[index].startswith("+"):
                        raise HarnessError("Add File 的每一行都必须以 + 开头")
                    content.append(lines[index][1:])
                    index += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("\n".join(content) + ("\n" if content else ""), encoding="utf-8")
                changed.append(raw_path)
                continue
            if line.startswith("*** Delete File:"):
                raw_path = line.split(":", 1)[1].strip()
                target = self.resolve_path(raw_path, must_exist=True)
                if not target.is_file():
                    raise HarnessError(f"不是文件：{raw_path}")
                target.unlink()
                changed.append(raw_path)
                index += 1
                continue
            if line.startswith("*** Update File:"):
                raw_path = line.split(":", 1)[1].strip()
                target = self.resolve_path(raw_path, must_exist=True)
                index += 1
                hunks: list[list[str]] = []
                move_to: str | None = None
                sections = ("*** Add File:", "*** Delete File:", "*** Update File:", "*** End Patch")
                while index < len(lines) and not lines[index].startswith(sections):
                    current = lines[index]
                    if current.startswith("*** Move to:"):
                        move_to = current.split(":", 1)[1].strip()
                        index += 1
                        continue
                    if current.startswith("@@"):
                        index += 1
                        hunk: list[str] = []
                        while index < len(lines) and not lines[index].startswith(("@@", "*** ")):
                            body = lines[index]
                            if body.startswith((" ", "+", "-")) or body == "":
                                hunk.append(body)
                                index += 1
                            elif body.startswith("\\"):
                                index += 1
                            else:
                                raise HarnessError(f"无法识别的补丁行：{body[:80]}")
                        hunks.append(hunk)
                        continue
                    index += 1
                if hunks:
                    text, encoding, bom = _decode_text(target.read_bytes())
                    target.write_bytes(_encode_text(self._apply_codex_hunks(text, hunks), encoding, bom))
                if move_to:
                    destination = self.resolve_path(move_to)
                    if destination.exists():
                        raise HarnessError(f"移动目标已存在：{move_to}")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    target.replace(destination)
                    changed.append(move_to)
                else:
                    changed.append(raw_path)
                continue
            index += 1
        if not changed:
            raise HarnessError("补丁没有产生任何改动")
        unique = sorted(set(changed))
        return {"files": unique, "change_count": len(unique), "changes": [], "format": "codex"}

    # ---------------------------------------------------------------- 计划

    def update_plan(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """保存计划任务（Todo/Plan）：支持优先级、依赖 DAG、负责人、验收标准、产物与备注。

        - 状态：pending / in_progress / completed / blocked / cancelled，同一时间最多一个 in_progress；
        - 依赖：``depends_on`` 引用其他步骤 id，校验引用存在且无循环依赖；
        - 每次更新递增 ``version`` 并输出各状态汇总，便于验收与进度回灌。
        """
        if not isinstance(steps, list) or not steps:
            raise HarnessError("计划必须是非空列表")
        allowed = {"pending", "in_progress", "completed", "blocked", "cancelled"}
        priorities = {"high", "medium", "low"}
        previous = self.read_plan()
        try:
            version = int(previous.get("version") or 0) + 1
        except (TypeError, ValueError):
            version = 1
        normalized: list[dict[str, Any]] = []
        in_progress = 0
        seen_ids: set[str] = set()
        for index, raw in enumerate(steps):
            if not isinstance(raw, dict):
                raise HarnessError("每个计划步骤必须是对象")
            title = str(raw.get("step") or raw.get("title") or "").strip()
            status = str(raw.get("status") or "pending").strip()
            if not title:
                raise HarnessError("计划步骤不能为空")
            if status not in allowed:
                raise HarnessError(f"计划状态必须是 {sorted(allowed)}")
            step_id = str(raw.get("id") or f"task-{index + 1}").strip() or f"task-{index + 1}"
            if step_id in seen_ids:
                raise HarnessError(f"计划步骤 id 重复：{step_id}")
            seen_ids.add(step_id)
            in_progress += status == "in_progress"
            depends = raw.get("depends_on") or raw.get("deps") or []
            if isinstance(depends, str):
                depends = [part.strip() for part in depends.split(",") if part.strip()]
            if not isinstance(depends, list):
                raise HarnessError("depends_on 必须是列表或逗号分隔字符串")
            depends_on = [str(item).strip() for item in depends if str(item).strip()]
            priority = str(raw.get("priority") or "medium").strip().lower()
            item: dict[str, Any] = {
                "id": step_id,
                "step": title,
                "status": status,
                "priority": priority if priority in priorities else "medium",
                "depends_on": depends_on,
                "owner": str(raw.get("owner") or "").strip(),
                "acceptance": str(raw.get("acceptance") or "").strip(),
                "artifacts": [str(name) for name in (raw.get("artifacts") or [])][:50] if isinstance(raw.get("artifacts"), list) else [],
                "notes": str(raw.get("notes") or "").strip()[:2000],
            }
            normalized.append(item)
        if in_progress > 1:
            raise HarnessError("同一时间只能有一个 in_progress 步骤")
        by_id = {item["id"]: item for item in normalized}
        for item in normalized:
            for dep in item["depends_on"]:
                if dep not in by_id:
                    raise HarnessError(f"步骤 {item['id']} 依赖不存在的步骤：{dep}")
                if dep == item["id"]:
                    raise HarnessError(f"步骤 {item['id']} 不能依赖自身")
        # 依赖 DAG 环检测（三色 DFS）
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str) -> None:
            if node in visited:
                return
            if node in visiting:
                raise HarnessError(f"计划步骤存在循环依赖：{node}")
            visiting.add(node)
            for dep in by_id[node]["depends_on"]:
                visit(dep)
            visiting.discard(node)
            visited.add(node)

        for step_id in by_id:
            visit(step_id)
        summary = {
            "total": len(normalized),
            "pending": sum(1 for item in normalized if item["status"] == "pending"),
            "in_progress": in_progress,
            "completed": sum(1 for item in normalized if item["status"] == "completed"),
            "blocked": sum(1 for item in normalized if item["status"] == "blocked"),
            "cancelled": sum(1 for item in normalized if item["status"] == "cancelled"),
        }
        updated = datetime.now(timezone.utc).isoformat()
        payload = {"steps": normalized, "summary": summary, "version": version, "updated_at": updated}
        path = self.workspace / ".agent" / "harness" / "plan.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def plan_summary_text(self) -> str:
        """把当前计划压缩成一行摘要，供进度检查/提示词注入。"""
        plan = self.read_plan()
        steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
        if not steps:
            return ""
        parts = []
        for item in steps[:12]:
            if not isinstance(item, dict):
                continue
            mark = {"completed": "[x]", "in_progress": "[~]", "blocked": "[!]", "cancelled": "[-]"}.get(
                str(item.get("status") or "pending"), "[ ]")
            parts.append(f"{mark} {item.get('step', '')}")
        summary = plan.get("summary") if isinstance(plan.get("summary"), dict) else {}
        head = f"计划 v{plan.get('version', 1)}：完成 {summary.get('completed', 0)}/{summary.get('total', len(steps))}"
        return head + "\n" + "\n".join(parts)

    def read_plan(self) -> dict[str, Any]:
        path = self.workspace / ".agent" / "harness" / "plan.json"
        if not path.is_file():
            return {"steps": [], "updated_at": None}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"steps": [], "updated_at": None}
        return data if isinstance(data, dict) else {"steps": [], "updated_at": None}

    # ---------------------------------------------------------------- 测试

    def run_tests(self, command: str | None = None, *, timeout: int = 600) -> dict[str, Any]:
        """执行测试；command 为空时按项目文件自动识别。测试失败不算异常。"""
        seconds = max(5, min(int(timeout or 600), 3600))
        if command and str(command).strip():
            text = str(command).strip()
            if _DANGEROUS.search(text):
                raise HarnessError("命令包含被禁止的破坏性操作")
            spec: dict[str, Any] = {"command": text, "kind": "custom", "reason": "显式命令"}
            shell = True
        else:
            detected = detect_test_command(self.workspace)
            if detected is None:
                raise HarnessError("未识别测试命令；请显式提供 command")
            spec = detected
            shell = _needs_shell(spec["command"])
        original = spec["command"]
        if self.sandbox_mode != "danger-full-access":
            try:
                if shell:
                    spec["command"] = wrap_command(["sh", "-c", str(original)], workspace=self.workspace,
                                                   mode=self.sandbox_mode, network_access=self.network_access)
                    shell = False
                else:
                    spec["command"] = wrap_command([str(item) for item in original], workspace=self.workspace,
                                                   mode=self.sandbox_mode, network_access=self.network_access)
            except RuntimeError as exc:
                raise HarnessError(str(exc)) from exc
        result = _run_process(spec["command"], cwd=self.workspace, timeout=seconds, shell=shell)
        result["command"] = original if isinstance(original, str) else " ".join(
            shlex.quote(str(item)) for item in original
        )
        result["sandbox_mode"] = self.sandbox_mode
        return {"ok": result["exit_code"] == 0 and not result["timed_out"], **spec, **result}

    def run_build(self, command: str | None = None, *, timeout: int = 900) -> dict[str, Any]:
        """编译/构建工作区；command 为空时按工程文件自动识别语言与构建命令。"""
        seconds = max(10, min(int(timeout or 900), 3600))
        if command and str(command).strip():
            text = str(command).strip()
            if _DANGEROUS.search(text):
                raise HarnessError("命令包含被禁止的破坏性操作")
            spec: dict[str, Any] = {"command": text, "kind": "custom", "reason": "显式命令"}
            shell = True
        else:
            detected = detect_build_command(self.workspace)
            if detected is None:
                raise HarnessError("未识别构建方式；请在 command 里显式提供编译命令")
            spec = detected
            shell = _needs_shell(spec["command"])
        original = spec["command"]
        if self.sandbox_mode != "danger-full-access":
            try:
                if shell:
                    spec["command"] = wrap_command(["sh", "-c", str(original)], workspace=self.workspace,
                                                   mode=self.sandbox_mode, network_access=self.network_access)
                    shell = False
                else:
                    spec["command"] = wrap_command([str(item) for item in original], workspace=self.workspace,
                                                   mode=self.sandbox_mode, network_access=self.network_access)
            except RuntimeError as exc:
                raise HarnessError(str(exc)) from exc
        result = _run_process(spec["command"], cwd=self.workspace, timeout=seconds, shell=shell)
        result["command"] = original if isinstance(original, str) else " ".join(
            shlex.quote(str(item)) for item in original
        )
        result["sandbox_mode"] = self.sandbox_mode
        payload = {"ok": result["exit_code"] == 0 and not result["timed_out"], **spec, **result}
        # CMake 首次只做了配置：紧接着执行真正的编译，返回两段结果
        if spec.get("kind") == "cmake-configure" and payload["ok"]:
            build = self.run_build(f'cmake --build "{self.workspace / ".agent" / "build"}"', timeout=seconds)
            return {"ok": bool(build.get("ok")), "kind": "cmake-build", "reason": spec.get("reason"),
                    "configure": payload, "build": build, **build}
        return payload
