"""口令哈希与会话令牌。令牌只存在于 HttpOnly Cookie（BFF 模式），浏览器脚本不可读。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from typing import Any

import jwt

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
MIN_PASSWORD_LEN = 8


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def validate_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"口令至少 {MIN_PASSWORD_LEN} 位")
    if password.lower() in {"password", "12345678", "admin123"}:
        raise ValueError("口令过于简单")


def hash_password(password: str) -> str:
    validate_password_strength(password)
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        # 无口令账号也走一次派生，避免通过响应时间判断账号是否存在
        hashlib.scrypt(password.encode("utf-8"), salt=b"0" * 16, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
        return False
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=_unb64(salt_b64), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(dk, _unb64(hash_b64))
    except (ValueError, TypeError):
        return False


def issue_token(secret: str, *, user_id: str, tenant_id: str, ttl_minutes: int) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": user_id,
        "tid": tenant_id,
        "iat": now,
        "exp": now + ttl_minutes * 60,
        "jti": secrets.token_hex(8),
        "typ": "session",
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def parse_token(secret: str, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "session" or not payload.get("sub") or not payload.get("tid"):
        return None
    return payload


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def consteq(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a, b)
