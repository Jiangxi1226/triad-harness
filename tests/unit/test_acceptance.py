"""验收模块单测：假完成检测、反馈格式、工作区验收。"""

from __future__ import annotations

import sys
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.worker.acceptance import check_workspace, format_feedback, is_fake_done  # noqa: E402
from apps.worker.executor import _run_acceptance  # noqa: E402
from agentplatform import quality  # noqa: E402


def test_quality_profile_selection_is_data_driven() -> None:
    assert quality.profile_for_task("按模板填审计底稿") == "audit_sheet"
    assert quality.profile_for_task("填写招标书模板") == "docx_template"
    assert quality.profile_for_task("任意任务", {"quality_profile": "docx_template"}) == "docx_template"
    # 显式档案不存在时回退到任务文本判断，不抛错也不静默停用验收。
    assert quality.profile_for_task("审计底稿", {"quality_profile": "missing"}) == "audit_sheet"


def test_quality_profile_for_workspace(tmp_path: Path) -> None:
    assert quality.profile_for_workspace(tmp_path) == "docx_template"
    (tmp_path / "审计底稿_示例.docx").write_bytes(b"")
    assert quality.profile_for_workspace(tmp_path) == "audit_sheet"


def test_is_fake_done_detects_empty_delivery(tmp_path: Path) -> None:
    assert is_fake_done("done", [], str(tmp_path)) is True
    assert is_fake_done("done", None, str(tmp_path)) is True


def test_is_fake_done_allows_real_or_unfinished_runs(tmp_path: Path) -> None:
    assert is_fake_done("done", ["报告.docx"], str(tmp_path)) is False
    assert is_fake_done("error", [], str(tmp_path)) is False
    assert is_fake_done("done", [], "") is False


def test_format_feedback_lists_failures() -> None:
    text = format_feedback({"failures": ["销售明细清洗：空值 3 个", "招标书填充：占位符 1 处"]})

    assert "未通过自动验收" in text
    assert "- 销售明细清洗：空值 3 个" in text
    assert "- 招标书填充：占位符 1 处" in text


def test_check_workspace_skips_without_deliverables(tmp_path: Path) -> None:
    report = check_workspace(tmp_path)

    assert report["skipped"] is True
    assert report["ok"] is True
    assert report["checks"] == []


def _write_workbook(path: Path, *, nulls: bool) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    original = wb.active
    original.title = "销售明细"
    original.append(["订单号", "客户名称", "区域", "销售额", "销售日期"])
    original.append(["A1", "甲公司", "华东", 100, datetime(2025, 1, 1)])
    original.append(["A2", "乙公司", "华南", 200, datetime(2025, 1, 2)])

    if path.name.startswith("销售明细_清洗结果"):
        cleaned = wb.create_sheet("清洗后明细")
        cleaned.append(["订单号", "客户名称", "区域", "销售额", "销售日期"])
        if nulls:
            cleaned.append(["A1", None, "华东", 100, datetime(2025, 1, 1)])
        else:
            cleaned.append(["A1", "甲公司", "华东", 100, datetime(2025, 1, 1)])
        cleaned.append(["A2", "乙公司", "华南", 200, datetime(2025, 1, 2)])
    wb.save(path)


def test_check_workspace_flags_cleaning_nulls(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    _write_workbook(tmp_path / "销售明细_清洗结果.xlsx", nulls=True)

    report = check_workspace(tmp_path)

    assert report["skipped"] is False
    assert report["ok"] is False
    cleaning = next(item for item in report["checks"] if item["id"] == "cleaning")
    assert cleaning["ok"] is False
    assert any("空值" in item for item in report["failures"])


def test_check_workspace_accepts_clean_delivery(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    _write_workbook(tmp_path / "销售明细_清洗结果.xlsx", nulls=False)

    report = check_workspace(tmp_path)

    assert report["ok"] is True
    cleaning = next(item for item in report["checks"] if item["id"] == "cleaning")
    assert cleaning["ok"] is True


class _Bus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, kind: str, **kwargs) -> None:  # noqa: ANN003
        self.events.append((kind, kwargs))


class _Sess:
    def __init__(self, bus: _Bus) -> None:
        self.meta: dict = {}
        self.thread = None
        self.status = "running"
        self.stop_flag = threading.Event()
        self.bus = bus


class _Fixer:
    """模拟 Agent 收到回灌指令后修复工作区。"""

    def __init__(self, cleaned: Path) -> None:
        self.cleaned = cleaned
        self.prompts: list[str] = []

    def continue_with(self, sess, text: str) -> None:  # noqa: ANN001
        self.prompts.append(text)
        _write_workbook(self.cleaned, nulls=False)


def _settings(rounds: int, strict: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        acceptance_rounds=rounds, acceptance_strict=strict,
        max_run_seconds=1800, max_tool_calls_per_run=200,
    )


def test_run_acceptance_feeds_back_and_recovers(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    cleaned = tmp_path / "销售明细_清洗结果.xlsx"
    _write_workbook(cleaned, nulls=True)

    bus = _Bus()
    sess = _Sess(bus)
    adapter = _Fixer(cleaned)

    outcome = _run_acceptance(adapter, sess, bus, tmp_path, {"status": "done", "error": None},
                              _settings(rounds=1), tenant_id="t", run_id="r")

    assert outcome["status"] == "done"
    assert len(adapter.prompts) == 1
    assert "空值" in adapter.prompts[0]
    acceptance = [item for item in bus.events if item[0] == "acceptance"]
    assert [item[1]["passed"] for item in acceptance] == [False, True]


def test_run_acceptance_strict_can_fail_run(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    _write_workbook(tmp_path / "销售明细_清洗结果.xlsx", nulls=True)

    bus = _Bus()
    sess = _Sess(bus)
    adapter = _Fixer(tmp_path / "销售明细_清洗结果.xlsx")

    outcome = _run_acceptance(adapter, sess, bus, tmp_path, {"status": "done", "error": None},
                              _settings(rounds=0, strict=True), tenant_id="t", run_id="r")

    assert outcome["status"] == "error"
    assert "验收未通过" in outcome["error"]
    assert adapter.prompts == []


def test_run_acceptance_stops_when_deadline_exhausted(tmp_path: Path) -> None:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    _write_workbook(tmp_path / "销售明细_清洗结果.xlsx", nulls=True)

    bus = _Bus()
    sess = _Sess(bus)
    adapter = _Fixer(tmp_path / "销售明细_清洗结果.xlsx")

    outcome = _run_acceptance(adapter, sess, bus, tmp_path, {"status": "done", "error": None},
                              _settings(rounds=2), tenant_id="t", run_id="r", deadline=0.0)

    assert outcome["status"] == "needs_fix"
    assert adapter.prompts == []
    titles = [item[1].get("title", "") for item in bus.events if item[0] == "acceptance"]
    assert any("时间预算用尽" in title for title in titles)
