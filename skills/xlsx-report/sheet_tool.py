"""Excel 表格工具：检查、清洗、汇总图表、写入与交付校验。

给 Agent 的用法见同目录 SKILL.md。只读写工作区里的文件，不修改上传的原件。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.layout import Layout, ManualLayout
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=10)
TITLE_FONT = Font(name="微软雅黑", bold=True, size=14, color="1F1F1F")
BODY_FONT = Font(name="微软雅黑", size=10)
NOTE_FONT = Font(name="微软雅黑", size=9, color="7F7F7F")
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
DATE_FORMATS = (
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日", "%Y%m%d",
    "%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S",
)
PAYMENT_ALIASES = {
    "微信": "微信支付", "微信支付": "微信支付", "wechat": "微信支付", "wechat pay": "微信支付", "weixin": "微信支付",
    "支付宝": "支付宝", "alipay": "支付宝", "ali pay": "支付宝",
    "对公转账": "对公转账", "银行转账": "对公转账", "转账": "对公转账",
    "银行承兑": "银行承兑", "承兑": "银行承兑", "现金": "现金", "cash": "现金",
}


def _norm(value):  # noqa: ANN001, ANN202
    if isinstance(value, str):
        return value.replace("\u3000", " ").replace("\xa0", " ").strip()
    return value


def _text(value) -> str:  # noqa: ANN001
    return "" if value is None else str(_norm(value))


def _parse_date(value) -> tuple[date | None, bool]:  # noqa: ANN001
    """返回 (日期, 是否发生了格式转换)。空值返回 (None, False)。"""
    if value is None or value == "":
        return None, False
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    if isinstance(value, (int, float)):
        if 20000 <= float(value) <= 80000:
            return (date(1899, 12, 30) + timedelta(days=int(value))), True
        return None, False
    text = _text(value)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date(), True
        except ValueError:
            continue
    # 2025-1-5 这类不补零的格式
    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), True
        except ValueError:
            return None, False
    return None, False


def _parse_number(value) -> tuple[float | int | None, bool]:  # noqa: ANN001
    if value is None or value == "":
        return None, False
    if isinstance(value, (int, float)):
        return value, False
    text = _text(value).replace(",", "").replace("¥", "").replace("￥", "").replace("元", "").replace(" ", "")
    if not text:
        return None, False
    try:
        if re.fullmatch(r"-?\d+", text):
            return int(text), True
        return float(text), True
    except ValueError:
        return None, False


def _detect_header(ws) -> int:  # noqa: ANN001
    """在前 10 行里找最像表头的一行：非空单元格最多，且至少 3 个。"""
    best, best_score = 1, 0
    for row in range(1, min(ws.max_row, 10) + 1):
        values = [_text(c.value) for c in ws[row]]
        score = sum(1 for v in values if v)
        if score >= 3 and score > best_score:
            best, best_score = row, score
    return best


def _merged_values(ws, data_start: int) -> dict[tuple[int, int], object]:  # noqa: ANN001
    filled: dict[tuple[int, int], object] = {}
    for rng in ws.merged_cells.ranges:
        if rng.min_row < data_start:
            continue
        value = ws.cell(rng.min_row, rng.min_col).value
        for row in range(rng.min_row, rng.max_row + 1):
            for col in range(rng.min_col, rng.max_col + 1):
                filled[(row, col)] = value
    return filled


def _read_table(ws, header_row: int) -> tuple[list[str], list[list[object]], list[int]]:  # noqa: ANN001
    headers = [_text(c.value) for c in ws[header_row]]
    width = len(headers)
    merged = _merged_values(ws, header_row + 1)
    rows: list[list[object]] = []
    row_numbers: list[int] = []
    for row_no in range(header_row + 1, ws.max_row + 1):
        raw = []
        for col in range(1, width + 1):
            value = ws.cell(row_no, col).value
            if value is None and (row_no, col) in merged:
                value = merged[(row_no, col)]
            raw.append(_norm(value))
        if not any(v not in (None, "") for v in raw):
            continue
        rows.append(raw)
        row_numbers.append(row_no)
    return headers, rows, row_numbers


def _find_col(headers: list[str], keywords: tuple[str, ...], fallback: int | None = None) -> int | None:
    for index, name in enumerate(headers):
        low = name.lower()
        if any(key in low for key in keywords):
            return index
    return fallback


def _col_letter(index: int) -> str:
    return get_column_letter(index + 1)


def _style_header(ws, row: int, width: int) -> None:  # noqa: ANN001
    for col in range(1, width + 1):
        cell = ws.cell(row, col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER


def _auto_width(ws, min_width: int = 9, max_width: int = 34) -> None:  # noqa: ANN001
    for column in ws.columns:
        width = max((len(str(c.value)) for c in column if c.value is not None), default=0)
        ws.column_dimensions[get_column_letter(column[0].column)].width = min(max(width + 2, min_width), max_width)


def inspect_workbook(path: Path, sample: int = 5) -> dict:
    wb = load_workbook(path, data_only=False)
    sheets = []
    for ws in wb.worksheets:
        header_row = _detect_header(ws)
        headers, rows, _ = _read_table(ws, header_row)
        formulas = sum(1 for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
        blanks = {name: sum(1 for r in rows if r[i] in (None, "")) for i, name in enumerate(headers) if name}
        duplicates = sum(count - 1 for count in Counter(tuple(str(v) for v in r) for r in rows).values() if count > 1)
        order_idx = _find_col(headers, ("订单号", "订单编号", "order"))
        key_duplicates = 0
        if order_idx is not None:
            keys = [str(r[order_idx]) for r in rows if order_idx < len(r) and r[order_idx] not in (None, "")]
            key_duplicates = len(keys) - len(set(keys))
        comments = [
            {"cell": cell.coordinate, "author": (cell.comment.author or ""), "text": (cell.comment.text or "")[:500]}
            for row in ws.iter_rows() for cell in row
            if cell.comment and cell.comment.text
        ]
        sheets.append(
            {
                "name": ws.title,
                "state": getattr(ws, "sheet_state", "visible") or "visible",
                "hidden": (getattr(ws, "sheet_state", "visible") or "visible") != "visible",
                "comments": comments[:100],
                "rows": ws.max_row,
                "cols": ws.max_column,
                "header_row": header_row,
                "headers": headers,
                "data_rows": len(rows),
                "merged": [str(r) for r in ws.merged_cells.ranges],
                "charts": len(ws._charts),
                "formulas": formulas,
                "blanks": blanks,
                "duplicate_rows": duplicates,
                "duplicate_keys": key_duplicates,
                "sample": [[str(v) if v is not None else "" for v in row] for row in rows[:sample]],
            }
        )
    return {"path": str(path), "sheets": sheets, "hidden_sheets": [s["name"] for s in sheets if s.get("hidden")]}


def _detect_text_encoding(data: bytes) -> str:
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return enc
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    # 短中文文本容易被误判为 cp949，优先按 GB18030 尝试
    for enc in ("gb18030", "big5"):
        try:
            data.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    try:
        import charset_normalizer

        best = charset_normalizer.from_bytes(data[:65536]).best()
        if best and best.encoding:
            return best.encoding
    except Exception:  # noqa: BLE001
        pass
    return "latin-1"


def inspect_delimited(path: Path, sample: int = 5) -> dict:
    """查看 CSV/TSV：自动识别编码与分隔符，输出表头、空值、重复统计与样例。"""
    import csv
    import io

    raw = path.read_bytes()
    encoding = _detect_text_encoding(raw)
    text = raw.decode(encoding, errors="replace")
    delimiter = "\t" if path.suffix.lower() == ".tsv" or text.count("\t") > text.count(",") else ","
    rows_all = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    headers = [_text(cell) for cell in (rows_all[0] if rows_all else [])]
    rows = [[_norm(cell) for cell in row[: len(headers)]] for row in rows_all[1:] if any(str(c).strip() for c in row)]
    blanks = {name: sum(1 for r in rows if i >= len(r) or r[i] in (None, "")) for i, name in enumerate(headers) if name}
    duplicates = sum(count - 1 for count in Counter(tuple(str(v) for v in r) for r in rows).values() if count > 1)
    sheet = {
        "name": "(csv)", "state": "visible", "hidden": False,
        "rows": len(rows) + 1, "cols": len(headers), "header_row": 1, "headers": headers,
        "data_rows": len(rows), "merged": [], "charts": 0, "formulas": 0, "comments": [],
        "blanks": blanks, "duplicate_rows": duplicates, "duplicate_keys": 0,
        "sample": [[str(v) if v is not None else "" for v in row] for row in rows[:sample]],
    }
    return {"path": str(path), "format": "csv", "encoding": encoding, "delimiter": delimiter,
            "sheets": [sheet], "hidden_sheets": []}


def _normalize_payment(value: str) -> str:
    return PAYMENT_ALIASES.get(value.strip().lower(), value.strip())


def _normalize_region(value: str) -> str:
    text = re.sub(r"\s+", "", value)
    if text.endswith("区") and len(text) > 2:
        text = text[:-1]
    return text


def clean_workbook(
    src: Path,
    dst: Path,
    *,
    sheet: str | None,
    header_row: int | None,
    key_cols: list[str],
    date_cols: list[str],
    amount_col: str | None,
    qty_col: str | None,
    price_col: str | None,
    top: int,
    rules_sheet: str,
    detail_sheet: str,
    no_summary: bool,
) -> dict:
    if src.resolve() == dst.resolve():
        raise ValueError("输出文件不能和原文件相同，请保护原始数据")
    wb = load_workbook(src)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    header_row = header_row or _detect_header(ws)
    headers, raw_rows, row_numbers = _read_table(ws, header_row)

    date_idx = _find_col(headers, ("日期", "date", "时间")) if not date_cols else next((headers.index(c) for c in date_cols if c in headers), None)
    amount_idx = next((headers.index(c) for c in [amount_col] if c and c in headers), None)
    if amount_idx is None:
        amount_idx = _find_col(headers, ("销售额", "金额", "营收", "amount", "sales"))
    qty_idx = next((headers.index(c) for c in [qty_col] if c and c in headers), None)
    if qty_idx is None:
        qty_idx = _find_col(headers, ("数量", "qty", "quantity"))
    price_idx = next((headers.index(c) for c in [price_col] if c and c in headers), None)
    if price_idx is None:
        price_idx = _find_col(headers, ("单价", "price"))
    region_idx = _find_col(headers, ("区域", "地区", "region"))
    customer_idx = _find_col(headers, ("客户", "customer"))
    salesperson_idx = _find_col(headers, ("销售员", "业务员", "负责人", "sales"))
    payment_idx = _find_col(headers, ("支付", "付款", "payment"))
    order_idx = _find_col(headers, ("订单号", "订单编号", "order"))
    key_indices = [headers.index(c) for c in key_cols if c in headers] or ([order_idx] if order_idx is not None else [])

    stats = {
        "header_row": header_row,
        "title_rows_skipped": header_row - 1,
        "merged_ranges": len([r for r in ws.merged_cells.ranges if r.min_row > header_row]),
        "duplicates_removed": 0,
        "date_normalized": 0,
        "date_missing": 0,
        "date_invalid": 0,
        "numbers_normalized": 0,
        "text_trimmed": 0,
        "payment_normalized": 0,
        "region_normalized": 0,
        "filled": Counter(),
        "flags": Counter(),
        "amount_mismatch": 0,
    }

    cleaned: list[dict] = []
    trimmed = sum(
        1
        for row in ws.iter_rows(min_row=header_row + 1)
        for cell in row
        if isinstance(cell.value, str) and cell.value != _norm(cell.value)
    )
    stats["text_trimmed"] = trimmed
    for values, row_no in zip(raw_rows, row_numbers):
        values = list(values)
        flags: list[str] = []
        for i, value in enumerate(values):
            if isinstance(value, str) and value != value.strip():
                stats["text_trimmed"] += 1
            if isinstance(value, str):
                values[i] = value.strip()

        # 日期统一为 date；无法解析的保留原文并标记
        if date_idx is not None and date_idx < len(values):
            parsed, converted = _parse_date(values[date_idx])
            if values[date_idx] in (None, ""):
                stats["date_missing"] += 1
                flags.append("日期缺失")
            elif parsed is None:
                stats["date_invalid"] += 1
                flags.append("日期无法解析")
            else:
                values[date_idx] = parsed
                if converted:
                    stats["date_normalized"] += 1

        # 数值列统一为 int/float
        for idx in (amount_idx, qty_idx, price_idx):
            if idx is None or idx >= len(values):
                continue
            number, converted = _parse_number(values[idx])
            if number is not None:
                values[idx] = number
                if converted:
                    stats["numbers_normalized"] += 1

        qty = values[qty_idx] if qty_idx is not None and qty_idx < len(values) else None
        price = values[price_idx] if price_idx is not None and price_idx < len(values) else None
        amount = values[amount_idx] if amount_idx is not None and amount_idx < len(values) else None
        qty_num = qty if isinstance(qty, (int, float)) else None
        price_num = price if isinstance(price, (int, float)) else None
        amount_num = amount if isinstance(amount, (int, float)) else None

        if amount_idx is not None and amount_num is None and qty_num is not None and price_num is not None:
            values[amount_idx] = round(qty_num * price_num, 2)
            stats["filled"]["销售额"] += 1
            amount_num = values[amount_idx]
        if qty_idx is not None and qty_num is None and amount_num is not None and price_num:
            values[qty_idx] = round(amount_num / price_num, 2)
            stats["filled"]["数量"] += 1
            qty_num = values[qty_idx]
        if price_idx is not None and price_num is None and amount_num is not None and qty_num:
            values[price_idx] = round(amount_num / qty_num, 2)
            stats["filled"]["单价"] += 1
            price_num = values[price_idx]

        for idx, label in ((qty_idx, "数量"), (price_idx, "单价"), (amount_idx, "销售额")):
            if idx is not None and idx < len(values) and values[idx] in (None, ""):
                stats["filled"][f"{label}缺失"] += 1
                flags.append(f"{label}缺失")
        if qty_num is not None and price_num is not None and amount_num is not None:
            if abs(qty_num * price_num - amount_num) > max(1.0, abs(amount_num) * 0.01):
                stats["amount_mismatch"] += 1
                flags.append("金额不一致")

        # 文本列空值与别名规范化
        for idx, label, fill_value in (
            (region_idx, "区域", "未知"),
            (customer_idx, "客户名称", "未知客户"),
            (salesperson_idx, "销售员", "未分配"),
            (payment_idx, "支付方式", "未知"),
        ):
            if idx is None or idx >= len(values):
                continue
            if values[idx] in (None, ""):
                values[idx] = fill_value
                stats["filled"][label] += 1
                flags.append(f"{label}缺失")
            elif label == "支付方式":
                normalized = _normalize_payment(str(values[idx]))
                if normalized != values[idx]:
                    values[idx] = normalized
                    stats["payment_normalized"] += 1
            elif label == "区域":
                normalized = _normalize_region(str(values[idx]))
                if normalized != values[idx]:
                    values[idx] = normalized
                    stats["region_normalized"] += 1

        record = {"values": values, "row": row_no, "flags": flags}
        cleaned.append(record)

    # 去重：有唯一键时按键保留字段最完整的一条；否则按整行去重
    if key_indices:
        kept: "OrderedDict[tuple, dict]" = OrderedDict()
        for record in cleaned:
            key = tuple(str(record["values"][i]) for i in key_indices)
            blanks = sum(1 for v in record["values"] if v in (None, ""))
            if key not in kept or blanks < kept[key]["blank_count"]:
                if key in kept:
                    stats["duplicates_removed"] += 1
                kept[key] = {**record, "blank_count": blanks}
            else:
                stats["duplicates_removed"] += 1
        cleaned = list(kept.values())
    else:
        seen = set()
        unique = []
        for record in cleaned:
            key = tuple(str(v) for v in record["values"])
            if key in seen:
                stats["duplicates_removed"] += 1
                continue
            seen.add(key)
            unique.append(record)
        cleaned = unique

    # 写明细表
    if detail_sheet in wb.sheetnames:
        del wb[detail_sheet]
    detail = wb.create_sheet(detail_sheet)
    extra = ["校验标记", "原始行号"]
    out_headers = headers + [h for h in extra if h not in headers]
    detail.append(out_headers)
    _style_header(detail, 1, len(out_headers))
    for record in cleaned:
        flags = "；".join(dict.fromkeys(record["flags"]))
        stats["flags"].update(dict.fromkeys(record["flags"], 1))
        detail.append(record["values"] + [flags, record["row"]])
    detail.freeze_panes = "A2"
    detail.auto_filter.ref = detail.dimensions
    _auto_width(detail)
    if date_idx is not None:
        letter = _col_letter(date_idx)
        for row in range(2, detail.max_row + 1):
            detail[f"{letter}{row}"].number_format = "yyyy-mm-dd"
    for idx in (amount_idx, price_idx):
        if idx is not None:
            letter = _col_letter(idx)
            for row in range(2, detail.max_row + 1):
                detail[f"{letter}{row}"].number_format = "#,##0.00"

    # 写清洗规则说明
    if rules_sheet in wb.sheetnames:
        del wb[rules_sheet]
    rules = wb.create_sheet(rules_sheet)
    rules.append(["序号", "清洗项", "规则说明", "处理数量"])
    _style_header(rules, 1, 4)
    filled_desc = "、".join(f"{k} {v} 处" for k, v in stats["filled"].items()) or "无"
    rule_rows = [
        ["1", "表头识别", f"跳过前 {stats['title_rows_skipped']} 行标题，以第 {header_row} 行为表头；空行不进入明细", stats["title_rows_skipped"]],
        ["2", "合并单元格", f"展开数据区 {stats['merged_ranges']} 个合并区域，用左上角值补齐", stats["merged_ranges"]],
        ["3", "去重", f"按 {'/'.join(headers[i] for i in key_indices) if key_indices else '整行'} 去重，保留字段最完整的一条", stats["duplicates_removed"]],
        ["4", "空值处理", f"文本缺失填“未知/未知客户/未分配”；数量、单价、销售额可互相反推；结果：{filled_desc}", sum(stats["filled"].values())],
        ["5", "日期规范化", "统一为 yyyy-mm-dd；无法解析的保留原文并标记", stats["date_normalized"]],
        ["6", "数值规范化", "去掉千分位、货币符号和单位后转数字", stats["numbers_normalized"]],
        ["7", "文本清洗", f"去除首尾空格/全角空格；支付方式统一 {stats['payment_normalized']} 处；区域去掉“区”后缀 {stats['region_normalized']} 处", stats["text_trimmed"]],
        ["8", "金额校验", f"数量×单价与销售额不一致 {stats['amount_mismatch']} 行，仅标记不改数", stats["amount_mismatch"]],
        ["9", "校验标记", "明细末尾“校验标记”列列出每行问题，便于人工复核", sum(stats["flags"].values())],
    ]
    for row in rule_rows:
        rules.append(row)
    for row in rules.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    _auto_width(rules, min_width=10, max_width=70)
    rules.freeze_panes = "A2"

    summary_name = ""
    chart_count = 0
    formulas = 0
    if not no_summary and amount_idx is not None and date_idx is not None:
        summary_name, chart_count, formulas = _build_summary(
            wb, detail, headers, date_idx, amount_idx, region_idx, customer_idx, order_idx, top
        )

    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    wb.calculation.calcMode = "auto"
    dst.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dst)

    return {
        "output": str(dst),
        "detail_sheet": detail_sheet,
        "rules_sheet": rules_sheet,
        "summary_sheet": summary_name,
        "rows_in": len(raw_rows),
        "rows_out": len(cleaned),
        "duplicates_removed": stats["duplicates_removed"],
        "date_normalized": stats["date_normalized"],
        "date_missing": stats["date_missing"],
        "date_invalid": stats["date_invalid"],
        "amount_mismatch": stats["amount_mismatch"],
        "filled": dict(stats["filled"]),
        "flags": dict(stats["flags"]),
        "charts": chart_count,
        "formulas": formulas,
    }


def _show_axes(chart) -> None:  # noqa: ANN001
    """确保坐标轴和刻度文字不被 Excel 自动隐藏。"""
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    chart.x_axis.tickLblPos = "nextTo"
    chart.y_axis.tickLblPos = "nextTo"
    chart.x_axis.majorTickMark = "out"
    chart.y_axis.majorTickMark = "out"


def _str_categories(chart, ref: str) -> None:  # noqa: ANN001
    """分类轴用字符串引用，否则 Excel 可能把文字月份当成空数字而不显示刻度。"""
    if chart.series:
        chart.series[0].cat = AxDataSource(strRef=StrRef(f=ref))


def _build_summary(wb, detail, headers, date_idx, amount_idx, region_idx, customer_idx, order_idx, top):  # noqa: ANN001
    """汇总表与看板：数值用 SUMIFS/COUNTIFS 公式，图表绑定汇总区，可随明细更新。"""
    name = detail.title
    last = detail.max_row
    date_ref = f"'{name}'!${_col_letter(date_idx)}$2:${_col_letter(date_idx)}${last}"
    amount_ref = f"'{name}'!${_col_letter(amount_idx)}$2:${_col_letter(amount_idx)}${last}"
    region_ref = f"'{name}'!${_col_letter(region_idx)}$2:${_col_letter(region_idx)}${last}" if region_idx is not None else None
    customer_ref = f"'{name}'!${_col_letter(customer_idx)}$2:${_col_letter(customer_idx)}${last}" if customer_idx is not None else None
    order_ref = f"'{name}'!${_col_letter(order_idx)}$2:${_col_letter(order_idx)}${last}" if order_idx is not None else None

    # 明细里取出聚合维度
    months: dict[tuple[int, int], float] = {}
    regions: Counter = Counter()
    customers: Counter = Counter()
    total_amount = 0.0
    for row in detail.iter_rows(min_row=2, values_only=True):
        amount = row[amount_idx] if amount_idx < len(row) else None
        amount = float(amount) if isinstance(amount, (int, float)) else 0.0
        total_amount += amount
        day = row[date_idx] if date_idx < len(row) else None
        if isinstance(day, datetime):
            day = day.date()
        if isinstance(day, date):
            key = (day.year, day.month)
            months[key] = months.get(key, 0.0) + amount
        if region_idx is not None and region_idx < len(row):
            regions[str(row[region_idx] or "未知")] += amount
        if customer_idx is not None and customer_idx < len(row):
            customers[str(row[customer_idx] or "未知客户")] += amount

    summary = wb.create_sheet("汇总数据")
    summary["A1"] = "销售数据汇总（公式随明细自动更新）"
    summary["A1"].font = TITLE_FONT
    summary.merge_cells("A1:B1")
    kpis = [
        ("全年销售额（元）", f"=SUM({amount_ref})", "#,##0.00"),
        ("有效记录", f"=COUNTA({order_ref})" if order_ref else f"=COUNTA({amount_ref})", "#,##0"),
        ("客户数", f'=SUMPRODUCT(({customer_ref}<>"")/COUNTIF({customer_ref},{customer_ref}&""))' if customer_ref else "", "#,##0"),
        ("客单价（元）", "=IFERROR(B3/B4,0)", "#,##0.00"),
        ("Top10 集中度", "=IFERROR(SUM(M4:M13)/B3,0)", "0.0%"),
    ]
    for offset, (label, formula, fmt) in enumerate(kpis):
        row = 3 + offset
        summary[f"A{row}"] = label
        summary[f"B{row}"] = formula
        summary[f"B{row}"].number_format = fmt
        summary[f"A{row}"].font = BODY_FONT
        summary[f"B{row}"].font = Font(name="微软雅黑", bold=True, size=11)

    # 月度
    summary["D1"] = "月度汇总"
    summary["D2"], summary["E2"], summary["F2"] = "月份", "销售额（元）", "订单数"
    for col in ("D", "E", "F"):
        cell = summary[f"{col}2"]
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
    month_items = sorted(months.items())
    for offset, ((year, month), _) in enumerate(month_items):
        row = 3 + offset
        label = f"{year}-{month:02d}"
        start = f"DATE({year},{month},1)"
        if month == 12:
            end = f"DATE({year + 1},1,1)"
        else:
            end = f"DATE({year},{month + 1},1)"
        summary[f"D{row}"] = label
        summary[f"E{row}"] = f'=SUMIFS({amount_ref},{date_ref},">="&{start},{date_ref},"<"&{end})'
        summary[f"F{row}"] = f'=COUNTIFS({date_ref},">="&{start},{date_ref},"<"&{end})'
        summary[f"E{row}"].number_format = "#,##0.00"

    # 区域
    summary["H1"] = "区域汇总"
    summary["H2"], summary["I2"], summary["J2"] = "区域", "销售额（元）", "占比"
    for col in ("H", "I", "J"):
        cell = summary[f"{col}2"]
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
    region_items = regions.most_common()
    for offset, (region, _) in enumerate(region_items):
        row = 3 + offset
        summary[f"H{row}"] = region
        summary[f"I{row}"] = f'=SUMIFS({amount_ref},{region_ref},H{row})' if region_ref else 0
        summary[f"J{row}"] = f"=IFERROR(I{row}/$B$3,0)"
        summary[f"I{row}"].number_format = "#,##0.00"
        summary[f"J{row}"].number_format = "0.0%"

    # Top N 客户
    summary["L1"] = f"Top{top} 客户"
    summary["L2"], summary["M2"], summary["N2"] = "客户名称", "销售额（元）", "占比"
    for col in ("L", "M", "N"):
        cell = summary[f"{col}2"]
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
    top_items = customers.most_common(top)
    for offset, (customer, _) in enumerate(top_items):
        row = 3 + offset
        summary[f"L{row}"] = customer
        summary[f"M{row}"] = f'=SUMIFS({amount_ref},{customer_ref},L{row})' if customer_ref else 0
        summary[f"N{row}"] = f"=IFERROR(M{row}/$B$3,0)"
        summary[f"M{row}"].number_format = "#,##0.00"
        summary[f"N{row}"].number_format = "0.0%"
    if top_items:
        summary["B7"] = f"=IFERROR(SUM(M3:M{2 + len(top_items)})/B3,0)"
    else:
        summary["B7"] = 0
    summary["B7"].number_format = "0.0%"
    summary["A16"] = "注：本表全部数值为公式，修改“清洗后明细”后会自动重算；图表绑定本表数据区。"
    summary["A16"].font = NOTE_FONT
    summary.column_dimensions["A"].width = 20
    summary.column_dimensions["B"].width = 18
    for col in ("D", "E", "F", "H", "I", "J", "L", "M", "N"):
        summary.column_dimensions[col].width = 15
    summary.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    summary.page_setup.orientation = "landscape"
    summary.page_setup.paperSize = summary.PAPERSIZE_A4
    summary.page_setup.fitToWidth = 1
    summary.page_setup.fitToHeight = 1
    summary.print_area = "A1:N20"

    # 看板
    board = wb.create_sheet("分析看板")
    board["A1"] = "销售数据分析看板"
    board["A1"].font = Font(name="微软雅黑", bold=True, size=18)
    board["A3"], board["B3"] = "全年销售额（万元）", "=ROUND('汇总数据'!B3/10000,2)"
    board["B3"].number_format = "#,##0.00"
    board["D3"], board["E3"] = "有效记录", "='汇总数据'!B4"
    board["G3"], board["H3"] = "客户数", "='汇总数据'!B5"
    board["J3"], board["K3"] = "Top10 集中度", "='汇总数据'!B7"
    board["K3"].number_format = "0.0%"
    for cell in ("B3", "E3", "H3", "K3"):
        board[cell].font = Font(name="微软雅黑", bold=True, size=14, color="1F4E79")
    for cell in ("A3", "D3", "G3", "J3"):
        board[cell].font = NOTE_FONT
    for col, width in {"A": 20, "B": 14, "D": 12, "E": 12, "G": 12, "H": 12, "J": 14, "K": 14}.items():
        board.column_dimensions[col].width = width
    board.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    board.page_setup.orientation = "portrait"
    board.page_setup.paperSize = board.PAPERSIZE_A4
    board.page_setup.fitToWidth = 1
    board.page_setup.fitToHeight = 1
    board.print_area = "A1:K58"

    charts = 0
    if month_items:
        chart = LineChart()
        chart.title = "月度销售额趋势"
        chart.y_axis.title = "销售额（元）"
        chart.x_axis.title = "月份"
        data = Reference(summary, min_col=5, min_row=2, max_row=2 + len(month_items))
        cats = Reference(summary, min_col=4, min_row=3, max_row=2 + len(month_items))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.y_axis.number_format = "#,##0"
        _str_categories(chart, f"'汇总数据'!$D$3:$D${2 + len(month_items)}")
        _show_axes(chart)
        chart.layout = Layout(manualLayout=ManualLayout(x=0.11, y=0.12, w=0.77, h=0.62))
        chart.height, chart.width = 7.5, 17
        chart.style = 12
        chart.legend = None
        chart.varyColors = False
        board.add_chart(chart, "A6")
        charts += 1
    if region_items:
        chart = PieChart()
        chart.title = "区域销售额占比"
        data = Reference(summary, min_col=9, min_row=2, max_row=2 + len(region_items))
        cats = Reference(summary, min_col=8, min_row=3, max_row=2 + len(region_items))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.dataLabels = DataLabelList()
        chart.dataLabels.showPercent = True
        chart.dataLabels.showCatName = True
        chart.dataLabels.showSerName = False
        chart.dataLabels.showVal = False
        chart.height, chart.width = 7.5, 17
        board.add_chart(chart, "A22")
        charts += 1
    if top_items:
        chart = BarChart()
        chart.type = "bar"
        chart.title = f"Top{top} 客户销售额"
        chart.y_axis.title = "客户"
        chart.x_axis.title = "销售额（元）"
        data = Reference(summary, min_col=13, min_row=2, max_row=2 + len(top_items))
        cats = Reference(summary, min_col=12, min_row=3, max_row=2 + len(top_items))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.x_axis.number_format = "#,##0"
        chart.y_axis.number_format = "#,##0"
        chart.x_axis.majorUnit = 200000
        chart.y_axis.majorUnit = 200000
        _str_categories(chart, f"'汇总数据'!$L$3:$L${2 + len(top_items)}")
        _show_axes(chart)
        chart.layout = Layout(manualLayout=ManualLayout(x=0.30, y=0.08, w=0.62, h=0.74))
        chart.height, chart.width = 8.5, 17
        chart.style = 10
        chart.legend = None
        board.add_chart(chart, "A40")
        charts += 1

    formulas = sum(1 for ws in (summary, board) for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
    return "汇总数据", charts, formulas


def write_spec(path: Path, spec_path: Path) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    wb = load_workbook(path) if path.exists() else Workbook()
    sheet_name = str(spec.get("sheet") or "Sheet1")
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.create_sheet(sheet_name)
    start = str(spec.get("start") or "A1")
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", start)
    if not match:
        raise ValueError(f"起始单元格格式不对：{start}")
    start_col = column_index_from_string(match.group(1).upper())
    start_row = int(match.group(2))
    rows = spec.get("rows") or []
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            ws.cell(start_row + r, start_col + c, value)
    cells = spec.get("cells") or {}
    for coord, value in cells.items():
        ws[coord] = value
    if spec.get("header", False) and rows:
        for c in range(len(rows[0])):
            cell = ws.cell(start_row, start_col + c)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")
    _auto_width(ws)
    wb.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return {"output": str(path), "sheet": sheet_name, "rows": len(rows), "cells": len(cells)}


def _snapshot(ws) -> list[tuple]:  # noqa: ANN001
    data = []
    for row in ws.iter_rows(values_only=True):
        data.append(tuple(v.isoformat() if isinstance(v, (datetime, date)) else v for v in row))
    return data


def validate_workbook(
    path: Path,
    *,
    original: Path | None,
    original_sheet: str | None,
    detail_sheet: str | None,
    rules_sheet: str | None,
    conclusion_sheet: str | None,
    min_rows: int,
    min_charts: int,
    min_formulas: int,
    min_rules: int,
    min_conclusion_chars: int,
    key_col: str | None,
    date_col: str | None,
    required_cols: list[str],
    max_date_missing: int,
) -> dict:
    wb = load_workbook(path, data_only=False)
    problems = []
    info: dict = {"file": str(path), "sheets": wb.sheetnames}
    if original is not None:
        src = load_workbook(original, data_only=True)
        source_name = original_sheet or ("销售明细" if "销售明细" in src.sheetnames else src.sheetnames[0])
        if source_name not in wb.sheetnames:
            problems.append(f"输出缺少原始工作表：{source_name}")
        elif _snapshot(src[source_name]) != _snapshot(wb[source_name]):
            problems.append(f"原始工作表「{source_name}」内容被改动")
        info["original_sheet_unchanged"] = not any("原始工作表" in p for p in problems)
    if detail_sheet:
        if detail_sheet not in wb.sheetnames:
            problems.append(f"缺少明细工作表：{detail_sheet}")
        else:
            ws = wb[detail_sheet]
            headers = [_text(c.value) for c in ws[1]]
            rows = list(ws.iter_rows(min_row=2, values_only=True))
            info["detail_rows"] = len(rows)
            if len(rows) < min_rows:
                problems.append(f"明细 {len(rows)} 行，少于 {min_rows}")
            if key_col and key_col in headers:
                idx = headers.index(key_col)
                keys = [r[idx] for r in rows if idx < len(r) and r[idx] not in (None, "")]
                duplicates = len(keys) - len(set(keys))
                info["duplicate_keys"] = duplicates
                if duplicates:
                    problems.append(f"明细仍有重复 {key_col} {duplicates} 个")
            missing = []
            for col in required_cols:
                if col not in headers:
                    missing.append(col)
                    continue
                idx = headers.index(col)
                blanks = sum(1 for r in rows if idx >= len(r) or r[idx] in (None, ""))
                info[f"blank_{col}"] = blanks
                if blanks:
                    problems.append(f"必填列「{col}」仍有 {blanks} 个空值")
            if date_col and date_col in headers:
                idx = headers.index(date_col)
                bad = sum(1 for r in rows if idx < len(r) and r[idx] not in (None, "") and not isinstance(r[idx], (datetime, date)))
                missing_dates = sum(1 for r in rows if idx >= len(r) or r[idx] in (None, ""))
                info["date_missing"] = missing_dates
                info["date_invalid"] = bad
                if bad:
                    problems.append(f"日期列「{date_col}」仍有 {bad} 个非日期值")
                if missing_dates > max_date_missing:
                    problems.append(f"日期缺失 {missing_dates} 行，超过 {max_date_missing}")
    if rules_sheet:
        if rules_sheet not in wb.sheetnames:
            problems.append(f"缺少规则说明工作表：{rules_sheet}")
        else:
            rules = sum(1 for row in wb[rules_sheet].iter_rows(min_row=2, values_only=True) if any(v not in (None, "") for v in row))
            info["rules"] = rules
            if rules < min_rules:
                problems.append(f"清洗规则 {rules} 条，少于 {min_rules}")
    if conclusion_sheet:
        if conclusion_sheet not in wb.sheetnames:
            problems.append(f"缺少结论工作表：{conclusion_sheet}")
        else:
            chars = sum(len(str(c.value)) for row in wb[conclusion_sheet].iter_rows() for c in row if c.value is not None)
            info["conclusion_chars"] = chars
            if chars < min_conclusion_chars:
                problems.append(f"结论 {chars} 字，少于 {min_conclusion_chars}")
    charts = []
    for ws in wb.worksheets:
        for chart in ws._charts:
            refs = 0
            for series in chart.series:
                val = series.val
                if val is not None and (
                    getattr(getattr(val, "numRef", None), "f", None)
                    or getattr(getattr(val, "strRef", None), "f", None)
                ):
                    refs += 1
            charts.append({"sheet": ws.title, "type": type(chart).__name__, "series": len(chart.series), "bound_series": refs})
    info["charts"] = charts
    if len(charts) < min_charts:
        problems.append(f"原生图表 {len(charts)} 个，少于 {min_charts}")
    unbounded = [c for c in charts if c["series"] and c["series"] != c["bound_series"]]
    if unbounded:
        problems.append(f"有 {len(unbounded)} 个图表未绑定数据区")
    formulas = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
    info["formulas"] = formulas
    if formulas < min_formulas:
        problems.append(f"公式 {formulas} 个，少于 {min_formulas}")
    return {"ok": not problems, **info, "problems": problems}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Excel 表格工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="查看工作表结构、表头、空值、重复和图表")
    p_inspect.add_argument("file")
    p_inspect.add_argument("--sample", type=int, default=5)
    p_inspect.add_argument("--json", action="store_true")

    p_clean = sub.add_parser("clean", help="清洗数据并生成明细、规则说明和汇总图表")
    p_clean.add_argument("input")
    p_clean.add_argument("output")
    p_clean.add_argument("--sheet")
    p_clean.add_argument("--header-row", type=int)
    p_clean.add_argument("--key-cols", default="", help="逗号分隔；默认自动找订单号")
    p_clean.add_argument("--date-cols", default="", help="逗号分隔；默认自动找日期列")
    p_clean.add_argument("--amount-col")
    p_clean.add_argument("--qty-col")
    p_clean.add_argument("--price-col")
    p_clean.add_argument("--top", type=int, default=10)
    p_clean.add_argument("--rules-sheet", default="清洗规则说明")
    p_clean.add_argument("--detail-sheet", default="清洗后明细")
    p_clean.add_argument("--no-summary", action="store_true")

    p_write = sub.add_parser("write", help="按 JSON 写入单元格/行")
    p_write.add_argument("file")
    p_write.add_argument("spec")

    p_validate = sub.add_parser("validate", help="交付前校验")
    p_validate.add_argument("file")
    p_validate.add_argument("--original")
    p_validate.add_argument("--original-sheet")
    p_validate.add_argument("--detail-sheet")
    p_validate.add_argument("--rules-sheet")
    p_validate.add_argument("--conclusion-sheet")
    p_validate.add_argument("--min-rows", type=int, default=0)
    p_validate.add_argument("--min-charts", type=int, default=0)
    p_validate.add_argument("--min-formulas", type=int, default=0)
    p_validate.add_argument("--min-rules", type=int, default=0)
    p_validate.add_argument("--min-conclusion-chars", type=int, default=0)
    p_validate.add_argument("--key-col")
    p_validate.add_argument("--date-col")
    p_validate.add_argument("--required-cols", default="")
    p_validate.add_argument("--max-date-missing", type=int, default=999999)

    args = parser.parse_args(argv)
    if args.command == "inspect":
        target = Path(args.file)
        info = inspect_delimited(target, args.sample) if target.suffix.lower() in (".csv", ".tsv") else inspect_workbook(target, args.sample)
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            if info.get("encoding"):
                print(f"encoding={info['encoding']} delimiter={info.get('delimiter')!r}")
            for sheet in info["sheets"]:
                flag = " [隐藏]" if sheet.get("hidden") else ""
                print(f"[{sheet['name']}]{flag} {sheet['rows']}x{sheet['cols']} 表头第 {sheet['header_row']} 行，数据 {sheet['data_rows']} 行，图表 {sheet['charts']}，公式 {sheet['formulas']}，重复 {sheet['duplicate_rows']}，批注 {len(sheet.get('comments') or [])}")
                print("  headers:", sheet["headers"])
                print("  blanks:", sheet["blanks"])
                if sheet["merged"]:
                    print("  merged:", sheet["merged"])
        return 0
    if args.command == "clean":
        result = clean_workbook(
            Path(args.input), Path(args.output),
            sheet=args.sheet, header_row=args.header_row,
            key_cols=[c.strip() for c in args.key_cols.split(",") if c.strip()],
            date_cols=[c.strip() for c in args.date_cols.split(",") if c.strip()],
            amount_col=args.amount_col, qty_col=args.qty_col, price_col=args.price_col,
            top=args.top, rules_sheet=args.rules_sheet, detail_sheet=args.detail_sheet,
            no_summary=args.no_summary,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "write":
        print(json.dumps(write_spec(Path(args.file), Path(args.spec)), ensure_ascii=False, indent=2))
        return 0
    result = validate_workbook(
        Path(args.file),
        original=Path(args.original) if args.original else None,
        original_sheet=args.original_sheet,
        detail_sheet=args.detail_sheet,
        rules_sheet=args.rules_sheet,
        conclusion_sheet=args.conclusion_sheet,
        min_rows=args.min_rows,
        min_charts=args.min_charts,
        min_formulas=args.min_formulas,
        min_rules=args.min_rules,
        min_conclusion_chars=args.min_conclusion_chars,
        key_col=args.key_col,
        date_col=args.date_col,
        required_cols=[c.strip() for c in args.required_cols.split(",") if c.strip()],
        max_date_missing=args.max_date_missing,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
