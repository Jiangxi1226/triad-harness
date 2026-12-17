"""OH 文件工具参数补全与待补充统计单测。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from apps.worker.oh_critic import pending_paragraphs  # noqa: E402
from apps.worker.oh_docx_guard import infer_file_editor_command  # noqa: E402


def test_infer_file_editor_command() -> None:
    assert infer_file_editor_command({"path": "a.json", "file_text": "{}"})["command"] == "create"
    assert infer_file_editor_command(
        {"path": "a.json", "old_str": "a", "new_str": "b"}
    )["command"] == "str_replace"
    assert infer_file_editor_command({"path": "a.json", "view_range": [1, 2]})["command"] == "view"
    assert infer_file_editor_command({"command": "insert", "path": "a", "new_str": "x"})["command"] == "insert"


def test_pending_paragraphs(tmp_path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph("已填写内容")
    doc.add_paragraph("待补充")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "待补充（天罡数据）"
    doc.save(tmp_path / "审计底稿_测试.docx")

    pending = pending_paragraphs(tmp_path)

    assert len(pending) == 2
    assert all("待补充" in item for item in pending)
