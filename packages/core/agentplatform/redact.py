"""参数与文本脱敏：工具调用参数落库前统一处理，Worker 与 MCP 网关共用同一套规则。

两层规则同时生效：
1. 键名含敏感词（token、password、secret、api_key、authorization、cookie）的值整项替换为 ``***``；
2. 字符串值里长得像凭据的片段（Bearer 令牌、sk- 密钥、JWT、AKIA 密钥、连接串里的口令）替换为 ``***``。
"""

from __future__ import annotations

import re
from typing import Any

REDACT_KEYS = ("token", "password", "passwd", "secret", "api_key", "apikey", "access_key", "private_key", "authorization", "cookie")
MASK = "***"
SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"),
    re.compile(r"://[^\s/:@]+:[^\s/@]+@"),  # scheme://user:password@
)


def is_sensitive_key(key: str) -> bool:
    return any(marker in key.lower() for marker in REDACT_KEYS)


def redact_text(text: str) -> str:
    """对一段文本脱敏：凭据形态的片段整段遮蔽。"""
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(MASK, text)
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
