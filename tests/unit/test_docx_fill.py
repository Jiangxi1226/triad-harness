"""模板保留式 docx 填充单测。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "docx-report"
if str(SKILL) not in sys.path:
    sys.path.insert(0, str(SKILL))

import word_tool as W  # noqa: E402


def test_fill_template_keeps_tables_and_merged_cells(tmp_path: Path) -> None:
    from docx import Document

    template = tmp_path / "template.docx"
    doc = Document()
    doc.add_paragraph("This section should be removed entirely.")
    doc.add_paragraph("Role: [Role]")
    instruction = doc.add_table(rows=1, cols=1)
    instruction.cell(0, 0).text = "This instruction table should be removed"
    content = doc.add_table(rows=2, cols=2)
    content.cell(0, 0).text = "字段"
    content.cell(0, 1).text = "值"
    content.cell(1, 0).merge(content.cell(1, 1)).text = "注册地址："
    doc.save(template)

    spec = {
        "replace": {"Role": "项目经理"},
        "delete_tables": ["This instruction table should be removed"],
        "delete_paragraphs": ["This section should be removed entirely."],
        "append_pending": True,
    }
    spec_path = tmp_path / "plan.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "output.docx"

    result = W.fill_template(template, output, spec_path)

    assert result["tables_before"] == 2
    assert result["tables_after"] == 1
    assert result["deleted_tables"] == 1
    assert result["deleted_paragraphs"] == 1
    assert result["pending_added"] == 1

    filled = Document(str(output))
    text = "\n".join(p.text for p in filled.paragraphs)
    assert "项目经理" in text
    assert "[Role]" not in text
    assert filled.tables[0].cell(1, 0).text == "注册地址：待补充"
    assert len(filled.tables[0].rows[1].cells) == 2


def test_fill_template_accepts_bracketed_keys(tmp_path: Path) -> None:
    from docx import Document

    template = tmp_path / "template.docx"
    doc = Document()
    doc.add_paragraph("被审计单位：【1.被审计单位名称】")
    doc.add_paragraph("【2.主要业务】")
    doc.save(template)

    spec = {"replace": {"【1.被审计单位名称】": "某某公司", "2.主要业务": "硅片"}}
    spec_path = tmp_path / "plan.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "output.docx"

    result = W.fill_template(template, output, spec_path)

    assert result["replaced"] == 2
    filled = Document(str(output))
    text = "\n".join(p.text for p in filled.paragraphs)
    assert "某某公司" in text
    assert "硅片" in text
    assert "【1.被审计单位名称】" not in text
    assert "【2.主要业务】" not in text


def test_fill_template_rejects_output_as_template(tmp_path: Path) -> None:
    from docx import Document

    path = tmp_path / "draft.docx"
    doc = Document()
    doc.add_paragraph("Role: [Role]")
    doc.save(path)
    spec_path = tmp_path / "plan.json"
    spec_path.write_text(json.dumps({"replace": {"Role": "项目经理"}}, ensure_ascii=False), encoding="utf-8")

    try:
        W.fill_template(path, path, spec_path)
    except ValueError as exc:
        assert "replace-text" in str(exc)
    else:
        raise AssertionError("输出当模板重复 fill-template 应被拒绝")


def test_replace_text_keeps_tables_and_replaces_body(tmp_path: Path) -> None:
    from docx import Document

    path = tmp_path / "draft.docx"
    doc = Document()
    doc.add_paragraph("营业收入同比增长 12.3%。")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "字段"
    table.cell(0, 1).text = "值"
    doc.save(path)

    spec_path = tmp_path / "replace.json"
    spec_path.write_text(json.dumps({
        "replace": {" 12.3%。": " 12.3%（2025年报第 112 页）。"},
    }, ensure_ascii=False), encoding="utf-8")

    result = W.replace_text_document(path, spec_path)

    assert result["replaced"] == 1
    fixed = Document(str(path))
    assert "2025年报第 112 页" in fixed.paragraphs[0].text
    assert len(fixed.tables) == 1
    assert fixed.tables[0].cell(0, 0).text == "字段"
