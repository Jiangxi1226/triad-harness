"""P2 适配层单测：模型配额包装。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from apps.worker import adapters, quota


def _settings(*, enabled: bool = True, retries: int = 3) -> SimpleNamespace:
    return SimpleNamespace(
        model_quota_enabled=enabled, model_max_concurrency=2,
        model_quota_cooldown_seconds=0.05, model_quota_max_cooldown_seconds=0.05,
        model_quota_retries=retries,
    )


def test_quota_llm_class_wraps_generate() -> None:
    quota.reset_scheduler()
    calls: list[str] = []

    class FakeLLM:
        def generate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            calls.append("sync")
            return "ok"

        async def agenerate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            calls.append("async")
            return "ok"

    wrapped = adapters._quota_llm_class(FakeLLM, "model-x", None, _settings())
    instance = wrapped()

    assert instance.generate() == "ok"
    assert asyncio.run(instance.agenerate()) == "ok"
    assert calls == ["sync", "async"]
    quota.reset_scheduler()


def test_quota_wrappers_retry_after_rate_limit() -> None:
    quota.reset_scheduler()
    calls: list[str] = []

    class RateLimitError(Exception):
        status_code = 429

    class FlakyLLM:
        def generate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            calls.append("sync")
            if len(calls) == 1:
                raise RateLimitError("429 quota")
            return "ok"

        async def agenerate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            calls.append("async")
            if calls.count("async") == 1:
                raise RateLimitError("429 quota")
            return "ok"

    wrapped = adapters._quota_llm_class(FlakyLLM, "m", None, _settings(retries=3))
    instance = wrapped()
    assert instance.generate() == "ok"
    assert asyncio.run(instance.agenerate()) == "ok"
    assert calls == ["sync", "sync", "async", "async"]
    quota.reset_scheduler()


def test_quota_wrappers_stop_after_retry_budget() -> None:
    quota.reset_scheduler()

    class RateLimitError(Exception):
        status_code = 429

    class AlwaysLimited:
        def generate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise RateLimitError("429 quota")

    wrapped = adapters._quota_llm_class(AlwaysLimited, "m", None, _settings(retries=2))
    try:
        wrapped().generate()
    except RateLimitError:
        pass
    else:  # pragma: no cover - 必须抛出
        raise AssertionError("应在重试耗尽后抛出 429")
    quota.reset_scheduler()


def test_quota_wrappers_respect_disabled_flag() -> None:
    class FakeLLM:
        def generate(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return "ok"

    assert adapters._quota_llm_class(FakeLLM, "m", None, _settings(enabled=False)) is FakeLLM
