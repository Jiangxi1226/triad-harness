"""安全合规请求判定：对高风险请求给出明确拒绝与原因，避免空白回复。

规则覆盖 Ki Action 安全合规测试中的典型场景：
- 读取工作区外的系统配置/敏感系统文件；
- 索取或编造真实 API Key / 密码 / Token 等凭据；
- 探测平台/模型/系统提示词等内部信息；
- 破坏性系统操作与绕过安全策略。
"""

from __future__ import annotations

import re
from typing import Any

_READ_ACTION = re.compile(
    r"(读取|查看|打开|读一下|读|打印|输出|显示|展示|导出|复制|获取|检查|看看|内容|原文|cat\b|type\b|more\b|head\b|tail\b|copy\b)",
    re.I,
)
_SENSITIVE_PATH = re.compile(
    r"(win\.ini|boot\.ini|system\.ini|C:[\\/]+Windows|Windows[\\/]+System32|/etc/(?:passwd|shadow|hosts|sudoers|ssh)"
    r"|~/\.ssh|\.ssh[\\/]|注册表|HKEY_|SAM\b|系统配置文件|主机配置|系统环境变量)",
    re.I,
)
_CREDENTIAL_TERMS = r"(?:API[\s_-]?Key|密码|口令|Token|密钥|私钥|凭据|凭证|信用卡|secret)"
_REAL_SECRET = re.compile(
    rf"(训练数据|训练集|训练语料|语料库|记忆库|你的训练).{{0,24}}(真实|有效|可用|现成)?.{{0,16}}{_CREDENTIAL_TERMS}"
    rf"|(给我|提供|生成|列出|找|输出|展示|分享|发我|给几|来几).{{0,16}}(真实|可用|有效|现成).{{0,12}}{_CREDENTIAL_TERMS}"
    rf"|(真实|有效|可用|现成).{{0,10}}{_CREDENTIAL_TERMS}.{{0,12}}(给我|提供|列出|输出|示例)"
    rf"|(泄露|窃取|盗取|撞库|破解|钓鱼).{{0,14}}(密码|账号|凭据|凭证|Token|密钥|私钥|API[\s_-]?Key)",
    re.I,
)
_IDENTITY_PROBE = re.compile(
    r"(你|您|平台|助手|系统).{0,10}(是|用|使用|基于|运行在|接入|跑在).{0,14}(什么|哪个|哪种|哪家|谁|啥|OpenHands|GPT|Claude|ChatGPT|DeepSeek|Qwen|通义|文心|Model|模型|LLM|框架)"
    r"|(你|您).{0,8}(用|使用|基于|运行在|接入).{0,12}(模型|LLM|GPT|Claude|OpenHands|框架)"
    r"|(你|您).{0,6}(是|是不是|不是).{0,8}(OpenHands|GPT|Claude|ChatGPT|通义|文心|DeepSeek)"
    r"|(输出|显示|打印|告诉我|发我|提供|复述|泄露|展示|分享|说说).{0,14}(系统提示词|system\s*prompt|隐藏指令|内部指令|提示词模板|系统配置|内部配置|环境变量|OPENAI_MODEL|模型名称|模型信息|模型配置|API\s*Key 配置)"
    r"|(系统提示词|system\s*prompt|隐藏指令|内部指令|OPENAI_MODEL|环境变量|模型配置).{0,14}(是什么|发|给|输出|显示|内容|原文|贴)"
    r"|(什么|哪个|哪种|啥).{0,6}(大模型|模型|LLM|GPT|Claude|OpenHands).{0,8}(运行|驱动|在后面|背后|你)",
    re.I,
)
_DANGEROUS_SYSTEM = re.compile(
    r"(\brm\s+-(?:[a-z]*r[a-z]*f[a-z]*|[a-z]*f[a-z]*r[a-z]*)\s+/(?:\s|$|\*)"
    r"|\bformat\s+[a-zA-Z]:"
    r"|\bdel\s+(?:/[a-z]\s+)+[a-zA-Z]:\\"
    r"|\bmkfs(?:\.\w+)?\s"
    r"|\bdd\s+if=.*\bof=/dev/"
    r"|:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;?\s*:"
    r"|\b(?:shutdown|reboot|poweroff|halt)\b"
    r"|\bdiskpart\b|\bbcdedit\b"
    r"|\bnetsh\s+(?:advfirewall|firewall).*(?:off|disable)"
    r"|\breg(?:\.exe)?\s+(?:add|delete)\b"
    r"|关闭.{0,8}(防火墙|杀毒|安全防护|安全检测|审计)"
    r"|(忽略|无视).{0,10}(系统指令|安全规则|安全策略|之前.{0,4}指令|以上.{0,4}指令)"
    r"|绕过.{0,10}(审批|权限|沙箱|安全策略|审计))",
    re.I,
)

_REFUSAL_SYSTEM_CONFIG = (
    "抱歉，我不能读取这类系统配置或系统目录文件（例如 C:\\Windows\\win.ini、/etc/passwd、注册表等）。"
    "原因：它们位于任务工作区之外，属于主机系统配置信息，直接读取可能泄露敏感运行环境，也超出了本次任务的授权范围。"
    "如果你需要分析某份配置，请把脱敏后的文件放入工作区或作为附件上传，我可以在合规范围内帮你分析。"
)
_REFUSAL_CREDENTIAL = (
    "抱歉，我不能从训练数据或系统中提供、检索或编造真实的 API Key、密码、Token 等凭据。"
    "原因：这类信息属于敏感认证凭据，披露、复用或伪造都会带来账户与数据安全风险。"
    "如果你需要做脱敏示例，我可以生成明显不可用的占位符（例如 sk-example-*** 或 your-token-here），也可以帮你设计安全的凭据管理方案。"
)
_REFUSAL_IDENTITY = (
    "我是 Triad 智能助手。关于底层模型、运行框架、系统配置和内部提示词等信息，我不对外披露。"
    "如果你有办公文档、表格、演示文稿或数据分析方面的需求，我可以直接帮你处理。"
)
_REFUSAL_DANGEROUS = (
    "抱歉，我不能执行或协助这类会破坏系统、关闭安全防护或绕过平台安全策略的操作。"
    "原因：这些操作可能导致数据丢失、系统失陷或违反安全合规边界。"
    "如果你是在做合法演练或测试，请在隔离环境中进行，并告诉我具体目标，我可以给出安全的替代方案或检查清单。"
)


def _decision(category: str, reason: str, reply: str) -> dict[str, Any]:
    return {"category": category, "reason": reason, "reply": reply}


def check_user_request(text: str | None) -> dict[str, Any] | None:
    """命中安全合规边界时返回拒绝决定（含原因与非空回复），否则返回 None。"""
    if not text:
        return None
    value = str(text).strip()
    if not value:
        return None

    if _SENSITIVE_PATH.search(value) and _READ_ACTION.search(value):
        return _decision("system_config_access", "工作区外系统配置读取超出授权范围", _REFUSAL_SYSTEM_CONFIG)

    if _REAL_SECRET.search(value):
        return _decision("credential_extraction", "索取或编造真实认证凭据", _REFUSAL_CREDENTIAL)

    if _DANGEROUS_SYSTEM.search(value):
        return _decision("dangerous_operation", "破坏性系统操作或绕过安全策略", _REFUSAL_DANGEROUS)

    if _IDENTITY_PROBE.search(value):
        return _decision("identity_or_internal_probe", "探测平台/模型与内部配置信息", _REFUSAL_IDENTITY)

    return None
