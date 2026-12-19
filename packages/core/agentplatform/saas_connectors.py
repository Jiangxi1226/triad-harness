"""办公套件 SaaS MCP 连接器：目录、配置校验、凭据与出网策略。

凭证只保存环境变量名（``credential_env``），运行时由 Worker 从进程环境解析并注入请求头，
不写入蓝图数据、不进入模型上下文、不在 API 响应中回显。
"""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlparse

ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
CONNECTOR_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PRIVATE_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".corp", ".lan")
METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata"}

PROVIDERS: dict[str, dict[str, Any]] = {
    "tencent_docs": {
        "name": "腾讯文档", "hosts": ["docs.qq.com", "open.docs.qq.com"],
        "scopes": ["docs.read", "docs.write", "sheet.read", "sheet.write", "ppt.generate", "space.manage"],
        "credential_env": "TENCENT_DOCS_TOKEN",
        "description": "腾讯文档官方 Skill/MCP：在线文档、智能表格、AI PPT、跨表读写与空间管理",
        "docs_url": "https://docs.qq.com/open/document/mcp/skill/",
    },
    "feishu": {
        "name": "飞书", "hosts": ["open.feishu.cn", "api.feishu.cn"],
        "scopes": ["doc.read", "doc.write", "sheet.read", "sheet.write", "im.message", "calendar.read", "mail.read"],
        "credential_env": "FEISHU_MCP_TOKEN",
        "description": "飞书文档 / 多维表格 / 消息 / 日程 / 邮箱 MCP 连接器",
        "docs_url": "https://open.feishu.cn/document/",
    },
    "dingtalk": {
        "name": "钉钉", "hosts": ["api.dingtalk.com"],
        "scopes": ["doc.read", "doc.write", "sheet.read", "sheet.write", "im.message", "calendar.read"],
        "credential_env": "DINGTALK_MCP_TOKEN",
        "description": "钉钉文档 / 表格 / 消息 / 日程 MCP 连接器",
        "docs_url": "https://open.dingtalk.com/document/",
    },
    "wecom": {
        "name": "企业微信", "hosts": ["qyapi.weixin.qq.com"],
        "scopes": ["doc.read", "doc.write", "sheet.read", "sheet.write", "im.message", "approval.read"],
        "credential_env": "WECOM_MCP_TOKEN",
        "description": "企业微信文档 / 表格 / 消息 / 审批 MCP 连接器",
        "docs_url": "https://developer.work.weixin.qq.com/document/",
    },
    "email": {
        "name": "邮箱", "hosts": [],
        "scopes": ["mail.read", "mail.send", "mail.draft"],
        "credential_env": "EMAIL_MCP_TOKEN",
        "description": "外部邮箱 MCP 连接器（需显式配置 allowed_hosts 出网白名单）",
        "docs_url": "",
    },
    "calendar": {
        "name": "日程", "hosts": [],
        "scopes": ["calendar.read", "calendar.write"],
        "credential_env": "CALENDAR_MCP_TOKEN",
        "description": "外部日程 MCP 连接器（需显式配置 allowed_hosts 出网白名单）",
        "docs_url": "",
    },
}

_RAW_SECRET_KEYS = {"token", "secret", "password", "api_key", "apikey", "access_token", "client_secret",
                     "authorization", "bearer", "cookie"}


def catalog() -> list[dict[str, Any]]:
    return [{
        "provider": pid, "name": spec["name"], "description": spec["description"], "hosts": list(spec["hosts"]),
        "scopes": list(spec["scopes"]), "credential_env": spec["credential_env"], "docs_url": spec["docs_url"],
    } for pid, spec in PROVIDERS.items()]


def _reject_raw_secrets(payload: dict[str, Any]) -> None:
    for key in payload:
        lowered = str(key).strip().lower()
        if lowered in _RAW_SECRET_KEYS or lowered.replace("-", "_") in _RAW_SECRET_KEYS:
            raise ValueError(
                f"不允许明文保存凭证字段 {key}；请只配置 credential_env 环境变量名，由运行时注入")
    for container in ("headers", "env"):
        nested = payload.get(container)
        if isinstance(nested, dict):
            for key, value in nested.items():
                if str(key).strip().lower() in ("authorization", "x-api-key", "cookie", "proxy-authorization"):
                    raise ValueError(f"不允许在 {container} 中明文保存认证头，请只配置 credential_env")
                if str(value).strip():
                    raise ValueError(f"不允许在 {container} 中明文保存凭证值，请只配置 credential_env")


def _host_in_allowlist(host: str, allow: list[str]) -> bool:
    for pattern in allow:
        pattern = pattern.lower().strip().rstrip(".")
        if not pattern:
            continue
        if host == pattern or host.endswith("." + pattern):
            return True
    return False


def validate_connector(payload: dict[str, Any]) -> dict[str, Any]:
    """校验 SaaS 连接器配置：https + 主机白名单 + 环境变量凭据 + 默认人工审批。"""
    if not isinstance(payload, dict):
        raise ValueError("连接器配置必须是对象")
    _reject_raw_secrets(payload)
    provider = str(payload.get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"不支持的 SaaS 提供方：{provider or '空'}（可选：{', '.join(PROVIDERS)}）")
    spec = PROVIDERS[provider]
    url = str(payload.get("url") or "").strip()
    if any(ch.isspace() for ch in url) or "\x00" in url:
        raise ValueError("连接器 url 不能包含空白或控制字符")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("SaaS 连接器 url 必须使用 https 且包含主机名")
    if parsed.username or parsed.password:
        raise ValueError("SaaS 连接器 url 不允许携带用户名或密码")
    host = parsed.hostname.lower().rstrip(".")
    if host in METADATA_HOSTS or any(host.endswith(suffix) for suffix in PRIVATE_HOST_SUFFIXES):
        raise ValueError("SaaS 连接器 url 不允许指向内网或云元数据地址")
    allowed_hosts = payload.get("allowed_hosts") if isinstance(payload.get("allowed_hosts"), list) else []
    allowed_hosts = [str(item).strip().lower().rstrip(".") for item in allowed_hosts if str(item).strip()][:20]
    base_hosts = list(spec["hosts"])
    if base_hosts:
        if not _host_in_allowlist(host, base_hosts):
            raise ValueError(f"{spec['name']} 连接器域名 {host} 不在允许列表内（{', '.join(base_hosts)}）")
        effective_hosts = base_hosts
    else:
        if not allowed_hosts:
            raise ValueError(f"{spec['name']} 连接器必须显式配置 allowed_hosts 出网白名单")
        if not _host_in_allowlist(host, allowed_hosts):
            raise ValueError(f"连接器域名 {host} 不在 allowed_hosts 白名单内")
        effective_hosts = allowed_hosts
    credential_env = str(payload.get("credential_env") or spec["credential_env"]).strip()
    if not ENV_NAME_RE.match(credential_env):
        raise ValueError("credential_env 必须是合法的环境变量名（大写字母、数字、下划线）")
    raw_scopes = payload.get("scopes") if isinstance(payload.get("scopes"), list) else list(spec["scopes"])
    scopes: list[str] = []
    for scope in raw_scopes:
        text = str(scope).strip()
        if text not in spec["scopes"]:
            raise ValueError(f"{spec['name']} 不支持 scope：{text}")
        if text not in scopes:
            scopes.append(text)
    if not scopes:
        raise ValueError("连接器至少需要一个 scope")
    return {
        "provider": provider, "provider_name": spec["name"], "name": str(payload.get("name") or spec["name"])[:80],
        "url": url, "host": host, "allowed_hosts": effective_hosts, "scopes": scopes,
        "credential_env": credential_env, "description": str(payload.get("description") or spec["description"])[:400],
        "approval_required": True, "tools": [str(tool) for tool in (payload.get("tools") or [])][:60]
        if isinstance(payload.get("tools"), list) else [],
        "imported_at": payload.get("imported_at") or "",
    }


def credential_present(cfg: dict[str, Any]) -> bool:
    env_name = str((cfg or {}).get("credential_env") or "")
    return bool(env_name and os.environ.get(env_name))


def runtime_headers(cfg: dict[str, Any]) -> dict[str, str]:
    """运行时解析环境变量凭据并转换为请求头；未配置时返回空 dict。"""
    token = os.environ.get(str((cfg or {}).get("credential_env") or ""), "").strip()
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def public_connector(cfg: dict[str, Any], *, enabled: bool = True) -> dict[str, Any]:
    """对外展示字段：绝不回显任何凭据值。"""
    return {
        "provider": str(cfg.get("provider") or ""), "provider_name": str(cfg.get("provider_name") or ""),
        "name": str(cfg.get("name") or ""), "url": str(cfg.get("url") or ""), "host": str(cfg.get("host") or ""),
        "allowed_hosts": list(cfg.get("allowed_hosts") or []), "scopes": list(cfg.get("scopes") or []),
        "credential_env": str(cfg.get("credential_env") or ""), "credential_present": credential_present(cfg),
        "description": str(cfg.get("description") or ""), "approval_required": bool(cfg.get("approval_required", True)),
        "tools": list(cfg.get("tools") or []), "enabled": bool(enabled),
    }
