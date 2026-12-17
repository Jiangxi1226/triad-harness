"""OpenHands 自迭代 Critic 单测：用工作区验收结果驱动后续修复。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from apps.worker.oh_critic import WorkspaceAcceptanceCritic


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


def _workspace(tmp_path: Path, *, nulls: bool) -> Path:
    (tmp_path / "inbox").mkdir()
    _write_workbook(tmp_path / "inbox" / "销售明细.xlsx", nulls=False)
    _write_workbook(tmp_path / "销售明细_清洗结果.xlsx", nulls=nulls)
    return tmp_path


def test_critic_fails_workspace_with_nulls(tmp_path: Path) -> None:
    critic = WorkspaceAcceptanceCritic(workspace=str(_workspace(tmp_path, nulls=True)), max_failures=3)

    result = critic.evaluate([])

    assert result.score == 0.0
    assert "空值" in (result.message or "")
    followup = critic.get_followup_prompt(result, 1)
    assert "空值" in followup and "office_verify" in followup


def test_critic_passes_clean_workspace(tmp_path: Path) -> None:
    critic = WorkspaceAcceptanceCritic(workspace=str(_workspace(tmp_path, nulls=False)))

    result = critic.evaluate([])

    assert result.score == 1.0


def test_critic_passes_when_nothing_to_verify(tmp_path: Path) -> None:
    critic = WorkspaceAcceptanceCritic(workspace=str(tmp_path))

    result = critic.evaluate([])

    assert result.score == 1.0
    assert "没有需要验收" in (result.message or "")
