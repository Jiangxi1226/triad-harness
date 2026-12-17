"""模型密钥的静态加密（AES-256-GCM）。

数据密钥优先取 ``PLATFORM_SECRET_ENCRYPTION_KEY``（base64 编码的 32 字节）；未配置时由签名密钥经 HKDF 派生。
密文格式 ``v1.<nonce>.<ciphertext>``，两段均为 urlsafe base64。
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_CONTEXT = b"agent-platform/tenant-secrets/v1"


class SecretError(ValueError):
    """密钥配置错误或密文无法解密（例如数据密钥已被更换）。"""


def _data_key() -> bytes:
    from .config import get_settings

    configured = get_settings().secret_encryption_key.strip()
    if configured:
        try:
            key = base64.b64decode(configured, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise SecretError("PLATFORM_SECRET_ENCRYPTION_KEY 必须是 base64 编码的 32 字节密钥") from exc
        if len(key) != 32:
            raise SecretError("PLATFORM_SECRET_ENCRYPTION_KEY 必须是 base64 编码的 32 字节密钥")
        return key
    material = get_settings().resolve_secret_key().encode("utf-8")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_CONTEXT).derive(material)


def generate_data_key() -> str:
    """生成一把新的数据密钥（base64），供运维写入 PLATFORM_SECRET_ENCRYPTION_KEY。"""
    return base64.b64encode(os.urandom(32)).decode("ascii")


def encrypt_secret(plain: str) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_data_key()).encrypt(nonce, plain.encode("utf-8"), _CONTEXT)
    return "v1.{}.{}".format(base64.urlsafe_b64encode(nonce).decode("ascii"), base64.urlsafe_b64encode(ciphertext).decode("ascii"))


def decrypt_secret(token: str) -> str:
    """解密密文；密文被篡改或数据密钥不匹配时抛 SecretError。"""
    version, separator, rest = token.partition(".")
    nonce_b64, separator2, ciphertext_b64 = rest.partition(".")
    if version != "v1" or not separator or not separator2:
        raise SecretError("无法识别的密文格式")
    try:
        nonce = base64.urlsafe_b64decode(nonce_b64.encode("ascii"))
        ciphertext = base64.urlsafe_b64decode(ciphertext_b64.encode("ascii"))
        plain = AESGCM(_data_key()).decrypt(nonce, ciphertext, _CONTEXT)
    except (InvalidTag, ValueError, binascii.Error) as exc:
        raise SecretError("密文无法解密：数据密钥不匹配或密文已被篡改") from exc
    return plain.decode("utf-8")
