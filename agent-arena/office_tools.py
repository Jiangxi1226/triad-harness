"""办公任务素材、结构校验与 MCP 服务共用的实现。"""

from __future__ import annotations

import hashlib
import json
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook


def hash_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _sheet_sig(ws) -> str:
    data = [[str(c.value) for c in row] for row in ws.iter_rows()]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode("utf-8")).hexdigest()


def profile_xlsx(path: str) -> dict:
    wb = load_workbook(path, data_only=False)
    sheets = []
    for ws in wb.worksheets:
        formulas = sum(
            1 for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")
        )
        sheets.append(
            {
                "name": ws.title,
                "rows": ws.max_row,
                "cols": ws.max_column,
                "charts": len(getattr(ws, "_charts", [])),
                "formulas": formulas,
            }
        )
    return {"path": str(path), "sheets": sheets}


def profile_docx(path: str) -> dict:
    from docx import Document

    doc = Document(path)
    heads = [p.text.strip() for p in doc.paragraphs if p.style.name.startswith("Heading") and p.text.strip()]
    return {
        "path": str(path),
        "paragraphs": len([p for p in doc.paragraphs if p.text.strip()]),
        "headings": heads,
        "tables": len(doc.tables),
    }


def profile_pptx(path: str) -> dict:
    """汇报 PPT 体检：页数、文字、空占位符、图表、图片、备注、尺寸、版式与逐页概况。"""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

    def _iter_shapes(shapes):  # noqa: ANN001, ANN202
        for shape in shapes:
            yield shape
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from _iter_shapes(shape.shapes)

    prs = Presentation(path)
    ignored = {PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.HEADER, PP_PLACEHOLDER.SLIDE_NUMBER}
    charts = pictures = text_chars = empty = 0
    layouts: list[str] = []
    slides: list[dict] = []
    for index, slide in enumerate(prs.slides):
        chars = 0
        for shape in _iter_shapes(slide.shapes):
            if getattr(shape, "has_chart", False):
                charts += 1
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                pictures += 1
            if not shape.has_text_frame:
                continue
            text = shape.text_frame.text.strip()
            chars += len(text)
            if not text and shape.is_placeholder and shape.placeholder_format.type not in ignored:
                empty += 1
        text_chars += chars
        layouts.append(slide.slide_layout.name)
        slides.append({"index": index, "layout": slide.slide_layout.name, "text_chars": chars})
    notes = sum(
        1
        for s in prs.slides
        if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip()
    )
    return {
        "path": str(path),
        "slides": len(prs.slides),
        "charts": charts,
        "notes": notes,
        "pictures": pictures,
        "text_chars": text_chars,
        "empty_placeholders": empty,
        "width": prs.slide_width,
        "height": prs.slide_height,
        "layouts": sorted(set(layouts)),
        "slide_details": slides,
    }


def _norm_cell(value) -> str:  # noqa: ANN001
    return re.sub(r"[\s\u3000]+", "", str(value or ""))


def _pick_original_sheet(wb):  # noqa: ANN001
    for ws in wb.worksheets:
        if ws.title.strip() == "销售明细":
            return ws
    for ws in wb.worksheets:
        if "原始" in ws.title:
            return ws
    return wb.worksheets[0]


def _pick_cleaned_sheet(wb, original_title: str):  # noqa: ANN001
    """优先精确命中「清洗后明细」，避免先撞上「清洗规则说明」。"""
    for target in ("清洗后明细", "清洗后数据", "清洗后"):
        for ws in wb.worksheets:
            if ws.title.strip() == target:
                return ws
    for ws in wb.worksheets:
        if "清洗后" in ws.title:
            return ws
    for ws in wb.worksheets:
        title = ws.title.strip()
        if "明细" in title and title != original_title.strip() and "规则" not in title:
            return ws
    return None


def _header_index(rows: list[list], keys: tuple[str, ...]) -> int:
    best = (0, -1)
    for index, row in enumerate(rows[:10]):
        texts = [_norm_cell(value) for value in row]
        hits = sum(1 for key in keys if any(key in text for text in texts))
        if hits > best[1]:
            best = (index, hits)
    return best[0] if best[1] > 0 else 0


def _find_column(header: list[str], *names: str, exclude: tuple[str, ...] = ()) -> int | None:
    for index, name in enumerate(header):
        if any(key in name for key in names) and not any(bad in name for bad in exclude):
            return index
    return None


def _as_number(value) -> float | None:  # noqa: ANN001
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        cleaned = re.sub(r"[^\d.\-]", "", str(value))
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def _date_state(values: list) -> tuple[bool, list[str]]:
    if not values:
        return False, ["日期列全部为空"]
    kinds = {type(value).__name__ for value in values}
    if kinds <= {"datetime", "date"}:
        return True, []
    if kinds <= {"str"}:
        patterns = {re.sub(r"\d", "9", str(value).strip()) for value in values}
        pattern = next(iter(patterns)) if len(patterns) == 1 else ""
        looks_like_date = bool(re.search(r"9{4}.*9{1,2}.*9{1,2}|9{1,2}.*9{1,2}.*9{4}", pattern))
        return len(patterns) == 1 and looks_like_date, [] if len(patterns) == 1 else [f"日期格式不统一：{sorted(patterns)[:4]}"]
    return False, [f"日期列混合类型：{sorted(kinds)}"]


def verify_cleaning(before: str, after: str, max_date_missing: int = 20) -> dict:
    """核对清洗结果。

    旧实现按列位置取数，且用 ``"清洗" in title`` 选 sheet，会先命中「清洗规则说明」，
    导致空值被误报为 0。这里改为表头驱动，并优先选择「清洗后明细」。
    """
    wb0 = load_workbook(before, data_only=True)
    wb1 = load_workbook(after, data_only=True)
    src0 = _pick_original_sheet(wb0)
    src1 = next((ws for ws in wb1.worksheets if ws.title == src0.title), None)
    cleaned = _pick_cleaned_sheet(wb1, src0.title)
    if cleaned is None:
        return {"ok": False, "error": "缺少清洗后明细 sheet", "cleaned_sheet": None,
                "failures": ["缺少清洗后明细 sheet"]}

    rows = [list(row) for row in cleaned.iter_rows(values_only=True)]
    header_index = _header_index(rows, ("订单", "客户", "区域", "销售额", "日期"))
    header = [_norm_cell(value) for value in rows[header_index]] if rows else []
    data = [row for row in rows[header_index + 1:] if any(value not in (None, "") for value in row)]

    id_col = _find_column(header, "订单")
    customer_col = _find_column(header, "客户")
    region_col = _find_column(header, "区域")
    amount_col = _find_column(header, "销售额", "销售金额", "金额", exclude=("单价", "成本"))
    qty_col = _find_column(header, "数量")
    price_col = _find_column(header, "单价")
    date_col = _find_column(header, "日期")

    missing_columns = [name for name, col in (("订单号", id_col), ("客户名称", customer_col),
                                              ("区域", region_col), ("销售额", amount_col)) if col is None]
    nulls_by_column = {
        "客户名称": sum(1 for row in data if customer_col is not None and (customer_col >= len(row) or row[customer_col] in (None, ""))),
        "区域": sum(1 for row in data if region_col is not None and (region_col >= len(row) or row[region_col] in (None, ""))),
        "销售额": sum(1 for row in data if amount_col is not None and (amount_col >= len(row) or row[amount_col] in (None, ""))),
    }
    nulls = sum(nulls_by_column.values())
    ids = [row[id_col] for row in data if id_col is not None and id_col < len(row) and row[id_col] not in (None, "")]
    duplicate_ids = len(ids) - len(set(ids))

    date_values = [row[date_col] for row in data
                   if date_col is not None and date_col < len(row) and row[date_col] not in (None, "")]
    date_missing = len(data) - len(date_values)
    dates_ok, date_notes = _date_state(date_values)

    amount_mismatches = 0
    if qty_col is not None and price_col is not None and amount_col is not None:
        for row in data:
            if max(qty_col, price_col, amount_col) >= len(row):
                continue
            qty, price, amount = (_as_number(row[qty_col]), _as_number(row[price_col]), _as_number(row[amount_col]))
            if None in (qty, price, amount):
                continue
            if abs(qty * price - amount) > max(1.0, abs(amount) * 0.01):
                amount_mismatches += 1

    original_unchanged = bool(src1 is not None and _sheet_sig(src0) == _sheet_sig(src1))
    charts = sum(len(getattr(ws, "_charts", [])) for ws in wb1.worksheets)
    failures: list[str] = []
    if not original_unchanged:
        failures.append("原始 sheet 被修改或缺失")
    if missing_columns:
        failures.append(f"缺少必要列：{missing_columns}")
    if nulls:
        failures.append(f"关键列仍有空值 {nulls} 个：{nulls_by_column}")
    if duplicate_ids:
        failures.append(f"仍有重复订单 {duplicate_ids} 个")
    if not dates_ok:
        failures.append("日期格式未统一或无法解析")
    if date_missing > max_date_missing:
        failures.append(f"日期缺失 {date_missing} 行，超过上限 {max_date_missing}")
    if not data:
        failures.append("清洗后没有数据行")

    return {
        "ok": not failures,
        "original_unchanged": original_unchanged,
        "cleaned_sheet": cleaned.title,
        "cleaned_rows": len(data),
        "nulls": nulls,
        "nulls_by_column": nulls_by_column,
        "dates_ok": dates_ok,
        "date_missing": date_missing,
        "date_notes": date_notes,
        "duplicate_ids": duplicate_ids,
        "amount_mismatches": amount_mismatches,
        "charts": charts,
        "sheets": [ws.title for ws in wb1.worksheets],
        "failures": failures,
    }


def _docx_all_text(doc) -> str:  # noqa: ANN001
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    for section in doc.sections:
        parts.extend(p.text for p in section.header.paragraphs)
        parts.extend(p.text for p in section.footer.paragraphs)
    return "\n".join(parts)


def _docx_headings(doc) -> list[str]:  # noqa: ANN001
    headings: list[str] = []
    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = paragraph.style.name if paragraph.style is not None else ""
        if style.startswith(("Heading", "标题")) or re.match(r"^\s*(?:[一二三四五六七八九十]+[、.]|\d+(?:\.\d+)*[、.])", text):
            headings.append(re.sub(r"\s+", "", text))
    return headings


def _docx_table_stats(doc) -> tuple[int, int]:
    """返回（全部表格数，非 1×1 的内容表数）。"""
    total = len(doc.tables)
    content = 0
    for table in doc.tables:
        cells = [cell.text.strip() for row in table.rows for cell in row.cells]
        if len(cells) > 1 and any(cells):
            content += 1
    return total, content


def _docx_blank_labels(doc) -> tuple[int, list[str]]:
    """统计“标签后为空”的段落/单元格，例如「注册地址：」。

    只认短标签（不超过 40 字符、英文不超过 6 个词），避免把正文里的
    “The existing application is built on ...” 这类说明句误判成空字段。
    """
    label_only = re.compile(r"^[^：:\n]{1,40}[：:]\s*$")
    count = 0
    samples: list[str] = []
    seen: set[int] = set()

    def scan(text: str) -> None:
        nonlocal count
        for line in str(text or "").splitlines():
            line = line.strip()
            if not line or not label_only.fullmatch(line):
                continue
            ascii_words = re.findall(r"[A-Za-z]+", line)
            if len(ascii_words) > 6:
                continue
            count += 1
            if line not in samples and len(samples) < 12:
                samples.append(line[:60])

    for paragraph in doc.paragraphs:
        scan(paragraph.text)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                key = id(cell._tc)
                if key in seen:
                    continue
                seen.add(key)
                scan(cell.text)
    return count, samples


def _docx_blank_cells(doc) -> tuple[int, list[str]]:
    """按表格行统计“标签后空单元格”，与 KYC 验收口径一致。"""
    count = 0
    samples: list[str] = []
    for table in doc.tables:
        for row in table.rows:
            unique = []
            for cell in row.cells:
                if not any(cell._tc is item._tc for item in unique):
                    unique.append(cell)
            seen_label = False
            for index, cell in enumerate(unique):
                text = cell.text.strip()
                if text:
                    seen_label = True
                elif seen_label and index > 0:
                    count += 1
                    if len(samples) < 12:
                        samples.append(unique[index - 1].text.strip()[:40] or "(空标签)")
    return count, samples


def _find_notes_file(output: Path, keyword: str = "", extra_root: str = "") -> str | None:
    """在产物同目录找说明文件；产物是临时副本时，再到工作区根目录找。"""
    dirs = [output.parent]
    if extra_root and Path(extra_root) not in dirs:
        dirs.append(Path(extra_root))
    for directory in dirs:
        candidates = sorted(directory.glob("*.md"))
        if keyword:
            candidates = [path for path in candidates if keyword in path.name]
        for candidate in candidates:
            if "说明" in candidate.name:
                return str(candidate)
    return None


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").replace("（", "(").replace("）", ")")
                  .replace("：", ":").replace("，", ",").replace("；", ";"))


def _docx_style_headings(doc) -> list[str]:  # noqa: ANN001
    return [p.text.strip() for p in doc.paragraphs
            if p.text.strip() and p.style is not None and p.style.name.startswith(("Heading", "标题"))]


def _docx_static_texts(tpl) -> list[str]:  # noqa: ANN001
    return [p.text.strip() for p in tpl.paragraphs
            if p.text.strip() and "【" not in p.text and not p.style.name.startswith(("Heading", "标题"))]


def _docx_body_cjk(doc, tpl) -> int:  # noqa: ANN001
    static = {_norm_text(s) for s in _docx_static_texts(tpl)}
    headings = {_norm_text(h) for h in _docx_style_headings(tpl)}
    total = 0
    for p in doc.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        key = _norm_text(text)
        if key in static or key in headings:
            continue
        total += len(re.findall(r"[\u4e00-\u9fff]", text))
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                total += len(re.findall(r"[\u4e00-\u9fff]", cell.text))
    return total


def verify_docx(template: str = "", output: str = "", *, min_content_ratio: float = 0.7,
                min_heading_coverage: float = 0.8, max_blanks: int = 4,
                max_blank_cells: int = -1, max_placeholders: int = 0,
                require_notes: bool = False, notes_keyword: str = "",
                require_pending: bool = False, notes_root: str = "",
                min_static_ratio: float = 0.0, max_extra_headings: int = -1,
                min_citations: int = -1, max_bare_pending_ratio: float = -1.0,
                min_body_cjk: int = -1, min_notes_cjk: int = -1,
                notes_required: tuple[str, ...] = (), min_notes_citations: int = -1,
                max_vague_refs: int = -1, max_pending: int = -1) -> dict:
    """docx 产物的交付前验收：结构、空白、占位符、说明文件、审计底稿质量项。"""
    from docx import Document

    out_path = Path(output)
    if not out_path.is_file():
        return {"ok": False, "error": f"产物不存在：{output}", "failures": ["产物不存在"]}
    doc = Document(str(out_path))
    text = _docx_all_text(doc)
    total_tables, content_tables = _docx_table_stats(doc)
    blank_count, blank_samples = _docx_blank_labels(doc)
    blank_cell_count, blank_cell_samples = _docx_blank_cells(doc)
    # 方括号里如果是页码引用（[年报P12]、[第12页]），属于来源标注而不是未填占位符；
    # 只把不含页码特征的方括号/全角括号当作占位符。
    citation_in_bracket = re.compile(r"(?:[Pp]\.?\s*\d{1,4}|第\s*\d{1,4}\s*页)")
    placeholders = sorted({
        match.group(0)
        for match in re.finditer(r"\[[^\[\]\n]{1,120}\](?!\()|【[^【】\n]{1,120}】", text)
        if not citation_in_bracket.search(match.group(0))
    })
    pending = text.count("待补充")
    notes_file = _find_notes_file(out_path, notes_keyword, notes_root)

    template_total = template_content = 0
    heading_coverage = 1.0
    static_ratio = 1.0
    extra_headings = 0
    body_cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    if template and Path(template).is_file():
        tpl = Document(str(template))
        template_total, template_content = _docx_table_stats(tpl)
        tpl_headings = _docx_headings(tpl)
        if tpl_headings:
            out_text = re.sub(r"\s+", "", text)
            heading_coverage = sum(1 for heading in tpl_headings if heading in out_text) / len(tpl_headings)

        # 模板静态段落保留率：审计模板的说明文字/标签被删除会显著降低该值
        tpl_static_norm = [_norm_text(s) for s in _docx_static_texts(tpl) if len(_norm_text(s)) >= 8]
        if tpl_static_norm:
            out_norm = _norm_text(text)
            found = sum(1 for s in tpl_static_norm if s in out_norm)
            static_ratio = found / len(tpl_static_norm)

        # 额外标题：正文段落被错误套用 Heading 样式会显著增加该值
        tpl_heading_norm = [_norm_text(h) for h in _docx_style_headings(tpl)]
        for heading in _docx_style_headings(doc):
            hn = _norm_text(heading)
            if any(hn in tn or (len(tn) >= 8 and tn in hn) for tn in tpl_heading_norm):
                continue
            extra_headings += 1

        body_cjk = _docx_body_cjk(doc, tpl)
    content_ratio = (content_tables / template_content) if template_content else 1.0

    citations = len(re.findall(r"第\s*\d+(?:\s*[-–~至]\s*\d+)?\s*页|[pP]\.?\s*\d+|頁\s*\d+", text))
    pending_positions = [m.start() for m in re.finditer(r"待补充", text)]
    reason_words = ("天罡", "未返回", "未披露", "未获取", "未提供", "计划", "系统", "暂未", "不适用",
                    "无法", "上线", "附注", "财报", "年报", "季报", "不可用", "需")
    pending_reasoned = sum(1 for pos in pending_positions
                           if any(w in text[max(0, pos - 40):pos + 60] for w in reason_words))
    bare_pending_ratio = (1 - pending_reasoned / len(pending_positions)) if pending_positions else 0.0

    notes_cjk = 0
    notes_citations = 0
    notes_missing: list[str] = []
    vague_refs = len(re.findall(r"已在上文填写|见上文填写|同上|参见上文|详见上文", text))
    if notes_file:
        try:
            notes_text = Path(notes_file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            notes_text = ""
        notes_cjk = len(re.findall(r"[\u4e00-\u9fff]", notes_text))
        notes_citations = len(re.findall(r"第\s*\d+(?:\s*[-–~至]\s*\d+)?\s*页|[pP]\.?\s*\d+|頁\s*\d+", notes_text))
        notes_missing = [word for word in notes_required if word not in notes_text]

    failures: list[str] = []
    if content_ratio < min_content_ratio:
        failures.append(f"内容表保留率 {content_ratio:.0%}，低于 {min_content_ratio:.0%}（模板 {template_content}，产物 {content_tables}）")
    if heading_coverage < min_heading_coverage:
        failures.append(f"标题覆盖率 {heading_coverage:.0%}，低于 {min_heading_coverage:.0%}")
    if blank_count > max_blanks:
        failures.append(f"标签后空白 {blank_count} 处，超过上限 {max_blanks}：{blank_samples[:6]}")
    if max_blank_cells >= 0 and blank_cell_count > max_blank_cells:
        failures.append(f"表格空单元格 {blank_cell_count} 处，超过上限 {max_blank_cells}：{blank_cell_samples[:6]}")
    if len(placeholders) > max_placeholders:
        failures.append(f"仍有 {len(placeholders)} 个方括号占位符：{placeholders[:8]}")
    if require_pending and pending == 0:
        failures.append("没有发现「待补充」标注")
    if require_notes and not notes_file:
        failures.append("缺少填充说明 .md")
    if min_static_ratio > 0 and static_ratio < min_static_ratio:
        failures.append(f"模板静态段落保留率 {static_ratio:.0%}，低于 {min_static_ratio:.0%}（可能删除/合并了模板说明或标签）")
    if max_extra_headings >= 0 and extra_headings > max_extra_headings:
        failures.append(f"额外标题 {extra_headings} 个，超过上限 {max_extra_headings}（正文可能被误设为标题样式）")
    if min_citations >= 0 and citations < min_citations:
        failures.append(f"页码/来源引用仅 {citations} 处，低于 {min_citations} 处")
    if max_bare_pending_ratio >= 0 and bare_pending_ratio > max_bare_pending_ratio:
        failures.append(f"无原因“待补充”占比 {bare_pending_ratio:.0%}，超过上限 {max_bare_pending_ratio:.0%}（请补充原因）")
    if min_body_cjk >= 0 and body_cjk < min_body_cjk:
        failures.append(f"正文汉字数 {body_cjk}，低于 {min_body_cjk}（内容过少）")
    if max_vague_refs >= 0 and vague_refs > max_vague_refs:
        failures.append(f"存在 {vague_refs} 处“已在上文填写/见上文/同上”等模糊引用，必须写实际内容")
    if max_pending >= 0 and pending > max_pending:
        failures.append(f"“待补充”仍有 {pending} 处，超过上限 {max_pending}（需用年报/季报/联网结果补齐）")
    if notes_file and min_notes_cjk >= 0 and notes_cjk < min_notes_cjk:
        failures.append(f"填写说明汉字数 {notes_cjk}，低于 {min_notes_cjk}（说明过简）")
    if notes_file and notes_missing:
        failures.append(f"填写说明缺少部分：{notes_missing}")
    if notes_file and min_notes_citations >= 0 and notes_citations < min_notes_citations:
        failures.append(f"填写说明页码/来源引用仅 {notes_citations} 处，低于 {min_notes_citations} 处")

    return {
        "ok": not failures,
        "file": str(out_path),
        "template": str(template) if template else "",
        "tables": total_tables,
        "content_tables": content_tables,
        "template_tables": template_total,
        "template_content_tables": template_content,
        "content_table_ratio": round(content_ratio, 3),
        "heading_coverage": round(heading_coverage, 3),
        "blank_labels": blank_count,
        "blank_samples": blank_samples,
        "blank_cells": blank_cell_count,
        "blank_cell_samples": blank_cell_samples,
        "placeholders": placeholders,
        "pending": pending,
        "notes_file": notes_file,
        "static_ratio": round(static_ratio, 3),
        "extra_headings": extra_headings,
        "citations": citations,
        "bare_pending_ratio": round(bare_pending_ratio, 3),
        "body_cjk": body_cjk,
        "notes_cjk": notes_cjk,
        "notes_citations": notes_citations,
        "notes_missing": notes_missing,
        "vague_refs": vague_refs,
        "failures": failures,
    }


def _pptx_fonts(path: str | Path) -> set[str]:
    import zipfile

    fonts: set[str] = set()
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.startswith("ppt/") or not name.endswith(".xml"):
                continue
            data = archive.read(name).decode("utf-8", errors="ignore")
            fonts.update(re.findall(r'typeface="([^"]+)"', data))
    return {font for font in fonts if font}


def _pptx_structure(prs) -> dict:  # noqa: ANN001
    masters = []
    for master in prs.slide_masters:
        masters.append({
            "shapes": len(master.shapes),
            "layouts": sorted(layout.name for layout in master.slide_layouts),
        })
    return {"masters": masters}


def verify_pptx(template: str = "", output: str = "", *, min_slides: int = 1,
                min_chart_pages: int = 0, max_notes_cjk: int = 50,
                max_blank_placeholders: int = 0, max_new_fonts: int = 0) -> dict:
    """pptx 产物的交付前验收：页数、图表页、备注、字体、母版与页面尺寸。"""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

    def shapes(shapes_):  # noqa: ANN001, ANN202
        for shape in shapes_:
            yield shape
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shapes(shape.shapes)

    out_path = Path(output)
    if not out_path.is_file():
        return {"ok": False, "error": f"产物不存在：{output}", "failures": ["产物不存在"]}
    prs = Presentation(str(out_path))
    ignored = {PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.HEADER, PP_PLACEHOLDER.SLIDE_NUMBER}
    chart_pages = 0
    notes_missing: list[int] = []
    notes_overlong: list[int] = []
    blank_placeholders = 0
    for index, slide in enumerate(prs.slides, start=1):
        has_visual = False
        for shape in shapes(slide.shapes):
            if getattr(shape, "has_chart", False) or shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                has_visual = True
            if shape.has_text_frame and not shape.text_frame.text.strip() and shape.is_placeholder \
                    and shape.placeholder_format.type not in ignored:
                blank_placeholders += 1
        if has_visual:
            chart_pages += 1
        note = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        cjk = len(re.findall(r"[\u4e00-\u9fff]", note or ""))
        if not (note or "").strip():
            notes_missing.append(index)
        elif cjk > max_notes_cjk:
            notes_overlong.append(index)

    template_fonts: set[str] = set()
    template_structure = None
    template_size = None
    if template and Path(template).is_file():
        tpl = Presentation(str(template))
        template_fonts = _pptx_fonts(template)
        template_structure = _pptx_structure(tpl)
        template_size = (tpl.slide_width, tpl.slide_height)
    new_fonts = sorted(_pptx_fonts(out_path) - template_fonts) if template_fonts else []
    size_equal = template_size is None or template_size == (prs.slide_width, prs.slide_height)
    structure_equal = template_structure is None or template_structure == _pptx_structure(prs)

    failures: list[str] = []
    if len(prs.slides) < min_slides:
        failures.append(f"页数 {len(prs.slides)}，少于 {min_slides}")
    if chart_pages < min_chart_pages:
        failures.append(f"图表页 {chart_pages}，少于 {min_chart_pages}")
    if notes_missing:
        failures.append(f"缺少备注的页：{notes_missing[:10]}")
    if notes_overlong:
        failures.append(f"备注超过 {max_notes_cjk} 字的页：{notes_overlong[:10]}")
    if blank_placeholders > max_blank_placeholders:
        failures.append(f"空白占位符 {blank_placeholders} 个")
    if len(new_fonts) > max_new_fonts:
        failures.append(f"新增字体：{new_fonts}")
    if not size_equal:
        failures.append("页面尺寸与模板不一致")
    if not structure_equal:
        failures.append("母版/版式结构与模板不一致")

    return {
        "ok": not failures,
        "file": str(out_path),
        "slides": len(prs.slides),
        "chart_pages": chart_pages,
        "notes_missing": notes_missing,
        "notes_overlong": notes_overlong,
        "blank_placeholders": blank_placeholders,
        "new_fonts": new_fonts,
        "size_equal": size_equal,
        "structure_equal": structure_equal,
        "failures": failures,
    }


def snapshot_folder(root: str) -> dict[str, str]:
    base = Path(root)
    return {
        str(p.relative_to(base)).replace("\\", "/"): hash_file(p)
        for p in base.rglob("*")
        if p.is_file()
    }


def verify_folder(before: dict[str, str], root: str) -> dict:
    after = snapshot_folder(root)
    before_hashes = set(before.values())
    after_hashes = set(after.values())
    missing = [name for name, h in before.items() if h not in after_hashes]
    return {
        "ok": not missing,
        "files_before": len(before),
        "files_after": len(after),
        "missing": missing,
        "added": max(0, len(after) - len(before)),
    }


def verify_budget(xlsx_path: str, docx_path: str) -> dict:
    wb = load_workbook(xlsx_path, data_only=True)
    sheets = [ws.title for ws in wb.worksheets]
    charts = sum(len(getattr(ws, "_charts", [])) for ws in wb.worksheets)
    rows = 0
    if "偏差明细" in sheets:
        rows = wb["偏差明细"].max_row - 1
    from docx import Document

    doc = Document(docx_path)
    text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    return {
        "ok": rows > 0 and len(doc.paragraphs) >= 3,
        "sheets": sheets,
        "variance_rows": rows,
        "charts": charts,
        "docx_paragraphs": len([p for p in doc.paragraphs if p.text.strip()]),
        "docx_chars": len(text),
    }


# ---------------------------------------------------------------- 素材生成

def make_dirty_sales(path: str, rows: int = 500, seed: int = 7) -> dict:
    rng = random.Random(seed)
    wb = Workbook()
    ws = wb.active
    ws.title = "销售明细"
    ws.merge_cells("A1:F1")
    ws["A1"] = "2026 年销售明细（原始，请勿修改）"
    ws.append(["订单ID", "日期", "客户", "区域", "金额", "数量"])
    regions = ["华东", "华南", "华北", "西南", "东北"]
    customers = [f"客户{i:03d}" for i in range(1, 61)]
    formats = ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]
    start = datetime(2026, 1, 1)
    last = None
    for i in range(1, rows + 1):
        d = start + timedelta(days=(i * 7) % 180)
        rec = [
            f"SO{i:05d}",
            d if i % 5 == 0 else d.strftime(formats[i % 3]),
            rng.choice(customers),
            rng.choice(regions),
            rng.randint(100, 9000) if i % 37 else None,
            rng.randint(1, 30) if i % 53 else None,
        ]
        if i % 23 == 0 and last:
            rec = list(last)
        ws.append(rec)
        last = rec
    wb.save(path)
    return {"path": path, "rows": rows}


def make_budget(path: str, seed: int = 11) -> dict:
    rng = random.Random(seed)
    wb = Workbook()
    ws = wb.active
    ws.title = "预算执行"
    ws.append(["月份", "部门", "科目", "预算", "实际"])
    depts = ["咨询", "审计", "税务", "风控", "IT", "市场"]
    items = ["人力", "差旅", "外包", "软件"]
    for m in range(1, 13):
        for dept in depts:
            budget = rng.randint(50000, 200000)
            actual = int(budget * rng.uniform(0.65, 1.45))
            ws.append([f"2026-{m:02d}", dept, rng.choice(items), budget, actual])
    wb.save(path)
    return {"path": path, "rows": 72}


def make_messy_folder(folder: str, count: int = 20, seed: int = 3) -> dict:
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    samples = [
        ("IMG 001.jpg", b"fake-jpg"),
        ("照片 2.PNG", b"fake-png"),
        ("会议记录 final.docx", b"fake-docx"),
        ("scan_0312.pdf", b"fake-pdf"),
        ("data 2026-03.csv", "客户,金额\nA,1\n".encode()),
        ("预算表(旧).xlsx", b"fake-xlsx"),
        ("微信图片_20260301.jpg", b"fake-jpg2"),
        ("Q1 汇报 DELL.docx", b"fake-docx2"),
        ("未命名文档.docx", b"fake-docx3"),
        ("合同 扫描件.pdf", b"fake-pdf2"),
        ("销售明细 backup.csv", "a,b\n1,2\n".encode()),
        ("tmp001.xlsx", b"fake-xlsx2"),
        ("IMG_9999.jpeg", b"fake-jpg3"),
        ("客户名单 0315.xlsx", b"fake-xlsx3"),
        ("纪要.txt", b"notes"),
        ("logo final.png", b"fake-png2"),
        ("报表 202602.xlsx", b"fake-xlsx4"),
        ("readme.md", b"# readme"),
        ("archive.zip", b"fake-zip"),
        ("录音转写.txt", "会议内容".encode()),
    ]
    for i in range(count):
        name, body = samples[i % len(samples)]
        stem, ext = name.rsplit(".", 1) if "." in name else (name, "")
        name = f"{stem}_{seed}_{i}.{ext}" if ext else f"{stem}_{seed}_{i}"
        (root / name).write_bytes(body)
    return {"folder": str(root), "files": count}


def resolve(root: str, p: str) -> str:
    q = Path(p)
    return str(q if q.is_absolute() else Path(root) / q)


def _safe(name: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fa5-]+", "_", name).strip("_")
