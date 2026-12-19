"""模型计费：按通义千问官方目录价（人民币 / 百万 token）计算每次模型调用的费用。

阿里云百炼对 qwen3.7-flash 按单次请求的输入 token 数分档计价，隐式缓存命中的输入
token 按输入价的 20% 计费。模型目录里没有收录的模型回退到配置里的固定单价，
缓存命中按全价计费（不做折扣）。
"""

from __future__ import annotations

from dataclasses import dataclass

# 百炼隐式缓存命中的输入 token 按输入价的 20% 计费
CACHE_HIT_RATIO = 0.2


@dataclass(frozen=True)
class PriceTier:
    """一档单价。max_input_tokens 为单次请求输入 token 上限（含），None 表示最高档。"""

    max_input_tokens: int | None
    input_per_1m: float
    output_per_1m: float


@dataclass(frozen=True)
class PricingRule:
    tiers: tuple[PriceTier, ...]
    cache_hit_ratio: float = 1.0

    def tier_for(self, input_tokens: int) -> PriceTier:
        for tier in self.tiers:
            if tier.max_input_tokens is None or input_tokens <= tier.max_input_tokens:
                return tier
        return self.tiers[-1]


# 百炼公开目录价（华北2 北京，人民币 / 百万 token）
QWEN37_FLASH_RULE = PricingRule(
    tiers=(
        PriceTier(32_000, 0.2, 0.8),
        PriceTier(256_000, 0.6, 2.4),
        PriceTier(None, 1.2, 4.8),
    ),
    cache_hit_ratio=CACHE_HIT_RATIO,
)
QWEN4_MAX_RULE = PricingRule(
    tiers=(PriceTier(None, 10.0, 30.0),),
    cache_hit_ratio=CACHE_HIT_RATIO,
)

# 已收录模型的展示用基准单价（阶梯价取最低档）；没有显式配置单价时模型卡片显示这个。
CATALOG_BASE_PRICES: dict[str, tuple[float, float]] = {
    "qwen3.7-flash": (0.2, 0.8),
    "qwen4-max": (10.0, 30.0),
}


def _normalize_model(model: str) -> str:
    return str(model or "").strip().lower()


def _known_rule(model: str) -> PricingRule | None:
    name = _normalize_model(model)
    if name.startswith("qwen3.7-flash"):
        return QWEN37_FLASH_RULE
    if name.startswith("qwen4-max"):
        return QWEN4_MAX_RULE
    return None


def catalog_prices(model: str) -> tuple[float, float] | None:
    """已收录模型的基准单价；未收录返回 None。"""
    name = _normalize_model(model)
    for prefix, prices in CATALOG_BASE_PRICES.items():
        if name.startswith(prefix):
            return prices
    return None


def pricing_for_model(model: str, fallback_input: float = 0.0, fallback_output: float = 0.0) -> PricingRule:
    """按模型名返回计费规则；未收录的模型使用传入的固定单价、缓存不打折。"""
    rule = _known_rule(model)
    if rule is not None:
        return rule
    return PricingRule(tiers=(PriceTier(None, float(fallback_input), float(fallback_output)),), cache_hit_ratio=1.0)


def split_input_tokens(prompt_tokens: int, cache_read_tokens: int) -> tuple[int, int, int]:
    """拆分输入 token，返回（总输入、未命中缓存的输入、命中缓存的输入）。

    litellm / OpenAI 兼容协议把缓存命中的输入 token 计入 prompt_tokens；
    部分协议（如 ACP）单独上报，此时 cache_read_tokens 可能大于 prompt_tokens，
    总输入应为两者之和。
    """
    prompt_tokens = max(int(prompt_tokens or 0), 0)
    cache_read_tokens = max(int(cache_read_tokens or 0), 0)
    if cache_read_tokens > prompt_tokens:
        return prompt_tokens + cache_read_tokens, prompt_tokens, cache_read_tokens
    return prompt_tokens, prompt_tokens - cache_read_tokens, cache_read_tokens


def compute_cost(prompt_tokens: int, completion_tokens: int, cache_read_tokens: int, rule: PricingRule) -> float:
    """按规则计算单次模型调用费用（人民币）。"""
    completion_tokens = max(int(completion_tokens or 0), 0)
    total_input, uncached_input, cached_input = split_input_tokens(prompt_tokens, cache_read_tokens)
    tier = rule.tier_for(total_input)
    cost = (uncached_input / 1_000_000) * tier.input_per_1m
    cost += (cached_input / 1_000_000) * tier.input_per_1m * rule.cache_hit_ratio
    cost += (completion_tokens / 1_000_000) * tier.output_per_1m
    return cost
