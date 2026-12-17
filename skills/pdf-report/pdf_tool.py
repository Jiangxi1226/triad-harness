"""PDF 工具箱：读取检索、表格抽取、OCR、表单、页面操作、水印、脱敏、加密、格式转换与交付校验。

给 Agent 的用法见同目录 SKILL.md。只读写工作区里的文件。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import pymupdf
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as U

# 常见敏感信息的默认扫描规则
SENSITIVE_PATTERNS = {
    "身份证号": r"(?<!\d)\d{17}[\dXx](?!\d)",
    "手机号": r"(?<!\d)1[3-9]\d{9}(?!\d)",
    "银行卡号": r"(?<!\d)\d{16,19}(?!\d)",
    "邮箱": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
}


# ---------------------------------------------------------------- 通用

def _parse_pages(spec: str | None, total: int) -> list[int]:
    """支持 all、1-5、1,3,7-9；返回 1-based 页号。"""
    if not spec or spec.lower() == "all":
        return list(range(1, total + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            pages.update(range(int(start), int(end) + 1))
        else:
            pages.add(int(part))
    return sorted(p for p in pages if 1 <= p <= total)


def _parse_order(spec: str, total: int) -> list[int]:
    """按给定顺序展开页号（保留顺序与重复检查）。"""
    order: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            step = 1 if int(end) >= int(start) else -1
            order.extend(range(int(start), int(end) + step, step))
        else:
            order.append(int(part))
    invalid = [p for p in order if not 1 <= p <= total]
    if invalid:
        raise RuntimeError(f"页号越界：{invalid}（共 {total} 页）")
    if len(set(order)) != len(order):
        raise RuntimeError("order 里不能包含重复页号")
    return order


def _snippet(text: str, start: int, end: int, width: int = 80) -> str:
    left = max(0, start - width)
    right = min(len(text), end + width)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def _clean_cell(value) -> str:  # noqa: ANN001
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _hex_color(value: str) -> tuple[float, float, float]:
    raw = str(value or "").lstrip("#")
    if len(raw) != 6:
        raise RuntimeError("颜色必须是 6 位十六进制，例如 666666")
    return tuple(int(raw[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _open_doc(path: Path, password: str | None = None):  # noqa: ANN202
    doc = pymupdf.open(str(path))
    if doc.is_encrypted and doc.authenticate(password or "") <= 0:
        doc.close()
        raise RuntimeError("PDF 已加密：请提供正确的 --password")
    return doc


def _open_reader(path: Path, password: str | None = None) -> PdfReader:
    reader = PdfReader(str(path))
    if reader.is_encrypted and not reader.decrypt(password or ""):
        raise RuntimeError("PDF 已加密：请提供正确的 --password")
    return reader


def _ensure_output(source: Path, output: Path) -> None:
    if source.resolve() == output.resolve():
        raise RuntimeError("输出文件不能覆盖原文件，请换一个 --out 路径")


def _save_doc(doc, output: Path, **kwargs) -> None:  # noqa: ANN001
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output), garbage=4, deflate=True, clean=True, **kwargs)


def _page_tables(page) -> list[list[list[str]]]:  # noqa: ANN001
    """优先用 PyMuPDF 的表格识别（对年报这类有线表更准），失败返回空。"""
    try:
        found = page.find_tables()
        return [[[_clean_cell(cell) for cell in row] for row in table.extract()] for table in found.tables]
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------- 读取与检索

def inspect_pdf(path: Path, *, table_pages: int, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    pages = []
    blank = []
    for index, page in enumerate(doc):
        text = page.get_text("text")
        chars = len(re.sub(r"\s", "", text))
        pages.append(
            {
                "page": index + 1,
                "chars": chars,
                "width": round(page.rect.width, 1),
                "height": round(page.rect.height, 1),
                "images": len(page.get_images(full=True)),
                "links": len(page.get_links()),
                "rotation": page.rotation,
            }
        )
        if chars < 10:
            blank.append(index + 1)
    tables = []
    if table_pages > 0:
        for index in range(min(table_pages, len(pages))):
            found = _page_tables(doc[index])
            if found:
                tables.append({"page": index + 1, "tables": len(found)})
    text_chars = sum(p["chars"] for p in pages)
    result = {
        "path": str(path),
        "pages": len(pages),
        "text_chars": text_chars,
        "links": sum(p["links"] for p in pages),
        "blank_pages": blank,
        "page_size": [pages[0]["width"], pages[0]["height"]] if pages else None,
        "metadata": {k: v for k, v in doc.metadata.items() if v},
        "encrypted": doc.is_encrypted,
        "page_details": pages,
        "tables": tables,
    }
    doc.close()
    return result


def extract_pdf(path: Path, out: Path, *, pages: str | None, tables: bool, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    rows = []
    table_rows = []
    for number in selected:
        page = doc[number - 1]
        rows.append({"page": number, "text": page.get_text("text")})
        if tables:
            for table_index, table in enumerate(_page_tables(page)):
                table_rows.append({"page": number, "table": table_index + 1, "rows": table})
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".json":
        payload = {"source": str(path), "pages": rows, "tables": table_rows}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        chunks = [f"# {path.name}\n"]
        for row in rows:
            chunks.append(f"\n## 第 {row['page']} 页\n\n{row['text'].strip()}\n")
        if table_rows:
            chunks.append("\n## 表格\n")
            for item in table_rows:
                if "error" in item:
                    chunks.append(f"\n[表格提取失败] {item['error']}\n")
                    continue
                chunks.append(f"\n### 第 {item['page']} 页 · 表 {item['table']}\n")
                for line in item["rows"]:
                    chunks.append("| " + " | ".join(str(c or "").replace("|", "\\|") for c in line) + " |\n")
        out.write_text("".join(chunks), encoding="utf-8")
    doc.close()
    return {"output": str(out), "pages": len(selected), "table_count": len(table_rows)}


def search_pdf(path: Path, query: str, *, regex: bool, max_hits: int, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    pattern = re.compile(query if regex else re.escape(query), re.IGNORECASE)
    hits = []
    for index, page in enumerate(doc):
        text = page.get_text("text")
        for match in pattern.finditer(text):
            hits.append({"page": index + 1, "match": match.group(0), "snippet": _snippet(text, match.start(), match.end())})
            if len(hits) >= max_hits:
                break
        if len(hits) >= max_hits:
            break
    doc.close()
    return {"query": query, "hits": hits, "count": len(hits)}


METRIC_TERMS = {
    "营业收入": ("营业收入", "營業收入", "营业总收入", "營業總收入", "收入"),
    "归母净利润": (
        "归属于母公司股东的净利润", "歸屬於母公司股東的淨利潤", "归母净利润", "歸母淨利潤",
        "股东应占溢利", "股東應佔溢利", "股东应占亏损", "股東應佔虧損",
    ),
    "总资产": ("资产总计", "資產總計", "资产总额", "資產總額", "总资产", "總資產"),
    "归母净资产": (
        "归属于上市公司股东的净资产", "歸屬於上市公司股東的淨資產",
        "归属于母公司股东的净资产", "歸屬於母公司股東的淨資產", "归母净资产", "歸母淨資產",
        "归属于上市公司股东权益", "歸屬於上市公司股東權益",
        "归属于母公司股东权益", "歸屬於母公司股東權益",
    ),
    "经营现金流": (
        "经营活动产生的现金流量净额", "經營活動產生的現金流量淨額", "经营活动现金流量净额",
        "經營活動現金流量淨額", "经营现金流", "經營現金流",
    ),
    "净资产收益率": ("加权平均净资产收益率", "加權平均淨資產收益率", "净资产收益率", "淨資產收益率", "ROE"),
    "净负债比率": ("净负债比率", "淨負債比率", "资产负债率", "資產負債率"),
}

_NUMBER_RE = re.compile(
    r"-?\d[\d,]*(?:\.\d+)?\s*"
    r"(?:亿元|亿港元|億港元|億元|百万港元|百萬港元|百万元|百萬元|百万|百萬|"
    r"万元|萬港元|萬元|万港元|千港元|亿|億|万|萬|千|元|港元|%)?"
)


def metrics_pdf(path: Path, *, max_per_metric: int = 3, password: str | None = None) -> dict:
    """按通用财务指标同义词检索年报/季报，返回页码、上下文与候选数字。

    只做检索，不给结论：Agent 仍需按上下文选择正确期间与口径，并核对页码。
    """
    doc = _open_doc(path, password)
    pages = [page.get_text("text") for page in doc]
    doc.close()
    result: dict[str, dict] = {}
    for name, terms in METRIC_TERMS.items():
        hits = []
        for term in terms:
            pattern = re.compile(re.escape(term), re.IGNORECASE)
            for index, text in enumerate(pages):
                for match in pattern.finditer(text):
                    snippet = _snippet(text, match.start(), match.end(), width=120)
                    numbers = list(dict.fromkeys(
                        item.group(0).strip() for item in _NUMBER_RE.finditer(snippet)
                        if re.search(r"\d", item.group(0))
                    ))[:6]
                    hits.append({
                        "page": index + 1,
                        "term": term,
                        "snippet": snippet,
                        "numbers": numbers,
                    })
                    if len(hits) >= max_per_metric:
                        break
                if len(hits) >= max_per_metric:
                    break
            if len(hits) >= max_per_metric:
                break
        result[name] = {"terms": list(terms), "hits": hits}
    return {
        "source": str(path),
        "found": sum(1 for item in result.values() if item["hits"]),
        "metrics": result,
    }


def links_pdf(path: Path, *, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    kinds = {1: "goto", 2: "uri", 3: "launch", 4: "named", 5: "gotor"}
    links = []
    for index, page in enumerate(doc):
        for link in page.get_links():
            links.append({
                "page": index + 1,
                "kind": kinds.get(int(link.get("kind", 0)), str(link.get("kind"))),
                "uri": link.get("uri"),
                "target_page": (link.get("page") + 1) if link.get("page") is not None else None,
            })
    doc.close()
    return {"links": links, "count": len(links)}


def extract_tables(path: Path, out: Path, *, pages: str | None, password: str | None = None) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    records = []
    fallback_pages = []
    for number in selected:
        found = _page_tables(doc[number - 1])
        if not found:
            fallback_pages.append(number)
            continue
        for table_index, table in enumerate(found):
            for row_index, row in enumerate(table):
                records.append([number, table_index + 1, row_index + 1] + row)
    if fallback_pages:
        try:
            import pdfplumber

            with pdfplumber.open(str(path), password=password or "") as pdf:
                for number in fallback_pages:
                    for table_index, table in enumerate(pdf.pages[number - 1].extract_tables() or []):
                        for row_index, row in enumerate(table):
                            records.append([number, table_index + 1, row_index + 1] + [_clean_cell(c) for c in row])
        except Exception:  # noqa: BLE001
            pass
    doc.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    max_cols = max((len(r) - 3 for r in records), default=0)
    if out.suffix.lower() == ".csv":
        import csv

        with out.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["页码", "表序号", "行号"] + [f"列{i + 1}" for i in range(max_cols)])
            writer.writerows(records)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "表格"
        headers = ["页码", "表序号", "行号"] + [f"列{i + 1}" for i in range(max_cols)]
        ws.append(headers)
        for cell in ws[1]:
            cell.fill = PatternFill("solid", fgColor="1F4E79")
            cell.font = Font(name="微软雅黑", bold=True, color="FFFFFF")
            cell.alignment = Alignment(horizontal="center")
        for record in records:
            ws.append(record + [""] * (len(headers) - len(record)))
        ws.freeze_panes = "A2"
        for column in ws.columns:
            width = max((len(str(c.value)) for c in column if c.value is not None), default=0)
            ws.column_dimensions[get_column_letter(column[0].column)].width = min(max(width + 2, 8), 40)
        wb.save(out)
    return {"output": str(out), "rows": len(records), "fallback_pages": fallback_pages}


# ---------------------------------------------------------------- OCR

def _ocr_engine(engine: str, lang: str):  # noqa: ANN202
    """返回 (名称, 识别函数)；优先 RapidOCR（随项目安装、中英文可用）。"""
    if engine in ("auto", "rapidocr"):
        try:
            from rapidocr_onnxruntime import RapidOCR

            ocr = RapidOCR()

            def _rapid(png: bytes) -> str:
                result, _ = ocr(png)
                items = []
                for box, text, _score in (result or []):
                    ys = [float(point[1]) for point in box]
                    xs = [float(point[0]) for point in box]
                    items.append((min(ys), min(xs), str(text)))
                items.sort(key=lambda item: item[0])
                lines: list[list[tuple[float, float, str]]] = []
                for item in items:
                    if lines and abs(item[0] - lines[-1][0][0]) < 12:
                        lines[-1].append(item)
                    else:
                        lines.append([item])
                return "\n".join("".join(part[2] for part in sorted(line, key=lambda p: p[1])) for line in lines)

            return "rapidocr", _rapid
        except Exception:  # noqa: BLE001
            if engine == "rapidocr":
                raise
    if engine in ("auto", "tesseract"):
        if not shutil.which("tesseract"):
            raise RuntimeError("没有可用的 OCR 引擎：请安装 rapidocr_onnxruntime（推荐）或 tesseract")
        import io

        import pytesseract
        from PIL import Image

        def _tess(png: bytes) -> str:
            return pytesseract.image_to_string(Image.open(io.BytesIO(png)), lang=lang)

        return "tesseract", _tess
    raise RuntimeError(f"未知 OCR 引擎：{engine}")


def ocr_pdf(path: Path, out: Path, *, pages: str | None, dpi: int, lang: str, engine: str,
            password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    engine_name, recognize = _ocr_engine(engine, lang)
    rows = []
    for number in selected:
        pix = doc[number - 1].get_pixmap(dpi=dpi, alpha=False)
        text = recognize(pix.tobytes("png"))
        rows.append({"page": number, "text": text})
    doc.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".json":
        out.write_text(json.dumps({"source": str(path), "engine": engine_name, "pages": rows}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    else:
        chunks = [f"# {path.name}（OCR）\n"]
        for row in rows:
            chunks.append(f"\n## 第 {row['page']} 页\n\n{row['text'].strip()}\n")
        out.write_text("".join(chunks), encoding="utf-8")
    chars = sum(len(re.sub(r"\s", "", row["text"])) for row in rows)
    empty = [row["page"] for row in rows if len(re.sub(r"\s", "", row["text"])) < 2]
    return {"output": str(out), "engine": engine_name, "pages": len(selected), "chars": chars, "empty_pages": empty}


# ---------------------------------------------------------------- 表单

_FORM_TYPES = {"/Tx": "text", "/Btn": "button", "/Ch": "choice", "/Sig": "signature"}


def _form_states(field: dict) -> list[str]:
    states = field.get("_States_") or []
    return [str(item) for item in states]


def forms_list(path: Path, *, password: str | None = None) -> dict:
    reader = _open_reader(path, password)
    fields = reader.get_fields() or {}
    items = []
    for name, field in fields.items():
        flags = field.get("/Ff")
        flag_value = int(flags) if isinstance(flags, int) else 0
        item = {
            "name": str(name),
            "type": _FORM_TYPES.get(str(field.get("/FT") or ""), str(field.get("/FT") or "unknown")),
            "value": str(field.get("/V") or ""),
            "states": _form_states(field),
            "read_only": bool(flag_value & 1),
            "required": bool(flag_value & 2),
        }
        items.append(item)
    return {"file": str(path), "count": len(items), "fields": items}


def forms_fill(path: Path, out: Path, data: dict, *, password: str | None = None, flatten: bool = False) -> dict:
    _ensure_output(path, out)
    reader = _open_reader(path, password)
    fields = reader.get_fields() or {}
    if not fields:
        raise RuntimeError("该 PDF 不含可填写表单")
    normalized: dict[str, str] = {}
    for key, value in data.items():
        states = _form_states(fields.get(key) or {})
        if isinstance(value, bool):
            normalized[key] = (states[0] if value and states else "Yes") if value else "Off"
        elif isinstance(value, (list, tuple)):
            normalized[key] = [str(item) for item in value]  # type: ignore[assignment]
        else:
            normalized[key] = str(value)
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    # pypdf 的 writer.pages 是 _VirtualList，update_page_form_field_values 只认真正的 list
    writer.update_page_form_field_values(list(writer.pages), normalized, auto_regenerate=True, flatten=flatten)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    unknown = sorted(set(normalized) - set(str(name) for name in fields))
    return {"output": str(out), "filled": sorted(normalized), "unknown_fields": unknown, "flatten": flatten}


# ---------------------------------------------------------------- 安全

_PERMISSIONS = (
    ("print", "打印", U.PRINT | U.PRINT_TO_REPRESENTATION),
    ("copy", "复制/提取文字", U.EXTRACT | U.EXTRACT_TEXT_AND_GRAPHICS),
    ("modify", "修改内容", U.MODIFY),
    ("annotate", "批注/填表", U.ADD_OR_MODIFY | U.FILL_FORM_FIELDS | U.ASSEMBLE_DOC),
)


def security_info(path: Path, *, password: str | None = None) -> dict:
    reader = PdfReader(str(path))
    info: dict = {"file": str(path), "encrypted": reader.is_encrypted, "opened": True, "permissions": {}}
    if reader.is_encrypted:
        info["opened"] = bool(reader.decrypt(password or ""))
    if not reader.is_encrypted:
        # 未加密的 PDF 没有权限限制
        info["permissions"] = {key: True for key, _, _ in _PERMISSIONS}
    elif info["opened"]:
        permissions = reader.user_access_permissions
        info["permissions"] = {key: bool(permissions & flag) for key, _, flag in _PERMISSIONS}
    info["metadata"] = {k: str(v) for k, v in (reader.metadata or {}).items() if v}
    return info


def security_decrypt(path: Path, out: Path, *, password: str | None = None) -> dict:
    _ensure_output(path, out)
    reader = _open_reader(path, password)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return {"output": str(out), "pages": len(writer.pages), "was_encrypted": reader.is_encrypted}


def security_encrypt(path: Path, out: Path, *, user_password: str, owner_password: str | None,
                     algorithm: str, allow: str, password: str | None = None) -> dict:
    _ensure_output(path, out)
    if not user_password:
        raise RuntimeError("必须提供 --user-password")
    allowed = {item.strip().lower() for item in allow.split(",") if item.strip()}
    flags = 0
    for key, _, flag in _PERMISSIONS:
        if key in allowed:
            flags |= flag
    reader = _open_reader(path, password)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(user_password, owner_password or user_password, algorithm=algorithm, permissions_flag=flags)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return {"output": str(out), "algorithm": algorithm, "allowed": sorted(allowed), "pages": len(writer.pages)}


def security_scan(path: Path, *, patterns: list[str] | None = None, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    compiled = {name: re.compile(regex) for name, regex in SENSITIVE_PATTERNS.items()}
    for index, raw in enumerate(patterns or [], start=1):
        compiled[f"自定义{index}"] = re.compile(raw)
    hits = []
    summary: dict[str, int] = {}
    for page_index, page in enumerate(doc):
        text = page.get_text("text")
        for name, regex in compiled.items():
            for match in regex.finditer(text):
                value = match.group(0)
                masked = value[:3] + "****" + value[-2:] if len(value) > 6 else "****"
                summary[name] = summary.get(name, 0) + 1
                hits.append({"page": page_index + 1, "type": name, "value_masked": masked,
                             "snippet": _snippet(text, match.start(), match.end(), 30)})
    doc.close()
    return {"file": str(path), "summary": summary, "count": len(hits), "hits": hits[:500]}


def security_redact(path: Path, out: Path, terms: list[str], *, pages: str | None = None,
                    fill: str = "000000", overlay: str = "", password: str | None = None) -> dict:
    _ensure_output(path, out)
    if not terms:
        raise RuntimeError("redact 至少需要一个 --terms 或 --terms-file")
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    removed = 0
    for number in selected:
        page = doc[number - 1]
        for term in terms:
            for rect in page.search_for(term):
                page.add_redact_annot(rect, text=overlay or None, fill=_hex_color(fill))
                removed += 1
        page.apply_redactions()
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "redacted": removed, "pages": len(selected)}


# ---------------------------------------------------------------- 元数据与书签

def meta_get(path: Path, *, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    result = {"metadata": {k: v for k, v in doc.metadata.items() if v}, "toc": doc.get_toc()}
    doc.close()
    return result


def meta_set(path: Path, out: Path, values: dict[str, str], *, password: str | None = None) -> dict:
    _ensure_output(path, out)
    doc = _open_doc(path, password)
    metadata = {k: v for k, v in doc.metadata.items()}
    metadata.update({key: value for key, value in values.items() if value is not None})
    doc.set_metadata(metadata)
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "metadata": {k: v for k, v in values.items() if v}}


def toc_get(path: Path, *, password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    toc = doc.get_toc()
    doc.close()
    return {"toc": [{"level": item[0], "title": item[1], "page": item[2]} for item in toc], "count": len(toc)}


def toc_set(path: Path, out: Path, data: list, *, password: str | None = None) -> dict:
    _ensure_output(path, out)
    entries: list[list] = []
    previous = 0
    for item in data:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise RuntimeError("toc 数据必须是 [[level, title, page], ...]")
        level, title, page = int(item[0]), str(item[1]), int(item[2])
        if level < 1 or level > previous + 1:
            raise RuntimeError("toc 层级必须从 1 开始且不能跳级")
        previous = level
        entries.append([level, title, page])
    doc = _open_doc(path, password)
    doc.set_toc(entries)
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "entries": len(entries)}


# ---------------------------------------------------------------- 页面操作

def rotate_pdf(path: Path, out: Path, *, pages: str | None, angle: int, password: str | None = None) -> dict:
    _ensure_output(path, out)
    if angle not in (90, 180, 270):
        raise RuntimeError("--angle 只能是 90、180 或 270")
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    for number in selected:
        page = doc[number - 1]
        page.set_rotation((page.rotation + angle) % 360)
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "pages": selected, "angle": angle}


def delete_pages(path: Path, out: Path, *, pages: str, password: str | None = None) -> dict:
    _ensure_output(path, out)
    doc = _open_doc(path, password)
    selected = set(_parse_pages(pages, doc.page_count))
    if len(selected) >= doc.page_count:
        doc.close()
        raise RuntimeError("不能删除全部页面")
    keep = [index for index in range(doc.page_count) if index + 1 not in selected]
    doc.select(keep)
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "deleted": sorted(selected), "pages": len(keep)}


def reorder_pdf(path: Path, out: Path, *, order: str, password: str | None = None) -> dict:
    _ensure_output(path, out)
    doc = _open_doc(path, password)
    sequence = _parse_order(order, doc.page_count)
    doc.select([number - 1 for number in sequence])
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "order": sequence, "pages": len(sequence)}


def crop_pdf(path: Path, out: Path, *, pages: str | None, box: str, password: str | None = None) -> dict:
    _ensure_output(path, out)
    try:
        x0, y0, x1, y1 = [float(item) for item in box.split(",")]
    except ValueError as exc:
        raise RuntimeError("--box 必须是 x0,y0,x1,y1（单位 pt）") from exc
    rect = pymupdf.Rect(x0, y0, x1, y1)
    if rect.is_empty or rect.width <= 0 or rect.height <= 0:
        raise RuntimeError("裁剪框无效")
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    for number in selected:
        page = doc[number - 1]
        if not rect.intersects(page.rect):
            doc.close()
            raise RuntimeError(f"裁剪框与第 {number} 页无交集")
        page.set_cropbox(rect & page.rect)
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "pages": selected, "box": [x0, y0, x1, y1]}


def compress_pdf(path: Path, out: Path, *, password: str | None = None) -> dict:
    _ensure_output(path, out)
    before = path.stat().st_size
    doc = _open_doc(path, password)
    try:
        doc.subset_fonts()
    except Exception:  # noqa: BLE001 - 字体子集化失败不影响压缩
        pass
    _save_doc(doc, out)
    doc.close()
    after = out.stat().st_size
    return {"output": str(out), "before_bytes": before, "after_bytes": after,
            "saved_percent": round((1 - after / before) * 100, 1) if before else 0}


def watermark_pdf(path: Path, out: Path, *, text: str, pages: str | None = None, size: float = 48,
                  angle: float = 35, color: str = "666666", opacity: float = 0.15,
                  password: str | None = None) -> dict:
    _ensure_output(path, out)
    if not text.strip():
        raise RuntimeError("水印文字不能为空")
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    font = pymupdf.Font("china-s")
    rgb = _hex_color(color)
    for number in selected:
        page = doc[number - 1]
        writer = pymupdf.TextWriter(page.rect)
        writer.append((page.rect.width * 0.16, page.rect.height * 0.58), text,
                      font=font, fontsize=size)
        writer.write_text(page, color=rgb, opacity=max(0.0, min(opacity, 1.0)),
                          morph=(pymupdf.Point(page.rect.width / 2, page.rect.height / 2),
                                 pymupdf.Matrix().prerotate(angle)))
    _save_doc(doc, out)
    doc.close()
    return {"output": str(out), "pages": len(selected), "text": text}


# ---------------------------------------------------------------- 图片

def to_images(path: Path, out_dir: Path, *, pages: str | None, dpi: int, fmt: str,
              password: str | None = None) -> dict:
    fmt = fmt.lower()
    if fmt not in ("png", "jpg", "jpeg"):
        raise RuntimeError("--format 只支持 png 或 jpg")
    suffix = "jpg" if fmt == "jpeg" else fmt
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for number in selected:
        pix = doc[number - 1].get_pixmap(dpi=dpi, alpha=False)
        target = out_dir / f"{path.stem}_第{number}页.{suffix}"
        pix.save(str(target))
        files.append(str(target))
    doc.close()
    return {"output_dir": str(out_dir), "files": files, "dpi": dpi}


def from_images(output: Path, images: list[Path], *, dpi: int = 96) -> dict:
    from PIL import Image

    if not images:
        raise RuntimeError("至少提供一张图片")
    doc = pymupdf.open()
    for image in images:
        with Image.open(image) as img:
            width, height = img.size
        page = doc.new_page(width=width * 72 / dpi, height=height * 72 / dpi)
        page.insert_image(page.rect, filename=str(image), keep_proportion=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output), garbage=4, deflate=True)
    pages = doc.page_count
    doc.close()
    return {"output": str(output), "pages": pages, "images": len(images)}


def extract_images(path: Path, out_dir: Path, *, pages: str | None, min_px: int,
                   password: str | None = None) -> dict:
    doc = _open_doc(path, password)
    selected = _parse_pages(pages, doc.page_count)
    out_dir.mkdir(parents=True, exist_ok=True)
    seen: set[int] = set()
    files = []
    for number in selected:
        page = doc[number - 1]
        for info in page.get_images(full=True):
            xref, width, height = info[0], info[2], info[3]
            if xref in seen or width * height < min_px * min_px:
                continue
            seen.add(xref)
            data = doc.extract_image(xref)
            if not data or not data.get("image"):
                continue
            target = out_dir / f"{path.stem}_p{number}_x{xref}.{data.get('ext', 'png')}"
            target.write_bytes(data["image"])
            files.append(str(target))
    doc.close()
    return {"output_dir": str(out_dir), "files": files, "count": len(files)}


# ---------------------------------------------------------------- 格式转换

def from_docx(docx: Path, output: Path) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("Word 转 PDF 需要 Windows + Microsoft Word")
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        doc = word.Documents.Open(str(docx.resolve()), ReadOnly=True, AddToRecentFiles=False)
        output.parent.mkdir(parents=True, exist_ok=True)
        doc.ExportAsFixedFormat(str(output.resolve()), 17)
        doc.Close(False)
    finally:
        word.Quit()
        pythoncom.CoUninitialize()
    return {"output": str(output), "pages": inspect_pdf(output, table_pages=0)["pages"]}


def to_docx(pdf: Path, output: Path, *, password: str | None = None) -> dict:
    """PDF 转 Word：调用本机 Word 的重排转换，复杂版式可能失真。"""
    if sys.platform != "win32":
        raise RuntimeError("PDF 转 Word 需要 Windows + Microsoft Word")
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        kwargs: dict = {"FileName": str(pdf.resolve()), "ReadOnly": True, "AddToRecentFiles": False,
                        "ConfirmConversions": False}
        if password:
            kwargs["PasswordDocument"] = password
        doc = word.Documents.Open(**kwargs)
        output.parent.mkdir(parents=True, exist_ok=True)
        doc.SaveAs2(str(output.resolve()), FileFormat=16)  # wdFormatXMLDocument
        doc.Close(False)
    finally:
        word.Quit()
        pythoncom.CoUninitialize()
    return {"output": str(output), "warning": "PDF 转 Word 属于重排转换，复杂版式与公式可能失真，需人工复核"}


# ---------------------------------------------------------------- 校验

def validate_pdf(
    path: Path,
    *,
    min_pages: int,
    max_pages: int,
    min_chars: int,
    max_blank_pages: int,
    min_links: int,
    required: list[str],
    max_size_mb: float,
    password: str | None = None,
) -> dict:
    doc = _open_doc(path, password)
    text = "\n".join(page.get_text("text") for page in doc)
    chars = len(re.sub(r"\s", "", text))
    blank = [index + 1 for index, page in enumerate(doc) if len(re.sub(r"\s", "", page.get_text("text"))) < 10]
    links = sum(len(page.get_links()) for page in doc)
    size_mb = path.stat().st_size / 1024 / 1024
    problems = []
    if len(doc) < min_pages:
        problems.append(f"页数 {len(doc)}，少于 {min_pages}")
    if max_pages and len(doc) > max_pages:
        problems.append(f"页数 {len(doc)}，超过 {max_pages}")
    if chars < min_chars:
        problems.append(f"可提取文字 {chars} 字，少于 {min_chars}")
    if len(blank) > max_blank_pages:
        problems.append(f"空白页 {len(blank)} 页，超过 {max_blank_pages}：{blank[:10]}")
    if links < min_links:
        problems.append(f"可点击链接 {links} 个，少于 {min_links}")
    missing = [word for word in required if word not in text]
    if missing:
        problems.append(f"缺少必需内容：{missing}")
    if max_size_mb and size_mb > max_size_mb:
        problems.append(f"文件 {size_mb:.1f} MB，超过 {max_size_mb} MB")
    result = {
        "ok": not problems,
        "file": str(path),
        "pages": len(doc),
        "chars": chars,
        "links": links,
        "blank_pages": blank,
        "size_mb": round(size_mb, 2),
        "metadata": {k: v for k, v in doc.metadata.items() if v},
        "problems": problems,
    }
    doc.close()
    return result


# ---------------------------------------------------------------- 合并拆分

def merge_pdfs(output: Path, inputs: list[Path]) -> dict:
    writer = PdfWriter()
    for path in inputs:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            reader.decrypt("")
        for page in reader.pages:
            writer.add_page(page)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as fh:
        writer.write(fh)
    return {"output": str(output), "inputs": len(inputs), "pages": len(writer.pages)}


def split_pdf(path: Path, output: Path, *, pages: str | None, each: bool, out_dir: Path | None,
              password: str | None = None) -> dict:
    reader = _open_reader(path, password)
    selected = _parse_pages(pages, len(reader.pages))
    if each:
        target_dir = out_dir or output.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        files = []
        for number in selected:
            writer = PdfWriter()
            writer.add_page(reader.pages[number - 1])
            target = target_dir / f"{path.stem}_第{number}页.pdf"
            with target.open("wb") as fh:
                writer.write(fh)
            files.append(str(target))
        return {"output_dir": str(target_dir), "files": files}
    writer = PdfWriter()
    for number in selected:
        writer.add_page(reader.pages[number - 1])
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as fh:
        writer.write(fh)
    return {"output": str(output), "pages": len(selected)}


# ---------------------------------------------------------------- 命令行

def _add_password(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--password", help="加密 PDF 的打开密码")


def _read_terms(args: argparse.Namespace) -> list[str]:
    terms = [item.strip() for item in (args.terms or "").split(",") if item.strip()]
    if args.terms_file:
        raw = Path(args.terms_file).read_text(encoding="utf-8")
        if args.terms_file.lower().endswith(".json"):
            data = json.loads(raw)
            terms.extend(str(item) for item in (data if isinstance(data, list) else []))
        else:
            terms.extend(line.strip() for line in raw.splitlines() if line.strip())
    return list(dict.fromkeys(terms))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PDF 工具箱")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="查看页数、文字量、空白页、图片和表格")
    p_inspect.add_argument("file")
    p_inspect.add_argument("--table-pages", type=int, default=5, help="检查前 N 页的表格，0 表示不检查")
    p_inspect.add_argument("--json", action="store_true")
    _add_password(p_inspect)

    p_extract = sub.add_parser("extract", help="按页提取文字，输出 Markdown 或 JSON")
    p_extract.add_argument("file")
    p_extract.add_argument("--out", required=True)
    p_extract.add_argument("--pages", help="all 或 1-5,8")
    p_extract.add_argument("--tables", action="store_true")
    _add_password(p_extract)

    p_search = sub.add_parser("search", help="检索关键词并返回页码和上下文")
    p_search.add_argument("file")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--regex", action="store_true")
    p_search.add_argument("--max", type=int, default=20)
    _add_password(p_search)

    p_metrics = sub.add_parser("metrics", help="按通用财务指标检索，返回页码、上下文和候选数字")
    p_metrics.add_argument("file")
    p_metrics.add_argument("--max-per-metric", type=int, default=3)
    _add_password(p_metrics)

    p_links = sub.add_parser("links", help="列出 PDF 里的链接")
    p_links.add_argument("file")
    _add_password(p_links)

    p_tables = sub.add_parser("tables", help="抽取表格到 Excel/CSV，带页码")
    p_tables.add_argument("file")
    p_tables.add_argument("--out", required=True)
    p_tables.add_argument("--pages", help="all 或 1-5,8")
    _add_password(p_tables)

    p_merge = sub.add_parser("merge", help="合并多个 PDF")
    p_merge.add_argument("--out", required=True)
    p_merge.add_argument("inputs", nargs="+")

    p_split = sub.add_parser("split", help="抽取指定页或拆成单页")
    p_split.add_argument("file")
    p_split.add_argument("--out", required=True)
    p_split.add_argument("--pages", help="all 或 1-5,8")
    p_split.add_argument("--each", action="store_true")
    p_split.add_argument("--out-dir")
    _add_password(p_split)

    p_ocr = sub.add_parser("ocr", help="OCR 扫描件（RapidOCR，中英文）")
    p_ocr.add_argument("file")
    p_ocr.add_argument("--out", required=True, help="输出 .md 或 .json")
    p_ocr.add_argument("--pages", help="all 或 1-5,8")
    p_ocr.add_argument("--dpi", type=int, default=200)
    p_ocr.add_argument("--lang", default="chi_sim+eng", help="仅 tesseract 使用")
    p_ocr.add_argument("--engine", choices=["auto", "rapidocr", "tesseract"], default="auto")
    _add_password(p_ocr)

    p_forms = sub.add_parser("forms", help="表单读取与填写")
    forms_sub = p_forms.add_subparsers(dest="forms_command", required=True)
    f_list = forms_sub.add_parser("list", help="列出表单字段")
    f_list.add_argument("file")
    _add_password(f_list)
    f_fill = forms_sub.add_parser("fill", help="按 JSON 数据填写表单")
    f_fill.add_argument("file")
    f_fill.add_argument("out")
    f_fill.add_argument("--data", required=True, help="字段 JSON 文件，例如 {\"name\": \"张三\"}")
    f_fill.add_argument("--flatten", action="store_true", help="把表单值压平到页面内容")
    _add_password(f_fill)

    p_security = sub.add_parser("security", help="加密、解密、权限、敏感信息扫描与脱敏")
    sec_sub = p_security.add_subparsers(dest="security_command", required=True)
    s_info = sec_sub.add_parser("info", help="查看加密状态与权限")
    s_info.add_argument("file")
    _add_password(s_info)
    s_decrypt = sec_sub.add_parser("decrypt", help="解密为无密码 PDF")
    s_decrypt.add_argument("file")
    s_decrypt.add_argument("out")
    _add_password(s_decrypt)
    s_encrypt = sec_sub.add_parser("encrypt", help="加密 PDF 并设置权限")
    s_encrypt.add_argument("file")
    s_encrypt.add_argument("out")
    s_encrypt.add_argument("--user-password", required=True)
    s_encrypt.add_argument("--owner-password")
    s_encrypt.add_argument("--algorithm", default="AES-256",
                           choices=["RC4-40", "RC4-128", "AES-128", "AES-256-R5", "AES-256"])
    s_encrypt.add_argument("--allow", default="print,copy", help="允许项：print,copy,modify,annotate")
    _add_password(s_encrypt)
    s_scan = sec_sub.add_parser("scan", help="扫描身份证/手机号/银行卡/邮箱等敏感信息")
    s_scan.add_argument("file")
    s_scan.add_argument("--pattern", action="append", default=[], help="追加自定义正则，可重复")
    _add_password(s_scan)
    s_redact = sec_sub.add_parser("redact", help="按文本真脱敏（移除底层内容）")
    s_redact.add_argument("file")
    s_redact.add_argument("out")
    s_redact.add_argument("--terms", help="逗号分隔的待脱敏文本")
    s_redact.add_argument("--terms-file", help="文本文件（每行一条）或 JSON 数组")
    s_redact.add_argument("--pages", help="all 或 1-5,8")
    s_redact.add_argument("--fill", default="000000", help="遮盖色，6 位十六进制")
    s_redact.add_argument("--overlay", default="", help="遮盖块上显示的文字")
    _add_password(s_redact)

    p_meta = sub.add_parser("meta", help="元数据读取与设置")
    meta_sub = p_meta.add_subparsers(dest="meta_command", required=True)
    m_get = meta_sub.add_parser("get")
    m_get.add_argument("file")
    _add_password(m_get)
    m_set = meta_sub.add_parser("set")
    m_set.add_argument("file")
    m_set.add_argument("out")
    m_set.add_argument("--title")
    m_set.add_argument("--author")
    m_set.add_argument("--subject")
    m_set.add_argument("--keywords")
    m_set.add_argument("--creator")
    _add_password(m_set)

    p_toc = sub.add_parser("toc", help="书签目录读取与设置")
    toc_sub = p_toc.add_subparsers(dest="toc_command", required=True)
    t_get = toc_sub.add_parser("get")
    t_get.add_argument("file")
    _add_password(t_get)
    t_set = toc_sub.add_parser("set")
    t_set.add_argument("file")
    t_set.add_argument("out")
    t_set.add_argument("--data", required=True, help="JSON：[[level, title, page], ...]")
    _add_password(t_set)

    p_rotate = sub.add_parser("rotate", help="旋转页面")
    p_rotate.add_argument("file")
    p_rotate.add_argument("out")
    p_rotate.add_argument("--pages", help="all 或 1-5,8")
    p_rotate.add_argument("--angle", type=int, required=True, choices=[90, 180, 270])
    _add_password(p_rotate)

    p_delete = sub.add_parser("delete-pages", help="删除指定页")
    p_delete.add_argument("file")
    p_delete.add_argument("out")
    p_delete.add_argument("--pages", required=True)
    _add_password(p_delete)

    p_reorder = sub.add_parser("reorder", help="按新顺序重排页面")
    p_reorder.add_argument("file")
    p_reorder.add_argument("out")
    p_reorder.add_argument("--order", required=True, help="例如 3,1,2,5-7")
    _add_password(p_reorder)

    p_crop = sub.add_parser("crop", help="裁剪页面（单位 pt）")
    p_crop.add_argument("file")
    p_crop.add_argument("out")
    p_crop.add_argument("--pages", help="all 或 1-5,8")
    p_crop.add_argument("--box", required=True, help="x0,y0,x1,y1")
    _add_password(p_crop)

    p_compress = sub.add_parser("compress", help="压缩 PDF 体积")
    p_compress.add_argument("file")
    p_compress.add_argument("out")
    _add_password(p_compress)

    p_water = sub.add_parser("watermark", help="添加文字水印")
    p_water.add_argument("file")
    p_water.add_argument("out")
    p_water.add_argument("--text", required=True)
    p_water.add_argument("--pages", help="all 或 1-5,8")
    p_water.add_argument("--size", type=float, default=48)
    p_water.add_argument("--angle", type=float, default=35)
    p_water.add_argument("--color", default="666666")
    p_water.add_argument("--opacity", type=float, default=0.15)
    _add_password(p_water)

    p_to_images = sub.add_parser("to-images", help="把页面渲染成图片")
    p_to_images.add_argument("file")
    p_to_images.add_argument("--out-dir", required=True)
    p_to_images.add_argument("--pages", help="all 或 1-5,8")
    p_to_images.add_argument("--dpi", type=int, default=150)
    p_to_images.add_argument("--format", default="png", choices=["png", "jpg", "jpeg"])
    _add_password(p_to_images)

    p_from_images = sub.add_parser("from-images", help="把图片合成 PDF")
    p_from_images.add_argument("out")
    p_from_images.add_argument("images", nargs="+")
    p_from_images.add_argument("--dpi", type=int, default=96)

    p_extract_images = sub.add_parser("extract-images", help="抽取 PDF 内嵌图片")
    p_extract_images.add_argument("file")
    p_extract_images.add_argument("--out-dir", required=True)
    p_extract_images.add_argument("--pages", help="all 或 1-5,8")
    p_extract_images.add_argument("--min-px", type=int, default=80, help="短边小于该值的图片跳过")
    _add_password(p_extract_images)

    p_from = sub.add_parser("from-docx", help="用 Word 把 DOCX 转成 PDF")
    p_from.add_argument("docx")
    p_from.add_argument("out")

    p_to = sub.add_parser("to-docx", help="用 Word 把 PDF 重排成 DOCX")
    p_to.add_argument("file")
    p_to.add_argument("out")
    _add_password(p_to)

    p_validate = sub.add_parser("validate", help="交付前校验")
    p_validate.add_argument("file")
    p_validate.add_argument("--min-pages", type=int, default=0)
    p_validate.add_argument("--max-pages", type=int, default=0)
    p_validate.add_argument("--min-chars", type=int, default=0)
    p_validate.add_argument("--max-blank-pages", type=int, default=999999)
    p_validate.add_argument("--min-links", type=int, default=0)
    p_validate.add_argument("--required", default="")
    p_validate.add_argument("--max-size-mb", type=float, default=0)
    _add_password(p_validate)

    return parser


def _print(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def run(args: argparse.Namespace) -> int:
    if args.command == "inspect":
        info = inspect_pdf(Path(args.file), table_pages=args.table_pages, password=args.password)
        if args.json:
            _print(info)
        else:
            print(f"{info['pages']} 页 / {info['text_chars']} 字 / 空白页 {info['blank_pages'][:20]} / 尺寸 {info['page_size']}")
            if info["tables"]:
                print("tables:", info["tables"])
            print("metadata:", info["metadata"])
        return 0
    if args.command == "extract":
        _print(extract_pdf(Path(args.file), Path(args.out), pages=args.pages, tables=args.tables, password=args.password))
        return 0
    if args.command == "search":
        _print(search_pdf(Path(args.file), args.query, regex=args.regex, max_hits=args.max, password=args.password))
        return 0
    if args.command == "metrics":
        _print(metrics_pdf(Path(args.file), max_per_metric=max(1, args.max_per_metric),
                           password=args.password))
        return 0
    if args.command == "links":
        _print(links_pdf(Path(args.file), password=args.password))
        return 0
    if args.command == "tables":
        _print(extract_tables(Path(args.file), Path(args.out), pages=args.pages, password=args.password))
        return 0
    if args.command == "merge":
        _print(merge_pdfs(Path(args.out), [Path(x) for x in args.inputs]))
        return 0
    if args.command == "split":
        _print(split_pdf(Path(args.file), Path(args.out), pages=args.pages, each=args.each,
                         out_dir=Path(args.out_dir) if args.out_dir else None, password=args.password))
        return 0
    if args.command == "ocr":
        _print(ocr_pdf(Path(args.file), Path(args.out), pages=args.pages, dpi=args.dpi, lang=args.lang,
                       engine=args.engine, password=args.password))
        return 0
    if args.command == "forms":
        if args.forms_command == "list":
            _print(forms_list(Path(args.file), password=args.password))
            return 0
        data = json.loads(Path(args.data).read_text(encoding="utf-8"))
        _print(forms_fill(Path(args.file), Path(args.out), data, password=args.password, flatten=args.flatten))
        return 0
    if args.command == "security":
        if args.security_command == "info":
            _print(security_info(Path(args.file), password=args.password))
            return 0
        if args.security_command == "decrypt":
            _print(security_decrypt(Path(args.file), Path(args.out), password=args.password))
            return 0
        if args.security_command == "encrypt":
            _print(security_encrypt(Path(args.file), Path(args.out), user_password=args.user_password,
                                    owner_password=args.owner_password, algorithm=args.algorithm, allow=args.allow,
                                    password=args.password))
            return 0
        if args.security_command == "scan":
            _print(security_scan(Path(args.file), patterns=args.pattern, password=args.password))
            return 0
        _print(security_redact(Path(args.file), Path(args.out), _read_terms(args), pages=args.pages,
                               fill=args.fill, overlay=args.overlay, password=args.password))
        return 0
    if args.command == "meta":
        if args.meta_command == "get":
            _print(meta_get(Path(args.file), password=args.password))
            return 0
        values = {"title": args.title, "author": args.author, "subject": args.subject,
                  "keywords": args.keywords, "creator": args.creator}
        _print(meta_set(Path(args.file), Path(args.out), values, password=args.password))
        return 0
    if args.command == "toc":
        if args.toc_command == "get":
            _print(toc_get(Path(args.file), password=args.password))
            return 0
        data = json.loads(Path(args.data).read_text(encoding="utf-8"))
        _print(toc_set(Path(args.file), Path(args.out), data, password=args.password))
        return 0
    if args.command == "rotate":
        _print(rotate_pdf(Path(args.file), Path(args.out), pages=args.pages, angle=args.angle, password=args.password))
        return 0
    if args.command == "delete-pages":
        _print(delete_pages(Path(args.file), Path(args.out), pages=args.pages, password=args.password))
        return 0
    if args.command == "reorder":
        _print(reorder_pdf(Path(args.file), Path(args.out), order=args.order, password=args.password))
        return 0
    if args.command == "crop":
        _print(crop_pdf(Path(args.file), Path(args.out), pages=args.pages, box=args.box, password=args.password))
        return 0
    if args.command == "compress":
        _print(compress_pdf(Path(args.file), Path(args.out), password=args.password))
        return 0
    if args.command == "watermark":
        _print(watermark_pdf(Path(args.file), Path(args.out), text=args.text, pages=args.pages, size=args.size,
                             angle=args.angle, color=args.color, opacity=args.opacity, password=args.password))
        return 0
    if args.command == "to-images":
        _print(to_images(Path(args.file), Path(args.out_dir), pages=args.pages, dpi=args.dpi,
                         fmt=args.format, password=args.password))
        return 0
    if args.command == "from-images":
        _print(from_images(Path(args.out), [Path(x) for x in args.images], dpi=args.dpi))
        return 0
    if args.command == "extract-images":
        _print(extract_images(Path(args.file), Path(args.out_dir), pages=args.pages, min_px=args.min_px,
                              password=args.password))
        return 0
    if args.command == "from-docx":
        _print(from_docx(Path(args.docx), Path(args.out)))
        return 0
    if args.command == "to-docx":
        _print(to_docx(Path(args.file), Path(args.out), password=args.password))
        return 0
    result = validate_pdf(
        Path(args.file),
        min_pages=args.min_pages,
        max_pages=args.max_pages,
        min_chars=args.min_chars,
        max_blank_pages=args.max_blank_pages,
        min_links=args.min_links,
        required=[x.strip() for x in args.required.split(",") if x.strip()],
        max_size_mb=args.max_size_mb,
        password=args.password,
    )
    _print(result)
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - 统一输出结构化错误，方便 Agent 处理
        _print({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 2


if __name__ == "__main__":
    sys.exit(main())
