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
    from pptx import Presentation

    prs = Presentation(path)
    charts = sum(1 for s in prs.slides for sh in s.shapes if getattr(sh, "has_chart", False))
    notes = sum(
        1
        for s in prs.slides
        if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip()
    )
    return {"path": str(path), "slides": len(prs.slides), "charts": charts, "notes": notes}


def verify_cleaning(before: str, after: str) -> dict:
    wb0 = load_workbook(before, data_only=True)
    wb1 = load_workbook(after, data_only=True)
    src0 = next(ws for ws in wb0.worksheets if "原始" in ws.title or ws.title == "销售明细")
    src1 = next((ws for ws in wb1.worksheets if ws.title == src0.title), None)
    cleaned = next((ws for ws in wb1.worksheets if "清洗" in ws.title), None)
    if cleaned is None:
        return {"ok": False, "error": "缺少清洗后 sheet"}
    rows = list(cleaned.iter_rows(min_row=2, values_only=True))
    nulls = sum(1 for r in rows if any(v is None for v in r[:6]))
    dates_ok = all(isinstance(r[1], datetime) for r in rows if r[1] is not None)
    ids = [r[0] for r in rows]
    charts = sum(len(getattr(ws, "_charts", [])) for ws in wb1.worksheets)
    return {
        "ok": True,
        "original_unchanged": bool(src1 is not None and _sheet_sig(src0) == _sheet_sig(src1)),
        "cleaned_rows": len(rows),
        "nulls": nulls,
        "dates_ok": dates_ok,
        "duplicate_ids": len(ids) - len(set(ids)),
        "charts": charts,
        "sheets": [ws.title for ws in wb1.worksheets],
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
