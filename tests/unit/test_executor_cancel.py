"""执行器取消语义：停止请求要能直接打断运行时。"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from types import SimpleNamespace

from apps.worker import executor


class _Session:
    pass


def test_acceptance_failure_marks_needs_fix(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    from agentplatform.config import Settings
    from apps.worker import acceptance

    report = {
        "ok": False, "skipped": False, "actionable": True, "digest": "same",
        "failures": ["占位符未替换：3 个"], "checks": [],
    }
    monkeypatch.setattr(acceptance, "check_workspace", lambda ws, meta, **kwargs: dict(report))

    class Bus:
        def emit(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

    class Adapter:
        acceptance_continue = "none"

    settings = Settings(acceptance_rounds=2, acceptance_strict=False)
    outcome = {"status": "done"}
    result = executor._run_acceptance(Adapter(), SimpleNamespace(meta={}), Bus(), tmp_path,
                                      outcome, settings, tenant_id="t", run_id="r")
    assert result["status"] == "needs_fix"
    assert "验收未通过" in result["error"]


def test_acceptance_failure_strict_marks_error(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    from agentplatform.config import Settings
    from apps.worker import acceptance

    report = {
        "ok": False, "skipped": False, "actionable": True, "digest": "same",
        "failures": ["占位符未替换：3 个"], "checks": [],
    }
    monkeypatch.setattr(acceptance, "check_workspace", lambda ws, meta, **kwargs: dict(report))

    class Bus:
        def emit(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

    class Adapter:
        acceptance_continue = "none"

    settings = Settings(acceptance_rounds=2, acceptance_strict=True)
    result = executor._run_acceptance(Adapter(), SimpleNamespace(meta={}), Bus(), tmp_path,
                                      {"status": "done"}, settings, tenant_id="t", run_id="r")
    assert result["status"] == "error"


def test_acceptance_rounds_are_capped_by_adapter(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    from agentplatform.config import Settings
    from apps.worker import acceptance

    report = {
        "ok": False, "skipped": False, "actionable": True, "digest": "same",
        "failures": ["占位符未替换：3 个"], "checks": [],
    }
    monkeypatch.setattr(acceptance, "check_workspace", lambda ws, meta, **kwargs: dict(report))

    class Bus:
        def emit(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

    class Adapter:
        acceptance_continue = "external"
        acceptance_max_rounds = 0

        def continue_with(self, sess, text):  # noqa: ANN001
            raise AssertionError("达到适配器轮次上限后不应继续")

    settings = Settings(acceptance_rounds=8, acceptance_strict=False)
    result = executor._run_acceptance(Adapter(), SimpleNamespace(meta={}), Bus(), tmp_path,
                                      {"status": "done"}, settings, tenant_id="t", run_id="r")
    assert result["status"] == "needs_fix"


def test_wait_loop_breaks_on_timeout_even_if_thread_stuck(monkeypatch) -> None:  # noqa: ANN001
    class FakeThread:
        def is_alive(self) -> bool:
            return True

        def join(self, timeout=None) -> None:  # noqa: ANN001
            return None

    class FakeDB:
        def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return self

        def first(self):
            return SimpleNamespace(cancel_requested=False, meta={})

    @contextmanager
    def fake_scope(*args, **kwargs):  # noqa: ANN002, ANN003
        yield

    @contextmanager
    def fake_db():
        yield FakeDB()

    monkeypatch.setattr(executor, "tenant_scope", fake_scope)
    monkeypatch.setattr(executor, "db_session", fake_db)

    paused: list[bool] = []

    class Adapter:
        def pause(self, sess):  # noqa: ANN001
            paused.append(True)

    class Bus:
        tool_calls = 0
        interrupted = False
        awaiting_confirmation = False
        last_error = None

    sess = SimpleNamespace(thread=FakeThread(), stop_flag=threading.Event(), status="running", meta={})
    settings = SimpleNamespace(max_run_seconds=0, max_tool_calls_per_run=999)
    result = executor.wait_loop(sess, Bus(), "t", settings,
                               "00000000-0000-0000-0000-000000000000", adapter=Adapter())

    assert result["status"] == "error"
    assert "超过最大运行时长" in result["error"]
    assert paused == [True]


def test_force_interrupt_calls_runtime_pause() -> None:
    calls: list[object] = []

    class Adapter:
        def pause(self, session):  # noqa: ANN001
            calls.append(session)

    session = _Session()
    executor._force_interrupt(Adapter(), session)
    assert calls == [session]


def test_force_interrupt_swallows_runtime_errors() -> None:
    class Adapter:
        def pause(self, session):  # noqa: ANN001
            raise RuntimeError("conversation already closed")

    executor._force_interrupt(Adapter(), _Session())  # 不应抛出


def test_force_interrupt_ignores_adapter_without_pause() -> None:
    executor._force_interrupt(object(), _Session())  # 不应抛出
