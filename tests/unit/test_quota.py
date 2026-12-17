"""模型配额调度单测：并发上限、429 冷却与运行时槽位。"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from apps.worker import quota


class _RateLimitError(Exception):
    status_code = 429


def _settings(*, enabled: bool = True, cap: int = 1, base: float = 0.05,
              max_cd: float = 0.05) -> SimpleNamespace:
    return SimpleNamespace(
        model_quota_enabled=enabled, model_max_concurrency=cap,
        model_quota_cooldown_seconds=base, model_quota_max_cooldown_seconds=max_cd,
    )


def test_detects_rate_limit_errors() -> None:
    class RateLimitError(Exception):
        pass

    class _Response:
        status_code = 429

    exc = Exception("x")
    exc.response = _Response()

    assert quota.is_rate_limit_error(_RateLimitError("x")) is True
    assert quota.is_rate_limit_error(RateLimitError("x")) is True
    assert quota.is_rate_limit_error(exc) is True
    assert quota.is_rate_limit_error(Exception("HTTP 429 rate limit exceeded")) is True
    assert quota.is_rate_limit_error(Exception("connection reset")) is False


def test_reads_retry_after_header() -> None:
    class _Response:
        headers = {"retry-after": "2.5"}

    exc = Exception("x")
    exc.response = _Response()

    assert quota.retry_after_seconds(exc) == 2.5
    assert quota.retry_after_seconds(Exception("x")) is None


def test_scheduler_limits_concurrency() -> None:
    scheduler = quota.QuotaScheduler(max_concurrency=1, base_cooldown=0, max_cooldown=0)
    scheduler.acquire()
    done = threading.Event()

    def worker() -> None:
        scheduler.acquire()
        done.set()
        scheduler.release()

    thread = threading.Thread(target=worker)
    thread.start()
    time.sleep(0.1)

    assert not done.is_set()
    assert scheduler.waiting == 1

    scheduler.release()
    assert done.wait(2)
    thread.join(1)


def test_rate_limit_blocks_next_call() -> None:
    scheduler = quota.QuotaScheduler(max_concurrency=2, base_cooldown=0.15, max_cooldown=0.15)

    with pytest.raises(_RateLimitError):
        with scheduler.slot():
            raise _RateLimitError("429")

    started = time.monotonic()
    scheduler.acquire()
    elapsed = time.monotonic() - started
    scheduler.release()

    assert elapsed >= 0.1


def test_same_burst_does_not_multiply_cooldown() -> None:
    scheduler = quota.QuotaScheduler(max_concurrency=4, base_cooldown=0.2, max_cooldown=5)

    first = scheduler.note_rate_limit()
    second = scheduler.note_rate_limit()

    assert first >= 0.1
    assert second < first


def test_scheduler_respects_flag_and_reset() -> None:
    quota.reset_scheduler()

    assert quota.get_scheduler(_settings(enabled=False)) is None
    assert quota.get_scheduler(_settings(enabled=True)) is not None

    quota.reset_scheduler()
    assert quota.get_scheduler(_settings(enabled=False)) is None


def test_runtime_slot_is_shared_and_can_be_disabled() -> None:
    quota.reset_scheduler()

    first = quota.runtime_slot("openhands", 1)
    second = quota.runtime_slot("openhands", 1)

    assert first is not None and first is second
    assert quota.runtime_slot("openhands", 0) is None
