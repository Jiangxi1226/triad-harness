"""网关凭证：Worker 代表某次运行访问 MCP 网关时使用的短期令牌。"""

from __future__ import annotations

import secrets
import time
from typing import Any

import jwt

TOOL_TOKEN_TTL_SECONDS = 2 * 60 * 60


def issue_tool_token(settings: Any, *, tenant_id: str, run_id: str, scopes: list[str] | None = None) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "typ": "tool",
        "tid": tenant_id,
        "rid": run_id,
        "scp": scopes or ["office", "corp", "harness", "web", "visual", "interaction", "finance"],
        "iat": now,
        "exp": now + TOOL_TOKEN_TTL_SECONDS,
        "jti": secrets.token_hex(6),
    }
    return jwt.encode(payload, settings.resolve_secret_key(), algorithm="HS256")


def verify_tool_token(secret: str, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "tool" or not payload.get("tid"):
        return None
    return payload
