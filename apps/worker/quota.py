"""模型调用配额：并发上限与 429 全局冷却。

OpenHands 的模型调用由适配层统一包一层信号量限制并发请求并处理 429 冷却。

配额按 worker 进程生效；多进程部署时每个进程各自限流，不会互相协调。
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any, Iterator

from agentplatform.config import Settings, get_settings

logger = logging.getLogger(__name__)


def is_rate_limit_error(exc: BaseException) -> bool:
    """识别 429/限流异常：SDK 类型名、status_code 或错误正文。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 429:
        return True
    name = type(exc).__name__.lower()
    if "ratelimit" in name or "rate_limit" in name:
        return True
    text = str(exc).lower()
    return "429" in text and ("rate" in text or "limit" in text or "quota" in text)


def retry_after_seconds(exc: BaseException) -> float | None:
    """读取服务端 Retry-After；没有或无法解析时返回 None。"""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    value = headers.get("retry-after") or headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


class QuotaScheduler:
    """跨线程的模型调用闸门：并发上限 + 触发 429 后所有调用统一冷却。"""

    def __init__(self, *, max_concurrency: int = 8, base_cooldown: float = 15.0,
                 max_cooldown: float = 120.0) -> None:
        self.max_concurrency = max(1, int(max_concurrency))
        self._sem = threading.BoundedSemaphore(self.max_concurrency)
        self._cond = threading.Condition()
        self._base_cooldown = max(0.0, float(base_cooldown))
        self._max_cooldown = max(self._base_cooldown, float(max_cooldown))
        self._cooldown = self._base_cooldown
        self._cooldown_until = 0.0
        self._in_flight = 0
        self._waiting = 0
        self._strikes = 0

    @property
    def in_flight(self) -> int:
        with self._cond:
            return self._in_flight

    @property
    def waiting(self) -> int:
        with self._cond:
            return self._waiting

    @property
    def strikes(self) -> int:
        with self._cond:
            return self._strikes

    @property
    def cooldown_remaining(self) -> float:
        with self._cond:
            return max(0.0, self._cooldown_until - time.monotonic())

    def acquire(self) -> None:
        """获取一个模型调用槽位；冷却期内先等待。"""
        self._wait_cooldown()
        with self._cond:
            self._waiting += 1
        try:
            self._sem.acquire()
        finally:
            with self._cond:
                self._waiting = max(0, self._waiting - 1)
        # 拿到槽位时可能刚好进入冷却，先让出等待，避免放过一波请求
        try:
            self._wait_cooldown()
        except BaseException:
            self._sem.release()
            raise
        with self._cond:
            self._in_flight += 1

    def release(self) -> None:
        with self._cond:
            self._in_flight = max(0, self._in_flight - 1)
        self._sem.release()

    def note_rate_limit(self, retry_after: float | None = None) -> float:
        """收到 429 后进入冷却；返回本次的冷却秒数。连续触发时指数退避。"""
        now = time.monotonic()
        with self._cond:
            # 同一波并发请求同时失败时只退避一次，避免冷却被重复放大
            if now < self._cooldown_until:
                if retry_after and retry_after > 0:
                    self._cooldown_until = max(self._cooldown_until, now + retry_after)
                return max(0.0, self._cooldown_until - now)
            delay = retry_after if retry_after and retry_after > 0 else self._cooldown
            delay = min(max(delay, 0.05), self._max_cooldown)
            self._cooldown_until = max(self._cooldown_until, now + delay)
            self._cooldown = min(max(self._base_cooldown, self._cooldown * 2), self._max_cooldown)
            self._strikes += 1
            return delay

    def note_success(self) -> None:
        with self._cond:
            if time.monotonic() >= self._cooldown_until:
                self._cooldown = self._base_cooldown
                self._strikes = 0

    def _wait_cooldown(self) -> None:
        while True:
            with self._cond:
                remaining = self._cooldown_until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.5))

    @contextlib.contextmanager
    def slot(self, model: str = "", session: Any = None) -> Iterator[None]:
        self.acquire()
        try:
            yield
        except Exception as exc:  # noqa: BLE001
            if is_rate_limit_error(exc):
                delay = self.note_rate_limit(retry_after_seconds(exc))
                _emit_cooldown(session, model, delay, exc)
            raise
        else:
            self.note_success()
        finally:
            self.release()

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            return {
                "max_concurrency": self.max_concurrency,
                "in_flight": self._in_flight,
                "waiting": self._waiting,
                "strikes": self._strikes,
                "cooldown_remaining": round(max(0.0, self._cooldown_until - time.monotonic()), 2),
            }


_scheduler: QuotaScheduler | None = None
_scheduler_key: tuple[Any, ...] | None = None
_scheduler_lock = threading.Lock()
_runtime_sems: dict[tuple[str, int], threading.BoundedSemaphore] = {}


def get_scheduler(settings: Settings | None = None) -> QuotaScheduler | None:
    """按当前配置取进程级调度器；开关关闭时返回 None。"""
    global _scheduler, _scheduler_key
    settings = settings or get_settings()
    if not getattr(settings, "model_quota_enabled", False):
        return None
    key = (
        settings.model_max_concurrency,
        settings.model_quota_cooldown_seconds,
        settings.model_quota_max_cooldown_seconds,
    )
    with _scheduler_lock:
        if _scheduler is None or _scheduler_key != key:
            _scheduler = QuotaScheduler(
                max_concurrency=settings.model_max_concurrency,
                base_cooldown=settings.model_quota_cooldown_seconds,
                max_cooldown=settings.model_quota_max_cooldown_seconds,
            )
            _scheduler_key = key
        return _scheduler


def reset_scheduler() -> None:
    """测试用：清空调度器与运行时槽位。"""
    global _scheduler, _scheduler_key
    with _scheduler_lock:
        _scheduler = None
        _scheduler_key = None
        _runtime_sems.clear()


@contextlib.contextmanager
def model_call(model: str = "", session: Any = None,
               settings: Settings | None = None) -> Iterator[None]:
    """包住一次模型请求；未启用配额时直接放行。"""
    scheduler = get_scheduler(settings)
    if scheduler is None:
        yield
        return
    with scheduler.slot(model=model, session=session):
        yield


def runtime_slot(name: str, limit: int) -> threading.BoundedSemaphore | None:
    """按运行时限制同时运行的进程数；limit<=0 表示不限。"""
    limit = int(limit or 0)
    if limit <= 0:
        return None
    key = (str(name), limit)
    with _scheduler_lock:
        sem = _runtime_sems.get(key)
        if sem is None:
            sem = threading.BoundedSemaphore(limit)
            _runtime_sems[key] = sem
        return sem


def _emit_cooldown(session: Any, model: str, delay: float, exc: BaseException) -> None:
    logger.warning("模型 %s 触发 429，全局冷却 %.0fs：%s", model or "?", delay, type(exc).__name__)
    bus = getattr(session, "bus", None)
    if bus is None:
        return
    try:
        bus.emit(
            "quota", title="模型配额冷却",
            body=f"{model or '模型'} 触发限流，后续模型调用暂停 {delay:.0f}s（{type(exc).__name__}）",
            model=model, cooldown_s=round(delay, 1),
        )
    except Exception:  # noqa: BLE001 - 配额事件不能影响模型调用
        logger.debug("写入配额事件失败", exc_info=True)
