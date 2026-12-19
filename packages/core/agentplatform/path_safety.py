"""MCP 工具文件路径边界：把内置办公/视觉等工具的文件访问限制在当前会话工作区内。

网关转发工具调用前按运行所属会话设置 allowed roots；独立运行（单测/直接调用）时
退回平台工作区根目录与系统临时目录，同时始终拒绝凭据、系统配置等敏感路径。
"""

from __future__ import annotations

import os
import tempfile
from contextvars import ContextVar
from pathlib import Path

_ALLOWED_ROOTS: ContextVar[tuple[str, ...] | None] = ContextVar("allowed_workspace_roots", default=None)

# 命中任一片段即拒绝：凭据、系统配置、浏览器资料、备份库等
SENSITIVE_PARTS = (
    ".ssh", ".aws", ".azure", ".gcp", ".kube", ".docker", ".gnupg", ".netrc", ".git-credentials",
    ".npmrc", ".pypirc", ".pgpass", ".my.cnf", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    ".env", ".env.local", "credentials", "credentials.json", "secrets", "secrets.json",
    "login data", "cookies", "key4.db", "logins.json", "cert9.db",
    "shadow", "passwd", "sam", "ntds.dit", "system32", "config/sam",
    "docker.sock", "kubernetes.io", "serviceaccount",
)
SENSITIVE_NAMES = (
    ".ssh", ".aws", ".kube", ".docker", ".gnupg", ".git-credentials", ".netrc", ".env",
    "id_rsa", "id_ed25519", "login data", "cookies", "shadow", "sam",
)


def set_allowed_roots(roots: list[str] | tuple[str, ...] | None) -> object:
    cleaned = tuple(str(Path(r).expanduser().resolve()) for r in (roots or []) if str(r).strip())
    return _ALLOWED_ROOTS.set(cleaned or None)


def reset_allowed_roots(token: object) -> None:
    try:
        _ALLOWED_ROOTS.reset(token)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 - 上下文令牌跨线程时忽略重置失败
        pass


def _fallback_roots() -> list[Path]:
    from .config import get_settings

    try:
        settings = get_settings()
        roots = [Path(settings.workspace_root).expanduser().resolve()]
        roots.extend(Path(p).expanduser().resolve() for p in getattr(settings, "add_dir_roots", []) or [])
    except Exception:  # noqa: BLE001
        roots = []
    roots.append(Path(tempfile.gettempdir()).resolve())
    return roots


def allowed_roots() -> list[Path]:
    explicit = _ALLOWED_ROOTS.get()
    if explicit:
        return [Path(item) for item in explicit]
    return _fallback_roots()


def is_sensitive_path(path: Path) -> bool:
    lowered = [part.lower().rstrip(".") for part in path.parts]
    name = (path.name or "").lower()
    if name in SENSITIVE_NAMES or any(name.endswith(ext) for ext in (".pem", ".key", ".p12", ".pfx", ".kdbx")):
        return True
    for part in lowered:
        if part in SENSITIVE_NAMES:
            return True
    text = str(path).replace("\\", "/").lower()
    return any(fragment in text for fragment in SENSITIVE_PARTS)


def resolve_workspace_path(value: str | Path, *, must_exist: bool = False) -> Path:
    """把工具入参路径限制在工作区（或允许根）内；越界、凭据路径一律抛 ValueError。"""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("路径不能为空")
    if "\x00" in raw:
        raise ValueError("路径包含非法字符")
    if raw.startswith("~"):
        raise ValueError("不允许访问用户主目录")
    candidate = Path(raw)
    roots = allowed_roots()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    resolved = candidate.expanduser().resolve(strict=False)
    inside = any(resolved == root or root in resolved.parents for root in roots)
    if not inside:
        raise ValueError("路径越界：只允许访问当前工作区内的文件")
    if is_sensitive_path(resolved):
        raise ValueError("拒绝访问凭据或系统敏感路径")
    if must_exist and not resolved.exists():
        raise ValueError(f"文件不存在：{raw}")
    return resolved


def ensure_path_allowed(value: str | Path):
    """兼容别名：校验并返回解析后的绝对路径。"""
    return resolve_workspace_path(value)
