"""可选的模型配置：解析、校验与连接测试。Worker 按运行选用的配置直连模型；没有选用时走平台级配置。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from . import billing
from .secrets import decrypt_secret

PROTOCOLS = {"anthropic": "Anthropic 兼容", "openai": "OpenAI 兼容"}
MAX_NAME = 100
MAX_MODEL = 200
MAX_GROUP = 100
PROBE_PROMPT = "只回复四个字：连接成功"
# 计费倍率的基准：通义千问 Max 的输入单价（人民币 / 百万 token）
PRICE_FACTOR_BASE_RMB = 2.4
# 没有单独配置输出单价时，按公开价常见的输入:输出比例估算
DEFAULT_OUTPUT_RATIO = 4.0


@dataclass(frozen=True)
class ResolvedModel:
    """运行时的模型出口：由一条配置解出明文密钥与单价（人民币 / 百万 token）。"""

    id: str
    name: str
    protocol: str
    base_url: str
    model: str
    api_key: str
    price_input: float
    price_output: float
    pricing: billing.PricingRule


def derive_prices(row: Any) -> tuple[float, float]:  # noqa: ANN001
    """返回有效单价（人民币 / 百万 token）。

    已收录官方目录价的模型（如 qwen3.7-flash、qwen4-max）在未显式填价时用目录基准价；
    其余模型单价显式为 0 时用计费倍率折算输入价，输出价按常见倍率估算；
    这样已有的模型目录不需要逐条手工填价也能得到非零的真实费用。
    """
    price_input = float(row.price_input_per_1m or 0)
    price_output = float(row.price_output_per_1m or 0)
    if price_input <= 0 and price_output <= 0:
        catalog = billing.catalog_prices(getattr(row, "model", ""))
        if catalog is not None:
            return catalog
    factor = float(row.price_factor) if getattr(row, "price_factor", None) is not None else 0.0
    if price_input <= 0 and factor > 0:
        price_input = round(PRICE_FACTOR_BASE_RMB * factor, 6)
    if price_output <= 0 and price_input > 0:
        price_output = round(price_input * DEFAULT_OUTPUT_RATIO, 6)
    return price_input, price_output


def resolve(row: Any) -> ResolvedModel:  # noqa: ANN001
    price_input, price_output = derive_prices(row)
    return ResolvedModel(
        id=str(row.id), name=row.name, protocol=row.protocol, base_url=row.base_url, model=row.model,
        api_key=decrypt_secret(row.api_key_encrypted), price_input=price_input, price_output=price_output,
        pricing=billing.pricing_for_model(row.model, price_input, price_output),
    )


def normalize_url(value: Any) -> str:
    """接口地址：补全协议、去掉末尾斜杠。"""
    url = str(value or "").strip()
    if url and "://" not in url:
        url = f"https://{url}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("接口地址不正确，应形如 https://api.example.com/v1")
    return url.rstrip("/")


def normalize(body: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    """校验请求里的字段，返回可直接写入模型的值；不合法抛 ValueError。"""
    values: dict[str, Any] = {}
    if "name" in body or creating:
        name = str(body.get("name") or "").strip()
        if not 1 <= len(name) <= MAX_NAME:
            raise ValueError(f"名称长度须在 1 到 {MAX_NAME} 个字符之间")
        values["name"] = name
    if "protocol" in body or creating:
        protocol = str(body.get("protocol") or "")
        if protocol not in PROTOCOLS:
            raise ValueError("协议只能是 anthropic（Anthropic 兼容）或 openai（OpenAI 兼容）")
        values["protocol"] = protocol
    if "base_url" in body or creating:
        values["base_url"] = normalize_url(body.get("base_url"))
    if "model" in body or creating:
        model = str(body.get("model") or "").strip()
        if not 1 <= len(model) <= MAX_MODEL or any(ch.isspace() for ch in model):
            raise ValueError("模型 ID 不能为空，且不能包含空白字符")
        values["model"] = model
    if "group_name" in body or creating:
        # 分组：模型切换里按来源分目录显示（如「DeepSeek 官方」「百炼 · 默认业务空间」）；留空归入未分组
        group = str(body.get("group_name") or "").strip()
        if len(group) > MAX_GROUP:
            raise ValueError(f"分组名称不能超过 {MAX_GROUP} 个字符")
        values["group_name"] = group or None
    for key in ("price_input_per_1m", "price_output_per_1m"):
        if key in body:
            try:
                price = float(body[key] or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError("单价必须是不小于 0 的数字（元 / 百万 token）") from exc
            if price < 0:
                raise ValueError("单价不能为负")
            values[key] = price
    if "price_factor" in body:
        # 计费倍率：表示相对通义千问 Max 输入单价（2.4 元 / 百万 token）的倍数；留空表示没有公开单价
        raw = body.get("price_factor")
        if raw is None or raw == "":
            values["price_factor"] = None
        else:
            try:
                factor = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError("计费倍率必须是不小于 0 的数字") from exc
            if factor < 0:
                raise ValueError("计费倍率不能为负")
            values["price_factor"] = factor
    if "enabled" in body:
        values["enabled"] = body["enabled"] is not False
    return values


def _explain(status: int, code: str, message: str) -> str:
    if "Unpurchased" in code or "AccessDenied" in code:
        return "该模型未开通或当前密钥无权使用，请到服务商控制台开通"
    if status == 401 or status == 403:
        return "密钥无效或没有权限"
    if status == 429:
        return "触发限流或额度不足，请稍后再试或检查账户额度"
    if status == 404:
        return f"接口地址或模型 ID 不存在（{message}）"
    return message[:200]


def probe(protocol: str, base_url: str, model: str, api_key: str) -> dict[str, Any]:
    """发一次最小的对话请求，验证地址、密钥与模型 ID 可用。返回里不含密钥。"""
    base = normalize_url(base_url)
    messages = [{"role": "user", "content": PROBE_PROMPT}]
    if protocol == "anthropic":
        url, headers = f"{base}/v1/messages", {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        payload: dict[str, Any] = {"model": model, "max_tokens": 32, "messages": messages}
    else:
        url, headers = f"{base}/chat/completions", {"Authorization": f"Bearer {api_key}"}
        payload = {"model": model, "max_tokens": 32, "messages": messages}
    started = time.monotonic()
    try:
        response = httpx.post(url, headers=headers, json=payload, timeout=30)
    except httpx.HTTPError as exc:
        return {"ok": False, "latency_ms": round((time.monotonic() - started) * 1000), "message": f"连接失败：{type(exc).__name__}"}
    latency = round((time.monotonic() - started) * 1000)
    if response.status_code != 200:
        try:
            error = response.json().get("error") or {}
            message, code = str(error.get("message") or ""), str(error.get("code") or error.get("type") or "")
        except ValueError:
            message, code = response.text[:200], ""
        return {"ok": False, "latency_ms": latency, "message": f"HTTP {response.status_code}：{_explain(response.status_code, code, message)}"}
    data = response.json()
    if protocol == "anthropic":
        text = "".join(block.get("text", "") for block in data.get("content") or [] if isinstance(block, dict))
    else:
        text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    return {"ok": True, "latency_ms": latency, "message": f"模型回复：{text.strip()[:60] or '（空）'}", "reported_model": data.get("model")}
