"""参数与文本脱敏：工具调用参数落库前统一处理，Worker 与 MCP 网关共用同一套规则。

两层规则同时生效：
1. 键名含敏感词（token、password、secret、api_key、authorization、cookie）的值整项替换为 ``***``；
2. 字符串值里长得像凭据的片段（Bearer 令牌、sk- 密钥、JWT、AKIA 密钥、私钥块、连接串/键值对里的口令）替换为 ``***``。
"""

from __future__ import annotations

import re
from typing import Any, Callable

REDACT_KEYS = (
    "token", "password", "passwd", "secret", "api_key", "apikey", "access_key", "private_key",
    "authorization", "cookie", "credential",
)
MASK = "***"


def _mask_kv(match: re.Match[str]) -> str:
    # 保留键名与冒号/等号，只遮蔽凭据值；若值已经是 *** 则不重复处理
    value = match.group(4)
    if value == MASK:
        return match.group(0)
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{MASK}{match.group(3)}"


def _mask_cn(match: re.Match[str]) -> str:
    value = match.group(3)
    if value == MASK:
        return match.group(0)
    return f"{match.group(1)}{match.group(2)}{MASK}"


def _mask_dsn(match: re.Match[str]) -> str:
    return f"{match.group(1)}{MASK}{match.group(3)}"


_REPLACERS: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), MASK),
    (re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*"), MASK),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/]{8,}=*"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), MASK),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), MASK),
    (re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"), MASK),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"), MASK),
    (re.compile(r"(?i)((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql|sqlserver|oracle)://[^\s:/@]+:)([^\s/@]+)(@)"), _mask_dsn),
    (re.compile(r"://[^\s/:@]+:(?!\*\*\*@)[^\s/@]+@"), MASK),  # scheme://user:password@（跳过已脱敏）
    (re.compile(
        r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret|private[_-]?key|authorization)"
        r"(\s*[:=]\s*)([\"']?)([^\s\"',;]{4,})\3"
    ), _mask_kv),
    (re.compile(r"(密码|口令|令牌|密钥|私钥|连接串)(\s*[:：=]\s*)([^\s，。,;；]{4,})"), _mask_cn),
]
# 兼容外部仅查看模式的旧字段
SECRET_PATTERNS = tuple(pattern for pattern, _ in _REPLACERS)


def is_sensitive_key(key: str) -> bool:
    return any(marker in key.lower() for marker in REDACT_KEYS)


def redact_text(text: str) -> str:
    """对一段文本脱敏：凭据形态的片段整段遮蔽。"""
    for pattern, replacement in _REPLACERS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, *, sensitive_key: bool = False) -> Any:
    """递归处理字典与列表；敏感键名下的值不论类型一律遮蔽。"""
    if sensitive_key:
        return MASK
    if isinstance(value, dict):
        return {str(k): redact(v, sensitive_key=is_sensitive_key(str(k))) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_values(value: Any) -> Any:
    """只对字符串值做凭据形态脱敏，不改动键名（用于事件 data 等结构化字段，避免误伤 token_id 等标识）。"""
    if isinstance(value, dict):
        return {str(k): redact_values(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_values(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
