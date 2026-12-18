"""Sandbox SPI：把租户配置解析成 Worker 可执行的沙箱策略（模式/网络/超时/输出上限）。

被 blueprint.runtime_spi 与 worker 执行期共同引用，避免「配置只落库、运行时不生效」。
"""

from __future__ import annotations

from typing import Any

SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")


def resolve_sandbox_policy(config: dict[str, Any] | None) -> dict[str, Any]:
    """把 SPI/治理页的 sandbox 配置归一成运行时策略。"""
    cfg = config or {}
    mode_explicit = bool(cfg.get("mode") or cfg.get("kind") in SANDBOX_MODES)
    mode = str(cfg.get("mode") or cfg.get("kind") or "workspace-write")
    if mode not in SANDBOX_MODES:
        mode = "workspace-write"
    network_explicit = bool(cfg.get("network") or cfg.get("network_access") is not None)
    network = str(cfg.get("network") or ("allow" if cfg.get("network_access") else "none"))
    if network not in ("none", "allowlist", "allow"):
        network = "none"
    allowlist = cfg.get("network_allowlist") if isinstance(cfg.get("network_allowlist"), list) else []
    try:
        timeout_s = max(1, min(int(cfg.get("timeout_s", 300)), 3600))
    except (TypeError, ValueError):
        timeout_s = 300
    try:
        max_output_kb = max(4, min(int(cfg.get("max_output_kb", 64)), 4096))
    except (TypeError, ValueError):
        max_output_kb = 64
    return {
        "mode": mode,
        "mode_explicit": mode_explicit,
        "network": network,
        "network_explicit": network_explicit,
        "network_allowlist": [str(host).strip() for host in allowlist if str(host).strip()][:50],
        "timeout_s": timeout_s,
        "max_output_kb": max_output_kb,
    }


def network_host_allowed(policy: dict[str, Any], host: str) -> bool:
    """网络策略判定：allow 放行全部，none 拒绝全部，allowlist 仅放行白名单域名及子域。"""
    network = str(policy.get("network") or "none")
    clean = (host or "").strip().lower().split(":")[0]
    if not clean:
        return network == "allow"
    if network == "allow":
        return True
    if network == "none":
        return False
    allowlist = [str(item).lower().lstrip(".") for item in (policy.get("network_allowlist") or [])]
    return any(clean == item or clean.endswith("." + item) for item in allowlist)


# 只读模式允许的命令前缀：严格白名单 + 禁止 shell 元字符与写操作
READONLY_CMD_PREFIXES = (
    "ls", "dir", "cat", "type ", "head", "tail", "grep", "findstr", "find ", "pwd", "cd ",
    "echo ", "wc ", "sort ", "uniq ", "git status", "git log", "git diff", "git show", "sed -n",
)
READONLY_DENY_TOKENS = (
    " -delete", " -exec", " -execdir", " -ok", " -fprint",
    " rm ", " del ", "mv ", "cp ", " touch ", "tee ", "chmod ", "chown ", "mkdir ", "rmdir ",
    "truncate ", "dd ", "ln ", "xargs", "eval ", "source ", "sudo",
)
SHELL_META_TOKENS = (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r")

NETWORK_EGRESS_PATTERNS = (
    "curl ", "curl.exe", "wget ", "invoke-webrequest", "invoke-restmethod", "http://", "https://",
    "pip install", "pip3 install", "npm install", "pnpm install", "yarn add", "git clone",
    "ssh ", "scp ", "rsync ", "nc ", "ncat ", "telnet ", "ftp ", "openssl s_client",
    "requests.", "urllib.request", "urlopen(", "socket.socket", "http.client", "aiohttp", "httpx",
)


def _egress_hosts(text: str) -> list[str]:
    import re as _re

    return _re.findall(r"https?://([^/\s\"'`]+)", text or "", flags=_re.IGNORECASE)


def readonly_command_denial(command: str) -> str | None:
    """只读模式命令判定：严格前缀白名单，拒绝 shell 元字符与删除/改写类命令。"""
    raw = str(command or "").strip()
    if not raw:
        return "只读模式禁止空命令"
    low = raw.lower()
    if any(meta in low for meta in SHELL_META_TOKENS):
        return "只读模式禁止 shell 重定向/管道/串联等元字符"
    if not low.startswith(READONLY_CMD_PREFIXES):
        return "沙箱为只读模式，仅允许只读命令"
    if any(token in (" " + low + " ") for token in READONLY_DENY_TOKENS):
        return "只读模式禁止写入或修改类命令参数"
    if low.startswith("find ") and any(flag in low for flag in (" -delete", " -exec", " -execdir", " -ok")):
        return "只读模式禁止 find 执行删除或命令"
    if low.startswith("sed -n") and " -i" in low:
        return "只读模式禁止 sed 原地修改"
    return None


def sandbox_command_denial(command: str, policy: dict[str, Any]) -> str | None:
    """按沙箱策略判定 shell 命令：只读模式禁写、断网/白名单模式禁未授权联网。"""
    policy = policy if isinstance(policy, dict) else {}
    mode = str(policy.get("mode") or "workspace-write")
    if mode == "read-only":
        reason = readonly_command_denial(command)
        if reason:
            return reason
    network = str(policy.get("network") or "none")
    if network != "allow":
        low = str(command or "").lower()
        if any(pattern in low for pattern in NETWORK_EGRESS_PATTERNS):
            if network == "none":
                return "沙箱网络策略为 none，禁止联网命令"
            hosts = _egress_hosts(command)
            if not hosts:
                return "无法确认联网命令的目标域名，网络白名单模式拒绝执行"
            if not all(network_host_allowed(policy, host) for host in hosts):
                return "命令访问的域名不在网络白名单内"
    return None


def normalize_workspace_path(raw: str, workspace: str) -> tuple[str, bool]:
    """把工具路径归一成工作区相对路径；返回 (相对路径, 是否越界)。"""
    text = str(raw or "").strip().replace("\\", "/")
    root = str(workspace or "").replace("\\", "/").rstrip("/")
    outside = False
    if text.startswith("/workspace/"):
        text = text[len("/workspace/"):]
    elif text == "/workspace":
        text = ""
    elif root and (text == root or text.startswith(root + "/")):
        text = text[len(root):].lstrip("/")
    elif text.startswith("/"):
        outside = True
    parts: list[str] = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                outside = True
                continue
            parts.pop()
            continue
        parts.append(part)
    if not parts:
        return (".." if outside else "."), outside
    return "/".join(parts), outside


def sandbox_path_denial(raw_path: str, workspace: str, policy: dict[str, Any], *, write: bool) -> str | None:
    """文件路径策略：只读禁止写；read-only / workspace-write 禁止越界到工作区之外。"""
    policy = policy if isinstance(policy, dict) else {}
    mode = str(policy.get("mode") or "workspace-write")
    if write and mode == "read-only":
        return "沙箱为只读模式，禁止写入文件"
    relative, outside = normalize_workspace_path(raw_path, workspace)
    if relative == "." and str(raw_path or "").strip():
        outside = False
    if mode in ("read-only", "workspace-write") and outside:
        return "沙箱为 workspace-write/read-only 模式，禁止访问工作区之外的路径"
    return None


def sandbox_file_editor_denial(command: str, path: str, workspace: str, policy: dict[str, Any]) -> str | None:
    """file_editor 工具的策略判定。"""
    cmd = str(command or "view").lower()
    return sandbox_path_denial(path, workspace, policy, write=cmd in ("create", "str_replace", "insert", "undo_edit"))
