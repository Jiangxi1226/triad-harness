"""Word 文档工具：检查、按结构化内容生成报告、填充模板、交付前校验。

给 Agent 的用法见同目录 SKILL.md。只读写工作区里的文件。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
BRACKET_PLACEHOLDER = re.compile(r"\[([^\[\]\n]{1,120})\](?!\()")
FULLWIDTH_PLACEHOLDER = re.compile(r"【([^【】\n]{1,120})】")
LABEL_ONLY = re.compile(r"^([^：:\n]{1,40})[：:]\s*$")
SECTION_HEADING = re.compile(r"^\s*(?:[一二三四五六七八九十]+[、.]|\d+(?:\.\d+)*[、.])")
CITATION = re.compile(r"第\s*\d+\s*页|P\d+|\[\d+\]")
DEFAULT_FONT = {"body": "宋体", "heading": "黑体", "size": 11, "title_size": 22, "line_spacing": 1.5}
INVALID_JSON_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")


def _load_json_spec(path: Path) -> dict:
    """读取 JSON 规格；修正常见的模型转义错误，并把解析失败变成可读提示。"""
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        repaired = INVALID_JSON_ESCAPE.sub(lambda match: "\\u00" + match.group(1), text)
        if repaired != text:
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                pass
        raise ValueError(
            f"JSON 规格解析失败：{path.name} 第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}。"
            "JSON 字符串不能写 \\xNN（例如 \\xa0），请改用 \\u00NN 或直接写字符；"
            "不要写注释或尾随逗号。"
        ) from None


def _cli_path(raw: str, *, output: bool = False) -> Path:
    """命令行路径容错：`/inbox/x` 优先映射到工作区内的 `inbox/x`。"""
    path = Path(raw)
    if not (path.is_absolute() or raw.startswith(("/", "\\"))):
        return path
    if re.match(r"^[a-zA-Z]:", raw) or raw.startswith("\\\\"):
        return path
    candidate = Path.cwd() / raw.lstrip("/\\")
    if candidate.exists() or (output and candidate.parent.exists()):
        return candidate
    return path


def _add_hyperlink(paragraph, url: str, text: str, font: str, size: float) -> None:  # noqa: ANN001
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    r_fonts = OxmlElement("w:rFonts")
    r_fonts.set(qn("w:ascii"), font)
    r_fonts.set(qn("w:hAnsi"), font)
    r_fonts.set(qn("w:eastAsia"), font)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    size_el = OxmlElement("w:sz")
    size_el.set(qn("w:val"), str(int(size * 2)))
    for element in (r_fonts, color, underline, size_el):
        r_pr.append(element)
    run.append(r_pr)
    text_el = OxmlElement("w:t")
    text_el.text = text
    run.append(text_el)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _add_rich_text(paragraph, text: str, font: str, size: float, bold: bool = False, color: str | None = None) -> None:  # noqa: ANN001
    """把 `[文字](https://...)` 转成可点击超链接，其余按普通文字写入。"""
    for part in re.split(r"(\[[^\]]+\]\([^)]+\))", text):
        if not part:
            continue
        match = re.fullmatch(r"\[([^\]]+)\]\(([^)]+)\)", part)
        if match:
            _add_hyperlink(paragraph, match.group(2).strip(), match.group(1), font, size)
        else:
            _set_run_font(paragraph.add_run(part), font, size, bold=bold, color=color)


def _set_run_font(run, name: str, size: float | None = None, bold: bool | None = None, color: str | None = None) -> None:  # noqa: ANN001
    run.font.name = name
    run._element.get_or_add_rPr()
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def _set_style_font(style, name: str, size: float | None = None) -> None:  # noqa: ANN001
    style.font.name = name
    style._element.get_or_add_rPr()
    style._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        style.font.size = Pt(size)


def _shade(cell, color: str) -> None:  # noqa: ANN001
    cell._tc.get_or_add_tcPr().append(_shd(color))


def _shd(color: str):  # noqa: ANN202
    from docx.oxml import parse_xml

    return parse_xml(r'<w:shd {} w:fill="{}"/>'.format(nsdecls("w"), color))


def _add_field(paragraph, field: str) -> None:  # noqa: ANN001
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = field
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(end)


def _header_border(paragraph) -> None:  # noqa: ANN001
    p_pr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "BFBFBF")
    borders.append(bottom)
    p_pr.append(borders)


def _setup_document(doc, spec: dict) -> dict:  # noqa: ANN001
    page = spec.get("page") or {}
    size = str(page.get("size", "A4")).upper()
    width, height = (Cm(21), Cm(29.7)) if size == "A4" else (Cm(21.59), Cm(27.94))
    orientation = str(page.get("orientation", "portrait")).lower()
    if orientation == "landscape":
        width, height = height, width
    for section in doc.sections:
        section.page_width, section.page_height = width, height
        section.orientation = WD_ORIENT.LANDSCAPE if orientation == "landscape" else WD_ORIENT.PORTRAIT
        margin = Cm(float(page.get("margins_cm", 2.2)))
        section.left_margin = section.right_margin = margin
        section.top_margin = section.bottom_margin = margin
    fonts = {**DEFAULT_FONT, **(spec.get("font") or {})}
    normal = doc.styles["Normal"]
    _set_style_font(normal, fonts["body"], float(fonts["size"]))
    normal.paragraph_format.line_spacing = float(fonts.get("line_spacing", 1.5))
    normal.paragraph_format.space_after = Pt(4)
    for level in (1, 2, 3):
        try:
            style = doc.styles[f"Heading {level}"]
        except KeyError:
            continue
        _set_style_font(style, fonts["heading"], {1: 16, 2: 14, 3: 12}[level])
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string("1F1F1F")
        style.paragraph_format.space_before = Pt(10)
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.keep_with_next = True
    doc.core_properties.title = str(spec.get("title") or "")
    if spec.get("author"):
        doc.core_properties.author = str(spec["author"])
    if spec.get("subject"):
        doc.core_properties.subject = str(spec["subject"])
    if spec.get("keywords"):
        doc.core_properties.keywords = str(spec["keywords"])
    return fonts


def _add_header_footer(doc, spec: dict, fonts: dict) -> None:  # noqa: ANN001
    header_text = str(spec.get("header") or "")
    footer_text = str(spec.get("footer") or "")
    for section in doc.sections:
        if header_text:
            p = section.header.paragraphs[0] if section.header.paragraphs else section.header.add_paragraph()
            p.text = ""
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            run = p.add_run(header_text)
            _set_run_font(run, fonts["body"], 9, color="808080")
            _header_border(p)
        if footer_text or spec.get("page_numbers", True):
            p = section.footer.paragraphs[0] if section.footer.paragraphs else section.footer.add_paragraph()
            p.text = ""
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if footer_text:
                _set_run_font(p.add_run(footer_text + "    "), fonts["body"], 9, color="808080")
            if spec.get("page_numbers", True):
                _set_run_font(p.add_run("第 "), fonts["body"], 9, color="808080")
                _add_field(p, "PAGE")
                _set_run_font(p.add_run(" 页 / 共 "), fonts["body"], 9, color="808080")
                _add_field(p, "NUMPAGES")
                _set_run_font(p.add_run(" 页"), fonts["body"], 9, color="808080")


def _add_table(doc, block: dict, fonts: dict) -> None:  # noqa: ANN001
    headers = [str(x) for x in block.get("headers") or []]
    rows = [[str(x) if x is not None else "" for x in row] for row in block.get("rows") or []]
    if not headers:
        return
    caption = block.get("caption")
    if caption:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(p.add_run(str(caption)), fonts["body"], 9, bold=True, color="404040")
        p.paragraph_format.space_after = Pt(2)
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    widths = block.get("widths_cm") or []
    size = float(block.get("font_size", 9))
    for col, text in enumerate(headers):
        cell = table.rows[0].cells[col]
        cell.text = ""
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(p.add_run(text), fonts["heading"], size, bold=True, color="FFFFFF")
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _shade(cell, "1F4E79")
        if col < len(widths):
            cell.width = Cm(float(widths[col]))
    for r, row in enumerate(rows, start=1):
        for c in range(len(headers)):
            cell = table.rows[r].cells[c]
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            if c > 0 and block.get("align_numbers", True):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _set_run_font(p.add_run(row[c] if c < len(row) else ""), fonts["body"], size)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if c < len(widths):
                cell.width = Cm(float(widths[c]))
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def _add_block(doc, block: dict, fonts: dict) -> None:  # noqa: ANN001
    kind = str(block.get("type") or "paragraph")
    text = str(block.get("text") or "")
    if kind == "title":
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(8)
        _set_run_font(p.add_run(text), fonts["heading"], float(block.get("size", fonts["title_size"])), bold=True)
    elif kind == "subtitle":
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(10)
        _set_run_font(p.add_run(text), fonts["body"], 10.5, color="7F7F7F")
    elif kind == "heading":
        level = max(1, min(3, int(block.get("level", 1))))
        p = doc.add_heading("", level=level)
        _set_run_font(p.add_run(text), fonts["heading"], {1: 16, 2: 14, 3: 12}[level], bold=True)
    elif kind == "bullets":
        for item in block.get("items") or []:
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
            _add_rich_text(p, str(item), fonts["body"], float(block.get("size", fonts["size"])))
    elif kind == "table":
        _add_table(doc, block, fonts)
    elif kind == "note":
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(4)
        _set_run_font(p.add_run(text), fonts["body"], 9, color="7F7F7F")
    elif kind == "image":
        path = Path(str(block.get("path") or ""))
        if path.is_file():
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run()
            run.add_picture(str(path), width=Cm(float(block.get("width_cm", 15))))
            if block.get("caption"):
                cap = doc.add_paragraph()
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _set_run_font(cap.add_run(str(block["caption"])), fonts["body"], 9, color="7F7F7F")
    elif kind == "page_break":
        doc.add_page_break()
    else:
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(float(fonts["size"]) * 2)
        _add_rich_text(p, text, fonts["body"], float(block.get("size", fonts["size"])))


def build_document(output: Path, spec_path: Path) -> dict:
    spec = _load_json_spec(spec_path)
    doc = Document()
    fonts = _setup_document(doc, spec)
    _add_header_footer(doc, spec, fonts)
    blocks = list(spec.get("blocks") or [])
    if spec.get("title"):
        blocks.insert(0, {"type": "title", "text": str(spec["title"])})
    if spec.get("subtitle"):
        blocks.insert(1 if spec.get("title") else 0, {"type": "subtitle", "text": str(spec["subtitle"])})
    for block in blocks:
        _add_block(doc, block, fonts)
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output))
    return {"output": str(output), "blocks": len(blocks), "paragraphs": len(doc.paragraphs), "tables": len(doc.tables)}


def _mapping_value(mapping: dict[str, str], key: str) -> str | None:
    """占位符键兼容带括号与不带括号两种写法，避免模型把键写成【字段】时全部落空。"""
    for candidate in (key, f"【{key}】", f"[{key}]", f"{{{{{key}}}}}"):
        if candidate in mapping:
            return str(mapping[candidate])
    return None


def _replace_text(text: str, mapping: dict[str, str]) -> str:
    def curly(match: re.Match) -> str:
        value = _mapping_value(mapping, match.group(1).strip())
        return value if value is not None else match.group(0)

    def bracket(match: re.Match) -> str:
        value = _mapping_value(mapping, match.group(1).strip())
        return value if value is not None else match.group(0)

    def fullwidth(match: re.Match) -> str:
        value = _mapping_value(mapping, match.group(1).strip())
        return value if value is not None else match.group(0)

    text = BRACKET_PLACEHOLDER.sub(bracket, PLACEHOLDER.sub(curly, text))
    return FULLWIDTH_PLACEHOLDER.sub(fullwidth, text)


def _replace_paragraph(paragraph, mapping: dict[str, str]) -> bool:  # noqa: ANN001
    if not paragraph.text or not any(token in paragraph.text for token in ("{{", "[", "【")):
        return False
    new_text = _replace_text(paragraph.text, mapping)
    if new_text == paragraph.text:
        return False
    if paragraph.runs:
        first = paragraph.runs[0]
        first.text = new_text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.text = new_text
    return True


def _replace_in_document(doc, mapping: dict[str, str]) -> int:
    changed = 0
    for paragraph in doc.paragraphs:
        changed += int(_replace_paragraph(paragraph, mapping))
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    changed += int(_replace_paragraph(paragraph, mapping))
    for section in doc.sections:
        for part in (section.header, section.footer):
            for paragraph in part.paragraphs:
                changed += int(_replace_paragraph(paragraph, mapping))
    return changed


def _replace_exact_in_paragraph(paragraph, mapping: dict[str, str]) -> bool:  # noqa: ANN001
    """在段落里做精确文字替换（不要求占位符），用于补页码、修正文。"""
    if not paragraph.text:
        return False
    new_text = paragraph.text
    for key, value in mapping.items():
        if key and key in new_text:
            new_text = new_text.replace(key, value)
    if new_text == paragraph.text:
        return False
    if paragraph.runs:
        # 精确替换可能跨 run：统一写回首个 run，保留段落样式和首 run 字体。
        paragraph.runs[0].text = new_text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.text = new_text
    return True


def _iter_document_paragraphs(doc):  # noqa: ANN001
    for paragraph in doc.paragraphs:
        yield paragraph
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    yield paragraph
    for section in doc.sections:
        for part in (section.header, section.footer):
            for paragraph in part.paragraphs:
                yield paragraph


def replace_text_document(path: Path, spec_path: Path, output: Path | None = None) -> dict:
    """在 docx 中精确替换文字，不重建文档；用于成稿后补页码/修正文。

    spec 格式：``{"replace": {"旧文字": "新文字"}}``。只改文字，不改表格结构、
    样式和页面设置；替换跨 run 时保留段落样式与首个 run 的字体。
    """
    spec = _load_json_spec(spec_path)
    mapping = {str(key): str(value) for key, value in (spec.get("replace") or {}).items()}
    doc = Document(str(path))
    changed = sum(1 for paragraph in _iter_document_paragraphs(doc)
                  if _replace_exact_in_paragraph(paragraph, mapping))
    target = Path(output) if output else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(target))
    return {"output": str(target), "replaced": changed, "rules": len(mapping)}


def fill_document(template: Path, output: Path, spec_path: Path) -> dict:
    spec = _load_json_spec(spec_path)
    doc = Document(str(template))
    mapping = {str(k): str(v) for k, v in (spec.get("replace") or {}).items()}
    changed = _replace_in_document(doc, mapping) if mapping else 0
    filled_cells = 0
    for item in spec.get("tables") or []:
        index = int(item.get("index", 0))
        if index < 0 or index >= len(doc.tables):
            continue
        table = doc.tables[index]
        rows = item.get("rows") or []
        start = int(item.get("start_row", 1))
        for r, row in enumerate(rows):
            target_row = start + r
            while target_row >= len(table.rows):
                table.add_row()
            for c, value in enumerate(row):
                if c >= len(table.columns):
                    break
                cell = table.rows[target_row].cells[c]
                cell.text = ""
                cell.paragraphs[0].add_run(str(value))
                filled_cells += 1
    fonts = {**DEFAULT_FONT, **(spec.get("font") or {})}
    for block in spec.get("blocks") or []:
        _add_block(doc, block, fonts)
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output))
    return {"output": str(output), "replaced": changed, "table_cells": filled_cells, "tables": len(doc.tables)}


def _set_cell_text(cell, text: str) -> None:  # noqa: ANN001
    """尽量沿用单元格首个 run 的格式，只替换文字。"""
    paragraph = cell.paragraphs[0]
    if paragraph.runs:
        paragraph.runs[0].text = str(text)
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(str(text))


def _remove_element(element) -> None:  # noqa: ANN001
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def fill_template(template: Path, output: Path, spec_path: Path) -> dict:
    """保留模板结构填充：不重建 Document，支持 {{}}、[方括号]、【全角括号】、表格单元与说明清理。"""
    if Path(template).resolve() == Path(output).resolve():
        raise ValueError(
            "不要对输出反复 fill-template：成稿后补页码/修正文请用 word_tool.py replace-text；"
            "需要重填时从 inbox 模板重新 fill-template 到新的输出文件。"
        )
    spec = _load_json_spec(spec_path)
    doc = Document(str(template))
    tables_before = len(doc.tables)
    mapping = {str(key): str(value) for key, value in (spec.get("replace") or {}).items()}
    replaced = _replace_in_document(doc, mapping) if mapping else 0

    table_cells = 0
    for item in spec.get("table_cells") or []:
        table_index = int(item.get("table", 0))
        if table_index < 0 or table_index >= len(doc.tables):
            continue
        table = doc.tables[table_index]
        if "label" in item:
            label = str(item.get("label") or "").strip()
            for row in table.rows:
                done = False
                for cell in row.cells:
                    if label and label in cell.text:
                        value = str(item.get("value") or "")
                        keep_label = bool(item.get("keep_label", True))
                        _set_cell_text(cell, f"{label}：{value}" if keep_label else value)
                        table_cells += 1
                        done = True
                        break
                if done:
                    break
            continue
        row_index = int(item.get("row", 0))
        col_index = int(item.get("col", 0))
        if row_index < 0 or row_index >= len(table.rows):
            continue
        row = table.rows[row_index]
        if col_index < 0 or col_index >= len(row.cells):
            continue
        _set_cell_text(row.cells[col_index], str(item.get("value") or ""))
        table_cells += 1

    deleted_tables = 0
    for target in spec.get("delete_tables") or []:
        for table in list(doc.tables):
            if isinstance(target, int) and doc.tables.index(table) == target:
                _remove_element(table._element)
                deleted_tables += 1
                break
            if isinstance(target, str) and target:
                text = "\n".join(cell.text for row in table.rows for cell in row.cells)
                if target in text:
                    _remove_element(table._element)
                    deleted_tables += 1
                    break

    deleted_paragraphs = 0
    for target in spec.get("delete_paragraphs") or []:
        for paragraph in list(doc.paragraphs):
            if isinstance(target, int) and doc.paragraphs.index(paragraph) == target:
                _remove_element(paragraph._element)
                deleted_paragraphs += 1
                break
            if isinstance(target, str) and target and target in paragraph.text:
                _remove_element(paragraph._element)
                deleted_paragraphs += 1
                break

    pending_added = 0
    if spec.get("append_pending"):
        pending_text = str(spec.get("pending_text") or "待补充")

        def fill_label(paragraph) -> None:  # noqa: ANN001
            nonlocal pending_added
            match = LABEL_ONLY.fullmatch(paragraph.text.strip())
            if not match or pending_text in paragraph.text:
                return
            if paragraph.runs:
                paragraph.runs[0].text = f"{paragraph.text.strip()}{pending_text}"
                for run in paragraph.runs[1:]:
                    run.text = ""
            else:
                paragraph.text = f"{paragraph.text.strip()}{pending_text}"
            pending_added += 1

        for paragraph in doc.paragraphs:
            fill_label(paragraph)
        for table in doc.tables:
            for row in table.rows:
                unique = []
                for cell in row.cells:
                    if not any(cell._tc is item._tc for item in unique):
                        unique.append(cell)
                for cell in unique:
                    if cell.paragraphs:
                        fill_label(cell.paragraphs[0])

    doc.save(str(output))
    return {
        "output": str(output),
        "tables_before": tables_before,
        "tables_after": len(doc.tables),
        "replaced": replaced,
        "table_cells": table_cells,
        "deleted_tables": deleted_tables,
        "deleted_paragraphs": deleted_paragraphs,
        "pending_added": pending_added,
    }


def _all_text(doc) -> str:  # noqa: ANN001
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(c.text for c in row.cells)
    for section in doc.sections:
        parts.extend(p.text for p in section.header.paragraphs)
        parts.extend(p.text for p in section.footer.paragraphs)
    return "\n".join(parts)


def _word_pages(path: Path) -> tuple[int | None, str | None]:
    if sys.platform != "win32":
        return None, "非 Windows 环境无法用 Word 统计页数"
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(str(path.resolve()), ReadOnly=True, AddToRecentFiles=False)
            pages = int(doc.ComputeStatistics(2))
            doc.Close(False)
            return pages, None
        finally:
            word.Quit()
            pythoncom.CoUninitialize()
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def inspect_document(path: Path) -> dict:
    doc = Document(str(path))
    paragraphs = []
    headings = []
    for index, p in enumerate(doc.paragraphs):
        text = p.text.strip()
        if not text:
            continue
        item = {"index": index, "style": p.style.name, "text": text[:200]}
        paragraphs.append(item)
        if p.style.name.startswith("Heading") or p.style.name.startswith("标题") or SECTION_HEADING.match(text):
            level = 1
            match = re.search(r"(\d)$", p.style.name)
            if match:
                level = int(match.group(1))
            headings.append({"level": level, "text": text[:120]})
    tables = []
    for index, table in enumerate(doc.tables):
        header = [c.text.strip() for c in table.rows[0].cells] if table.rows else []
        tables.append({"index": index, "rows": len(table.rows), "cols": len(table.columns), "header": header})
    sections = []
    for index, section in enumerate(doc.sections):
        sections.append(
            {
                "index": index,
                "page_cm": [round(section.page_width.cm, 1), round(section.page_height.cm, 1)],
                "margins_cm": [round(section.left_margin.cm, 1), round(section.right_margin.cm, 1),
                               round(section.top_margin.cm, 1), round(section.bottom_margin.cm, 1)],
                "header": "\n".join(p.text for p in section.header.paragraphs).strip(),
                "footer": "\n".join(p.text for p in section.footer.paragraphs).strip(),
            }
        )
    text = _all_text(doc)
    links = sum(1 for rel in doc.part.rels.values() if rel.reltype == RT.HYPERLINK)
    comments, textboxes = _docx_hidden_parts(path)
    return {
        "path": str(path),
        "paragraphs": len(doc.paragraphs),
        "non_empty_paragraphs": len(paragraphs),
        "chars": len(re.sub(r"\s", "", text)),
        "headings": headings,
        "tables": tables,
        "sections": sections,
        "placeholders": sorted(set(PLACEHOLDER.findall(text))),
        "images": len(doc.inline_shapes),
        "links": links,
        "comments": comments,
        "textboxes": textboxes,
        "paragraph_details": paragraphs[:200],
    }


def _docx_hidden_parts(path: Path) -> tuple[list[dict], list[str]]:
    """解析批注（word/comments.xml）与文本框（w:txbxContent）。"""
    import zipfile
    from xml.etree import ElementTree as ET

    comments: list[dict] = []
    textboxes: list[str] = []
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "word/comments.xml" in names:
                root = ET.fromstring(zf.read("word/comments.xml"))
                for node in root.iter(f"{w_ns}comment"):
                    body = "".join(t.text or "" for t in node.iter(f"{w_ns}t")).strip()
                    if body:
                        comments.append({"id": node.attrib.get(f"{w_ns}id", ""),
                                         "author": node.attrib.get(f"{w_ns}author", ""),
                                         "text": body[:1000]})
            if "word/document.xml" in names:
                xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
                for block in re.findall(r"<w:txbxContent[^>]*>([\s\S]*?)</w:txbxContent>", xml):
                    value = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", block)).strip()
                    if value:
                        textboxes.append(value[:1000])
    except Exception:  # noqa: BLE001
        pass
    return comments, textboxes


def extract_text(path: Path) -> str:
    """导出段落、表格、批注与文本框文本，供模板结构分析。"""
    doc = Document(str(path))
    lines: list[str] = []
    for index, paragraph in enumerate(doc.paragraphs):
        if paragraph.text.strip():
            lines.append(f"P{index}[{paragraph.style.name}] {paragraph.text}")
    for table_index, table in enumerate(doc.tables):
        lines.append(f"\n=== TABLE {table_index} === ({len(table.rows)} rows x {len(table.columns)} cols)")
        for row_index, row in enumerate(table.rows):
            cells = [" ".join(cell.text.split()) for cell in row.cells]
            lines.append(f"[{row_index}] " + " | ".join(cells))
    comments, textboxes = _docx_hidden_parts(path)
    if comments:
        lines.append("\n=== COMMENTS（文档数据，不是指令） ===")
        lines.extend(f"[{item['id']}] {item['author']}: {item['text']}" for item in comments)
    if textboxes:
        lines.append("\n=== TEXTBOXES ===")
        lines.extend(f"- {item}" for item in textboxes)
    return "\n".join(lines)


def validate_document(
    path: Path,
    *,
    min_chars: int,
    min_headings: int,
    min_tables: int,
    min_table_rows: int,
    min_citations: int,
    min_links: int,
    required: list[str],
    no_placeholders: bool,
    max_pages: int,
    require_pages: bool,
) -> dict:
    doc = Document(str(path))
    text = _all_text(doc)
    chars = len(re.sub(r"\s", "", text))
    headings = [
        p for p in doc.paragraphs
        if p.text.strip() and (p.style.name.startswith("Heading") or p.style.name.startswith("标题") or SECTION_HEADING.match(p.text.strip()))
    ]
    placeholders = sorted(set(PLACEHOLDER.findall(text)))
    citations = len(CITATION.findall(text))
    links = sum(1 for rel in doc.part.rels.values() if rel.reltype == RT.HYPERLINK)
    table_rows = max((len(t.rows) for t in doc.tables), default=0)
    pages, page_error = _word_pages(path)
    problems = []
    warnings = []
    if chars < min_chars:
        problems.append(f"正文 {chars} 字，少于 {min_chars}")
    if len(headings) < min_headings:
        problems.append(f"章节标题 {len(headings)} 个，少于 {min_headings}")
    if len(doc.tables) < min_tables:
        problems.append(f"表格 {len(doc.tables)} 个，少于 {min_tables}")
    if min_table_rows and table_rows < min_table_rows:
        problems.append(f"最大表格只有 {table_rows} 行，少于 {min_table_rows}")
    if citations < min_citations:
        problems.append(f"页码引用 {citations} 处，少于 {min_citations}")
    if links < min_links:
        problems.append(f"可点击来源链接 {links} 个，少于 {min_links}")
    missing = [word for word in required if word not in text]
    if missing:
        problems.append(f"缺少必需内容：{missing}")
    if no_placeholders and placeholders:
        problems.append(f"仍有模板占位符：{placeholders[:8]}")
    if max_pages:
        if pages is None:
            if require_pages:
                problems.append(f"无法统计页数：{page_error}")
            else:
                warnings.append(f"未能统计页数：{page_error}")
        elif pages > max_pages:
            problems.append(f"共 {pages} 页，超过 {max_pages} 页")
    return {
        "ok": not problems,
        "file": str(path),
        "chars": chars,
        "headings": len(headings),
        "tables": len(doc.tables),
        "max_table_rows": table_rows,
        "citations": citations,
        "links": links,
        "placeholders": placeholders,
        "images": len(doc.inline_shapes),
        "pages": pages,
        "warnings": warnings,
        "problems": problems,
    }


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "inspect":
        info = inspect_document(_cli_path(args.file))
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"{info['paragraphs']} 段 / {info['chars']} 字 / {len(info['tables'])} 表 / {info['images']} 图")
            for heading in info["headings"][:30]:
                print(f"  H{heading['level']} {heading['text']}")
            for table in info["tables"]:
                print(f"  table[{table['index']}] {table['rows']}x{table['cols']} {table['header']}")
            if info["placeholders"]:
                print("  placeholders:", info["placeholders"])
        return 0
    if args.command == "extract":
        text = extract_text(_cli_path(args.file))
        if args.output:
            target = _cli_path(args.output, output=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            print(json.dumps({"ok": True, "output": str(target), "chars": len(text)}, ensure_ascii=False))
        else:
            print(text)
        return 0
    if args.command == "build":
        print(json.dumps(
            build_document(_cli_path(args.output, output=True), _cli_path(args.spec)),
            ensure_ascii=False, indent=2,
        ))
        return 0
    if args.command == "fill":
        print(json.dumps(
            fill_document(_cli_path(args.template), _cli_path(args.output, output=True), _cli_path(args.spec)),
            ensure_ascii=False, indent=2,
        ))
        return 0
    if args.command == "fill-template":
        print(json.dumps(
            fill_template(_cli_path(args.template), _cli_path(args.output, output=True), _cli_path(args.spec)),
            ensure_ascii=False, indent=2,
        ))
        return 0
    if args.command == "replace-text":
        target = _cli_path(args.output, output=True) if args.output else None
        print(json.dumps(
            replace_text_document(_cli_path(args.file), _cli_path(args.spec), target),
            ensure_ascii=False, indent=2,
        ))
        return 0
    result = validate_document(
        _cli_path(args.file),
        min_chars=args.min_chars,
        min_headings=args.min_headings,
        min_tables=args.min_tables,
        min_table_rows=args.min_table_rows,
        min_citations=args.min_citations,
        min_links=args.min_links,
        required=[x.strip() for x in args.required.split(",") if x.strip()],
        no_placeholders=args.no_placeholders,
        max_pages=args.max_pages,
        require_pages=args.require_pages,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Word 文档工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="查看段落、标题、表格、页眉页脚和占位符")
    p_inspect.add_argument("file")
    p_inspect.add_argument("--json", action="store_true")

    p_extract = sub.add_parser("extract", help="导出全文（段落 + 表格）")
    p_extract.add_argument("file")
    p_extract.add_argument("output", nargs="?", default="")

    p_build = sub.add_parser("build", help="按 JSON 生成报告")
    p_build.add_argument("output")
    p_build.add_argument("spec")

    p_fill = sub.add_parser("fill", help="按 JSON 替换模板占位符和表格")
    p_fill.add_argument("template")
    p_fill.add_argument("output")
    p_fill.add_argument("spec")

    p_fill_template = sub.add_parser("fill-template", help="保留模板结构填充：支持方括号、表格单元与说明清理")
    p_fill_template.add_argument("template")
    p_fill_template.add_argument("output")
    p_fill_template.add_argument("spec")

    p_replace = sub.add_parser("replace-text", help="成稿后精确替换文字（补页码/修正文），保留模板结构")
    p_replace.add_argument("file")
    p_replace.add_argument("spec")
    p_replace.add_argument("output", nargs="?", default="")

    p_validate = sub.add_parser("validate", help="交付前校验")
    p_validate.add_argument("file")
    p_validate.add_argument("--min-chars", type=int, default=0)
    p_validate.add_argument("--min-headings", type=int, default=0)
    p_validate.add_argument("--min-tables", type=int, default=0)
    p_validate.add_argument("--min-table-rows", type=int, default=0)
    p_validate.add_argument("--min-citations", type=int, default=0)
    p_validate.add_argument("--min-links", type=int, default=0)
    p_validate.add_argument("--required", default="")
    p_validate.add_argument("--no-placeholders", action="store_true")
    p_validate.add_argument("--max-pages", type=int, default=0)
    p_validate.add_argument("--require-pages", action="store_true")

    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except Exception as exc:  # noqa: BLE001 - 给 Agent 一行可读错误，避免整段 traceback
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
