"""办公校验器单测：清洗结果、DOCX 结构、PPTX 结构。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARENA = ROOT / "agent-arena"
if str(ARENA) not in sys.path:
    sys.path.insert(0, str(ARENA))

import office_tools as OT  # noqa: E402


def _make_cleaning_workbook(path: Path, *, with_nulls: bool) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    original = wb.active
    original.title = "销售明细"
    original.append(["订单号", "客户名称", "区域", "销售额", "销售日期"])
    original.append(["A1", "甲公司", "华东", 100, datetime(2025, 1, 1)])
    original.append(["A2", "乙公司", "华南", 200, datetime(2025, 1, 2)])

    rules = wb.create_sheet("清洗规则说明")
    rules.append(["规则", "处理条数"])
    rules.append(["空值填未知", 2])

    cleaned = wb.create_sheet("清洗后明细")
    cleaned.append(["订单号", "客户名称", "区域", "销售额", "销售日期"])
    if with_nulls:
        cleaned.append(["A1", None, "华东", 100, datetime(2025, 1, 1)])
        cleaned.append(["A2", "乙公司", None, 200, datetime(2025, 1, 2)])
    else:
        cleaned.append(["A1", "甲公司", "华东", 100, datetime(2025, 1, 1)])
        cleaned.append(["A2", "乙公司", "华南", 200, datetime(2025, 1, 2)])
    wb.save(path)


def _original_workbook(path: Path) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "销售明细"
    ws.append(["订单号", "客户名称", "区域", "销售额", "销售日期"])
    ws.append(["A1", "甲公司", "华东", 100, datetime(2025, 1, 1)])
    ws.append(["A2", "乙公司", "华南", 200, datetime(2025, 1, 2)])
    wb.save(path)


def test_verify_cleaning_prefers_detail_sheet_and_reports_nulls(tmp_path: Path) -> None:
    before = tmp_path / "before.xlsx"
    after = tmp_path / "after.xlsx"
    _original_workbook(before)
    _make_cleaning_workbook(after, with_nulls=True)

    result = OT.verify_cleaning(str(before), str(after))

    assert result["cleaned_sheet"] == "清洗后明细"
    assert result["nulls"] == 2
    assert result["nulls_by_column"] == {"客户名称": 1, "区域": 1, "销售额": 0}
    assert result["ok"] is False
    assert any("空值" in item for item in result["failures"])


def test_verify_cleaning_accepts_complete_sheet(tmp_path: Path) -> None:
    before = tmp_path / "before.xlsx"
    after = tmp_path / "after.xlsx"
    _original_workbook(before)
    _make_cleaning_workbook(after, with_nulls=False)

    result = OT.verify_cleaning(str(before), str(after))

    assert result["ok"] is True
    assert result["nulls"] == 0
    assert result["duplicate_ids"] == 0
    assert result["dates_ok"] is True


def _make_docx_template(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph("This section should contain background information.")
    instruction = doc.add_table(rows=1, cols=1)
    instruction.cell(0, 0).text = "This section should be removed"
    first = doc.add_table(rows=2, cols=2)
    first.cell(0, 0).text = "项目"
    first.cell(0, 1).text = "内容"
    second = doc.add_table(rows=3, cols=2)
    second.cell(0, 0).text = "字段"
    second.cell(0, 1).text = "值"
    doc.save(path)


def test_verify_docx_ignores_bracketed_page_citations(tmp_path: Path) -> None:
    template = tmp_path / "template.docx"
    output = tmp_path / "output.docx"
    _make_docx_template(template)

    from docx import Document

    doc = Document(str(template))
    doc.paragraphs[0].text = "营业收入同比增长（年报第12页）。[年报P15] [三季报P6] [公司名称]"
    doc.save(output)

    result = OT.verify_docx(template=str(template), output=str(output), max_blanks=10)

    assert "[年报P15]" not in result["placeholders"]
    assert "[三季报P6]" not in result["placeholders"]
    assert result["placeholders"] == ["[公司名称]"]


def test_verify_docx_reports_placeholder_and_notes(tmp_path: Path) -> None:
    template = tmp_path / "template.docx"
    output = tmp_path / "output.docx"
    _make_docx_template(template)

    from docx import Document

    doc = Document(str(template))
    doc.paragraphs[0].text = "[Role]"
    doc.save(output)
    (tmp_path / "招标书_填充说明.md").write_text("说明", encoding="utf-8")

    result = OT.verify_docx(
        template=str(template), output=str(output),
        max_blanks=10, max_placeholders=0, require_notes=True, notes_keyword="招标",
    )

    assert result["content_table_ratio"] == 1.0
    assert result["placeholders"] == ["[Role]"]
    assert result["notes_file"]
    assert result["ok"] is False


def test_verify_docx_accepts_clean_output(tmp_path: Path) -> None:
    template = tmp_path / "template.docx"
    output = tmp_path / "output.docx"
    _make_docx_template(template)

    from docx import Document

    doc = Document(str(template))
    doc.paragraphs[0].text = "项目背景已填写"
    doc.save(output)

    result = OT.verify_docx(template=str(template), output=str(output), max_blanks=10)

    assert result["ok"] is True
    assert result["placeholders"] == []


def test_verify_pptx_checks_pages_charts_and_notes(tmp_path: Path) -> None:
    from PIL import Image
    from pptx import Presentation
    from pptx.util import Inches

    template = tmp_path / "template.pptx"
    prs = Presentation()
    blank = prs.slide_layouts[6]
    for index in range(2):
        slide = prs.slides.add_slide(blank)
        slide.notes_slide.notes_text_frame.text = f"第 {index + 1} 页说明"
    prs.save(template)

    output = tmp_path / "output.pptx"
    prs = Presentation(str(template))
    image_path = tmp_path / "chart.png"
    Image.new("RGB", (120, 80), "white").save(image_path)
    prs.slides[0].shapes.add_picture(str(image_path), Inches(1), Inches(1), width=Inches(2))
    prs.save(output)

    result = OT.verify_pptx(
        template=str(template), output=str(output),
        min_slides=2, min_chart_pages=1, max_notes_cjk=50,
    )

    assert result["slides"] == 2
    assert result["chart_pages"] >= 1
    assert result["notes_missing"] == []
    assert result["ok"] is True
