# -*- coding: utf-8 -*-
"""审计底稿评分器（历史三框架对比脚本，现默认仅评估 OpenHands）。

原用于三框架时期对 `三框架对比/审计底稿/最终` 下的 9 份 docx 做离线评分，
不重跑任务、不改产物；平台收敛为 OpenHands 单运行时后仍保留，便于对既有
审计底稿交付物做回归对比。核心评分函数同时被 `tests/unit/test_audit_score.py` 复用。

输出：
  - 对比结果/审计底稿评分.json
  - 对比结果/审计底稿评分报告.md

用法：
  python tools/audit_score.py
"""

from __future__ import annotations

import json
import math
import re
import statistics
import sys
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
for _extra in (ROOT, ROOT / "packages" / "core"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from agentplatform import quality  # noqa: E402

BASE = Path(r"D:\Users\Desktop\三框架对比")
FINAL = BASE / "审计底稿" / "最终"
AUDIT_ROOT = BASE / "审计底稿"
TEMPLATE = Path(r"D:\Users\Desktop\agent框架评测\kimemo\Template.v3.docx")
OUT_JSON = BASE / "对比结果" / "审计底稿评分.json"
OUT_MD = BASE / "对比结果" / "审计底稿评分报告.md"

# 平台现仅保留 OpenHands 单运行时；历史对比数据如需扫三框架可在此临时加回。
RUNTIMES = ("OpenHands",)
COMPANIES = ("招商证券", "西安奕材", "新世界发展")

# 质量分只评最终 docx；运行分只读运行记录元数据。综合分按“交付质量优先”：
# 质量 80% + 运行 20%，运行分中完成状态与工具可靠性合计 60%，耗时/token 各 10%。
# 这样完整但耗时较长的交付不会被运行分明显压低，同时仍保留对稳定性和成本的约束。
QUALITY_WEIGHT = 0.80
RUNTIME_WEIGHT = 0.20
_AUDIT_TARGET = quality.target("audit_sheet")
BODY_TARGET = int(_AUDIT_TARGET.get("min_body_cjk", 4500))
CITATION_TARGET = int(_AUDIT_TARGET.get("min_citations", 30))

# 关键财务事实（来源：2025 年报 / 2026 三季报）
FACTS = {
    "招商证券": [
        ("2025营业收入", 249.72e8, 0.001),
        ("2025归母净利润", 123.50e8, 0.001),
        ("2025经营现金流", -313.69e8, 0.005),
        ("2026Q3营业收入", 341.12e8, 0.001),
        ("2026Q3归母净利润", 172.82e8, 0.001),
        ("2026Q3总资产", 8164.74e8, 0.001),
    ],
    "西安奕材": [
        ("2025营业收入", 26.49e8, 0.001),
        ("2025归母净利润", -7.38e8, 0.005),
        ("2025总资产", 206.98e8, 0.001),
        ("2025归母净资产", 124.17e8, 0.001),
        ("2026Q3营业收入", 26.51e8, 0.001),
        ("2026Q3归母净利润", 1.51e8, 0.01),
    ],
    "新世界发展": [
        ("2025收入", 276.81e8, 0.001),
        ("2025股东应占亏损", -163.02e8, 0.002),
        ("2025总资产", 4202.65e8, 0.001),
        ("2025综合债务净额", 1201.13e8, 0.001),
        ("2025现金", 258.57e8, 0.001),
        ("净负债比率", 58.1, 0.01),
    ],
}

UNIT = {
    "亿": 1e8, "亿元": 1e8, "亿港元": 1e8, "億": 1e8, "億元": 1e8, "億港元": 1e8,
    "万": 1e4, "万元": 1e4, "万港元": 1e4, "萬": 1e4, "萬元": 1e4, "萬港元": 1e4,
    "百万": 1e6, "百萬": 1e6, "百万元": 1e6, "百萬港元": 1e6, "百万港元": 1e6,
    "千": 1e3, "千港元": 1e3, "元": 1, "港元": 1, "%": 1,
}

# 评分主题：id、名称、关键词、是否计划功能、满分明细阈值
TOPICS = [
    ("business", "主要业务与产品", ["主要业务", "主要产品", "业务板块", "经营范围", "主要業務", "主要產品"], False, 80, 1.5),
    ("model", "经营模式", ["经营模式", "采购模式", "销售模式", "盈利模式", "经营策略", "管理模式", "运营模式", "經營模式"], False, 60, 1.5),
    ("position", "市场地位与竞争优势", ["市场地位", "竞争优势", "竞争劣势", "业绩驱动", "市場地位", "競爭優勢", "競爭劣勢", "業績驅動"], False, 80, 1.5),
    ("noncore", "新增非主营业务", ["新增重要非主营业务", "非主营业务", "新增重要非主營業務", "非主營業務"], False, 20, 1.0),
    ("core", "核心竞争力", ["核心竞争力", "核心競爭力"], False, 60, 1.5),
    ("events", "重大事项", ["重大事项", "重大事件", "重大事項"], False, 50, 1.5),
    ("procedures", "已实施程序", ["已实施的程序", "已实施程序", "阅读被审计单位的公开信息", "证券交易活动", "已實施的程序", "已實施程序", "證券交易活動"], False, 40, 1.0),
    ("holders", "主要持股情况", ["主要持股", "控股股东", "前十大股东", "持股比例", "控股股東", "前十大股東", "持股比例"], False, 50, 1.0),
    ("industry", "所处行业", ["所处的行业", "所属行业", "行业为", "行业分类", "行業", "所處行業"], False, 40, 1.0),
    ("industry_dev", "行业发展与竞争", ["行业发展", "竞争环境", "技术发展", "行业趋势", "行業發展", "競爭環境", "技術發展"], False, 60, 1.0),
    ("accounting", "会计准则变动", ["会计准则", "会计政策", "會計準則", "會計政策"], False, 15, 0.5),
    ("regulation", "行业监管变化", ["行业监管", "监管环境", "监管政策", "监管变化", "行業監管", "監管環境", "監管政策"], False, 50, 1.0),
    ("external", "外部因素", ["外部因素", "宏观经济", "总体经济", "利率", "汇率", "宏觀經濟", "總體經濟", "匯率"], False, 50, 1.0),
    ("governance", "治理架构", ["治理架构", "治理结构", "董事会", "监事会", "股东会", "治理架構", "董事會", "監事會", "股東會"], False, 60, 1.0),
    ("management", "董监高信息", ["董事、监事及高级管理人员", "董事、监事", "高级管理人员", "董事、監事及高級管理人員", "高級管理人員"], False, 50, 1.0),
    ("assets", "资产负债分析", ["资产负债", "资产总额", "总资产", "資產負債", "資產總額", "總資產"], False, 60, 1.5),
    ("tiangang_fin", "天罡资产负债/现金流", ["天罡1", "天罡2", "天罡中的资产", "累计现金流量分析", "天罡未返回", "天罡系统", "天罡系統", "累計現金流量分析"], False, 30, 0.8),
    ("subsidiaries", "并表范围与子公司", ["并表", "合并范围", "重要子公司", "合营企业", "联营企业", "並表", "合併範圍", "合營企業", "聯營企業"], False, 60, 1.5),
    ("structured", "结构化主体", ["结构化主体", "結構化主體"], True, 20, 0.5),
    ("investment", "投资状况", ["投资状况", "长期股权投资", "交易性金融资产", "投资活动", "投資狀況", "長期股權投資", "交易性金融資產", "投資活動"], True, 40, 0.8),
    ("goodwill", "商誉与业绩承诺", ["商誉", "业绩承诺", "商譽", "業績承諾"], False, 20, 0.5),
    ("disposal", "重大资产出售", ["重大资产", "股权出售", "资产出售", "重大资产和股权出售", "重大資產", "股權出售", "資產出售"], False, 20, 0.5),
    ("consolidation", "合并范围变化", ["合并范围", "合并报表范围", "合併範圍", "合併報表範圍"], False, 30, 1.0),
    ("related", "关联交易", ["关联交易", "关联方", "關聯交易", "關聯方"], False, 40, 1.5),
    ("overseas", "海外业务", ["海外业务", "境外业务", "境外资产", "国际化", "海外業務", "境外業務", "境外資產"], False, 30, 1.0),
    ("main_business", "主营业务分析", ["主营业务分析", "分部收入", "营业收入", "主營業務分析", "分部收入", "營業收入"], False, 60, 1.5),
    ("suppliers", "供应商与客户", ["供应商", "客户", "前五名", "集中度", "供應商", "客戶", "集中度"], False, 50, 1.0),
    ("suspicious", "可疑交易", ["可疑交易"], True, 20, 0.5),
    ("risks", "经营风险", ["经营风险", "风险因素", "市场风险", "信用风险", "流动性风险", "風險", "風險因素", "市場風險", "信用風險", "流動性風險"], False, 80, 1.5),
    ("sentiment", "舆情与重大变化", ["舆情", "媒体报道", "重大变化", "輿情", "媒體報道", "重大變化"], True, 20, 0.5),
    ("continuity", "往年持续事项", ["持续事项", "以前年度", "上年年报", "持續事項", "上年年報"], False, 40, 1.0),
    ("analysis", "分析程序", ["分析程序", "程序设计", "截止性测试", "分析性复核", "分析程序", "程序設計", "截止性測試", "分析性複核"], False, 50, 1.5),
    ("statements", "财务三表", ["财务三表", "资产负债表", "利润表", "现金流量表", "三表", "財務三表", "資產負債表", "利潤表", "現金流量表"], False, 40, 1.0),
    ("fraud", "舞弊风险因素", ["舞弊风险因素", "舞弊风险", "舞弊風險因素", "舞弊風險"], False, 50, 1.5),
    ("account_feature", "科目类特征", ["科目类特征", "认定层次", "科目類特徵", "認定層次"], False, 30, 0.8),
    ("means_feature", "手段类特征", ["手段类特征", "财务报表层次", "手段類特徵", "財務報表層次"], False, 30, 0.8),
    ("web_regulation", "联网搜索监管变化", ["联网搜索", "公开信息的分析", "聯網搜索", "公開信息的分析"], True, 20, 0.5),
]

CRITICAL = ("business", "industry", "governance", "assets", "risks", "fraud", "analysis", "related")
DEPTH = ("industry_dev", "external", "risks", "fraud", "analysis", "governance", "related", "overseas", "management")

STATUS_SCORE = {"filled": 1.0, "partial": 0.7, "pending": 0.45, "brief": 0.4, "missing": 0.0}


# ---------------------------------------------------------------- 基础工具

def norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").replace("（", "(").replace("）", ")")
                  .replace("：", ":").replace("，", ",").replace("；", ";")
                  .replace("“", '"').replace("”", '"'))


def cjk_len(s: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", s or ""))


def ramp(value: float, full_lo: float, full_hi: float, zero_lo: float, zero_hi: float) -> float:
    if value is None:
        return 0.0
    value = float(value)
    if full_lo <= value <= full_hi:
        return 1.0
    if zero_lo < value < full_lo:
        return max(0.0, (value - zero_lo) / (full_lo - zero_lo))
    if full_hi < value < zero_hi:
        return max(0.0, (zero_hi - value) / (zero_hi - full_hi))
    return 0.0


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def up(value: float, zero: float, full: float) -> float:
    """单调递增：value<=zero 得 0，>=full 得 1。"""
    if value is None:
        return 0.0
    if full <= zero:
        return 1.0 if value >= full else 0.0
    return clamp((float(value) - zero) / (full - zero))


def numbers_with_units(text: str, default_unit: str = "") -> list[tuple[float, str, str, int]]:
    out = []
    text = (text or "").replace("，", ",").replace("．", ".")
    pattern = r"(-?\d[\d,]*(?:\.\d+)?)\s*(亿元|亿港元|億港元|億元|百万港元|百萬港元|百万元|百萬元|百万|百萬|万元|萬港元|萬元|万港元|千港元|亿|億|万|萬|千|元|港元|%)?"
    for m in re.finditer(pattern, text):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = m.group(2) or default_unit
        out.append((value * UNIT.get(unit, 1), unit, m.group(0), m.start()))
    return out


_UNIT_GROUPS = {
    "百万港元": ("百万港元", "百萬港元", "百万元", "百萬元", "百万", "百萬"),
    "亿港元": ("亿港元", "億港元", "亿元", "億元", "亿", "億"),
    "万元": ("万元", "萬元", "万", "萬"),
    "千港元": ("千港元", "千元", "千"),
}


def default_unit(text: str) -> str:
    """按出现次数选出文档的主单位，兼容简繁体与港元写法。"""
    counts = {unit: sum(text.count(token) for token in tokens) for unit, tokens in _UNIT_GROUPS.items()}
    unit, count = max(counts.items(), key=lambda item: item[1])
    return unit if count > 0 else ""


def fact_hits(text: str, company: str, tol: float | None = None) -> list[dict]:
    unit = default_unit(text)
    numbers = numbers_with_units(text, unit)
    result = []
    for name, expected, fact_tol in FACTS[company]:
        tolerance = fact_tol if tol is None else tol
        hit = None
        hit_pos = -1
        for value, _unit, raw, pos in numbers:
            if expected == 0:
                continue
            if abs(value - expected) / abs(expected) <= tolerance:
                hit = raw
                hit_pos = pos
                break
            if expected < 0 and abs(abs(value) - abs(expected)) / abs(expected) <= tolerance:
                hit = raw
                hit_pos = pos
                break
        result.append({"fact": name, "expected": expected, "hit": hit is not None,
                       "evidence": hit or "", "pos": hit_pos})
    return result


def fact_citation_ratio(full_text: str, facts: list[dict]) -> float:
    """关键数字附近是否有页码或来源标注；比单纯数引用条数更贴近可追溯性。"""
    hits = [fact for fact in facts if fact.get("hit")]
    if not hits:
        return 0.0
    covered = 0
    for fact in hits:
        pos = fact.get("pos")
        if not isinstance(pos, int) or pos < 0:
            evidence = str(fact.get("evidence") or "")
            pos = full_text.find(evidence) if evidence else -1
        if pos < 0:
            continue
        window = full_text[max(0, pos - 120):pos + 180]
        if citation_count(window) or "数据来源" in window or "資料來源" in window:
            covered += 1
    return covered / len(hits)


# ---------------------------------------------------------------- 模板

def load_template():
    doc = Document(str(TEMPLATE))
    paras = [p.text.strip() for p in doc.paragraphs]
    headings = {p.text.strip() for p in doc.paragraphs if p.text.strip() and p.style.name.startswith("Heading")}
    static = [p.text.strip() for p in doc.paragraphs
              if p.text.strip() and "【" not in p.text and not p.style.name.startswith("Heading")]
    tables = []
    for table in doc.tables:
        tables.append([[cell.text.strip() for cell in row.cells] for row in table.rows])
    section = doc.sections[0]
    layout = {
        "page": (round(section.page_width.cm, 2), round(section.page_height.cm, 2)),
        "margins": tuple(round(x.cm, 2) for x in (section.top_margin, section.bottom_margin,
                                                  section.left_margin, section.right_margin)),
    }
    return {
        "paras": paras,
        "headings": headings,
        "static": static,
        "static_norm": [norm(s) for s in static],
        "tables": tables,
        "layout": layout,
    }


def is_label_like(text: str, tpl: dict) -> bool:
    t = text.strip()
    n = norm(t)
    if n in tpl["static_norm"] or t in tpl["headings"]:
        return True
    if cjk_len(t) <= 32 and (t.endswith("：") or t.endswith(":")):
        return True
    if re.match(r"^[（(]?\d+(?:\.\d+)?[）).、]", t) and cjk_len(t) <= 36:
        return True
    return False


def after_colon(text: str) -> str:
    for sep in ("：", ":"):
        if sep in text:
            return text.rsplit(sep, 1)[1].strip()
    return ""


# ---------------------------------------------------------------- 主题覆盖

def topic_region(texts: list[str], tpl: dict, keywords: list[str], idx: int) -> str:
    """取出关键词所在的字段区域：标签后的正文可能隔了若干小标题，向下多看几段。

    遇到模板标题就停，避免把下一章节的内容算进当前主题；纯标签段落只跳过，
    已经收集到内容后再遇到空标签则停止。
    """
    base = after_colon(texts[idx])
    if not is_label_like(texts[idx], tpl):
        return texts[idx]
    parts = [base] if base else []
    for j in range(idx + 1, min(len(texts), idx + 7)):
        nxt = texts[j]
        if not nxt:
            continue
        if nxt in tpl["headings"]:
            break
        if is_label_like(nxt, tpl):
            extra = after_colon(nxt)
            if extra:
                parts.append(extra)
            elif parts:
                break
            continue
        parts.append(nxt)
        if cjk_len("\n".join(parts)) >= 160:
            break
    return "\n".join(parts).strip() or base


def classify_region(region: str, min_cjk: int) -> tuple[str, int]:
    c = cjk_len(region)
    if c == 0 and not region.strip():
        return "missing", 0
    pending = "待补充" in region
    leftover = re.sub(r"待补充[（(][^）)]{0,120}[）)]", "", region)
    leftover = leftover.replace("待补充", "")
    left = cjk_len(leftover)
    if left >= min_cjk:
        return "filled", c
    if left >= 6:
        return "partial", c
    if pending:
        return "pending", c
    if re.search(r"^[\s□☐√✓■]*(?:无|不适用|未发生|没有)", leftover.strip()):
        return "brief", c
    if c >= max(8, min_cjk // 3):
        return "brief", c
    return "missing", c


def score_topics(texts: list[str], tpl: dict) -> dict:
    topics = {}
    for tid, name, keywords, planned, min_cjk, weight in TOPICS:
        best = ("missing", 0, "", "")
        best_score = -1
        for i, text in enumerate(texts):
            if not any(k in text for k in keywords):
                continue
            region = topic_region(texts, tpl, keywords, i)
            status, cjk = classify_region(region, min_cjk)
            s = STATUS_SCORE[status] * 100 + min(cjk, 300)
            if s > best_score:
                best_score = s
                best = (status, cjk, region[:160], norm(region))
        topics[tid] = {
            "name": name,
            "planned": planned,
            "weight": weight,
            "status": best[0],
            "cjk": best[1],
            "evidence": best[2],
            "region_key": best[3],
        }
    required = [t for t in topics.values() if not t["planned"]]
    total_weight = sum(t["weight"] for t in required)
    coverage = sum(t["weight"] * STATUS_SCORE[t["status"]] for t in required) / total_weight if total_weight else 0.0
    addressed = sum(1 for t in required if t["status"] != "missing") / len(required) if required else 0.0
    substantive = sum(1 for t in required if t["status"] in ("filled", "partial")) / len(required) if required else 0.0
    critical = [topics[t] for t in CRITICAL]
    # 关键章节按实质状态加权：pending/brief 不再等同于已覆盖
    critical_score = statistics.fmean(STATUS_SCORE[t["status"]] for t in critical)
    # 同一段正文可能同时命中多个主题关键词；详细度按去重后的区域计算，避免重复计分
    seen_regions: set[str] = set()
    detail_values: list[int] = []
    long_topics = 0
    for item in required:
        if item["status"] not in ("filled", "partial"):
            continue
        key = item.get("region_key") or norm(item["evidence"])
        if key in seen_regions:
            continue
        seen_regions.add(key)
        detail_values.append(item["cjk"])
        long_topics += 1 if item["cjk"] >= 120 else 0
    for item in topics.values():
        item.pop("region_key", None)
    return {
        "topics": topics,
        "required_coverage": coverage,
        "addressed_rate": addressed,
        "substantive_rate": substantive,
        "critical_coverage": critical_score,
        "avg_topic_detail": statistics.fmean(detail_values) if detail_values else 0.0,
        "long_topics": long_topics,
        "filled_topics": sum(1 for t in required if t["status"] == "filled"),
        "partial_topics": sum(1 for t in required if t["status"] == "partial"),
        "pending_topics": sum(1 for t in required if t["status"] == "pending"),
        "brief_topics": sum(1 for t in required if t["status"] == "brief"),
        "missing_topics": sum(1 for t in required if t["status"] == "missing"),
    }


# ---------------------------------------------------------------- 文档指标

def doc_texts(doc) -> tuple[list[str], list[str]]:
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    cells = [cell.text.strip() for table in doc.tables for row in table.rows
             for cell in row.cells if cell.text.strip()]
    return paras, cells


def content_body(paras: list[str], tpl: dict) -> list[str]:
    body = []
    for text in paras:
        n = norm(text)
        if n in tpl["static_norm"] or text in tpl["headings"]:
            continue
        body.append(text)
    return body


def citation_count(text: str) -> int:
    patterns = [
        r"第\s*\d+(?:\s*[-–~至]\s*\d+)?\s*页",
        r"[pP]\.?\s*\d+(?:\s*[-–~]\s*\d+)?",
        r"頁\s*\d+",
    ]
    return sum(len(re.findall(p, text)) for p in patterns)


def heading_stats(doc, tpl: dict) -> dict:
    out_heads = [p.text.strip() for p in doc.paragraphs
                 if p.text.strip() and p.style.name.startswith("Heading")]
    out_norm = [norm(h) for h in out_heads]
    matched = 0
    for h in tpl["headings"]:
        hn = norm(h)
        if any(hn in on or (len(on) >= 8 and on in hn) for on in out_norm):
            matched += 1
    extra = []
    tpl_norm = [norm(h) for h in tpl["headings"]]
    for h in out_heads:
        hn = norm(h)
        if any(hn in tn or (len(tn) >= 8 and tn in hn) for tn in tpl_norm):
            continue
        extra.append(h)
    return {
        "template_total": len(tpl["headings"]),
        "matched": matched,
        "ratio": matched / len(tpl["headings"]) if tpl["headings"] else 1.0,
        "extra": len(extra),
        "extra_samples": extra[:5],
    }


def static_stats(paras: list[str], tpl: dict) -> dict:
    joined = "\n".join(paras)
    found = 0
    missing = []
    for text in tpl["static"]:
        n = norm(text)
        if len(n) < 8:
            continue
        if n in norm(joined):
            found += 1
        else:
            missing.append(text[:60])
    total = sum(1 for s in tpl["static"] if len(norm(s)) >= 8)
    return {"total": total, "found": found, "ratio": found / total if total else 1.0,
            "missing_samples": missing[:5]}


def table_stats(doc, tpl: dict) -> dict:
    out_tables = doc.tables
    expected = tpl["tables"]
    if len(expected) == 1:
        if len(out_tables) != 1:
            return {"score": 0.0, "count": len(out_tables), "detail": "表格数量不符"}
        out = [[cell.text.strip() for cell in row.cells] for row in out_tables[0].rows]
        exp = expected[0]
        if len(out) != len(exp) or len(out[0]) != len(exp[0]):
            return {"score": 0.4, "count": 1, "detail": "表格行列不符"}
        header_ok = all(norm(out[0][i]) == norm(exp[0][i]) for i in range(len(exp[0])))
        return {"score": 1.0 if header_ok else 0.7, "count": 1,
                "detail": "表头保留" if header_ok else "表头有差异"}
    return {"score": 1.0 if len(out_tables) == len(expected) else 0.5,
            "count": len(out_tables), "detail": "模板无表格"}


def layout_stats(doc, tpl: dict) -> float:
    try:
        section = doc.sections[0]
        page = (round(section.page_width.cm, 2), round(section.page_height.cm, 2))
        margins = tuple(round(x.cm, 2) for x in (section.top_margin, section.bottom_margin,
                                                  section.left_margin, section.right_margin))
        checks = [page == tpl["layout"]["page"], margins == tpl["layout"]["margins"]]
        return sum(1 for c in checks if c) / len(checks)
    except Exception:
        return 0.0


def hygiene_stats(doc, paras: list[str], tpl: dict) -> dict:
    text = "\n".join(paras) + "\n" + "\n".join(cell.text for table in doc.tables
                                               for row in table.rows for cell in row.cells)
    placeholders = len(re.findall(r"【[^【】\n]{1,120}】", text))
    duplicate_plan = len(re.findall(r"（计划9月份上线）\s*（计划9月份上线）", text))
    repeated = 0
    seen = {}
    for p in paras:
        k = norm(p)
        if len(k) >= 20:
            seen[k] = seen.get(k, 0) + 1
    repeated = sum(c - 1 for c in seen.values() if c > 1)
    checkbox_questions = len(re.findall(r"选项：", text))
    checkmarks = len(re.findall(r"[☑✓√■]", text))
    checkbox_score = 1.0 if checkbox_questions == 0 else clamp(
        0.2 + 0.8 * min(1.0, checkmarks / max(1, checkbox_questions)))
    residue = len(re.findall(r"（AI回答）[^\n]{0,40}请详细填写|【请详细填写】|请记录已实施的程序】", text))
    vague_refs = len(re.findall(r"已在上文填写|见上文填写|同上|参见上文|详见上文", text))
    return {
        "placeholders": placeholders,
        "duplicate_plan": duplicate_plan,
        "repeated": repeated,
        "checkbox_questions": checkbox_questions,
        "checkmarks": checkmarks,
        "checkbox_score": checkbox_score,
        "residue": residue,
        "vague_refs": vague_refs,
        "score": (
            (1.0 if placeholders == 0 else 0.0) * 0.30 +
            (1.0 if duplicate_plan == 0 else 0.0) * 0.10 +
            (1.0 if repeated <= max(1, len(paras) * 0.02) else 0.3) * 0.15 +
            checkbox_score * 0.20 +
            (1.0 if residue == 0 else 0.0) * 0.15 +
            (1.0 if vague_refs == 0 else 0.0) * 0.10
        ),
    }


# ---------------------------------------------------------------- 评分

def score_doc(runtime: str, company: str, docx_path: Path, tpl: dict) -> dict:
    doc = Document(str(docx_path))
    paras, cells = doc_texts(doc)
    full_text = "\n".join(paras) + "\n" + "\n".join(cells)
    body = content_body(paras, tpl)
    body_text = "\n".join(body) + "\n" + "\n".join(cells)
    body_cjk = sum(cjk_len(p) for p in body) + sum(cjk_len(c) for c in cells)

    topics = score_topics(paras, tpl)
    facts = fact_hits(full_text, company)
    fact_score = sum(1 for f in facts if f["hit"]) / len(facts)
    citations = citation_count(full_text)
    citation_coverage = up(citations, 4, CITATION_TARGET)
    fact_citation = fact_citation_ratio(full_text, facts)
    citation_score = (4 * citation_coverage + 2 * fact_citation) / 6

    depth_score = statistics.fmean([STATUS_SCORE[topics["topics"][t]["status"]] for t in DEPTH])

    pending_positions = [m.start() for m in re.finditer(r"待补充", full_text)]
    pending_all = len(pending_positions)
    reason_words = ("天罡", "未返回", "未披露", "未获取", "未提供", "计划", "系统", "暂未", "不适用",
                    "无法", "上线", "附注", "财报", "年报", "季报", "不可用", "需")
    pending_reasoned = sum(1 for pos in pending_positions
                           if any(w in full_text[max(0, pos - 40):pos + 60] for w in reason_words))
    pending_bare = max(0, pending_all - pending_reasoned)
    pending_policy = 1.0 if pending_all == 0 else clamp(
        0.35 + 0.65 * (pending_reasoned / pending_all) - 0.2 * (pending_bare / pending_all))

    # 详细度
    avg_detail = ramp(topics["avg_topic_detail"], 100, 350, 30, 500)
    long_topics = up(topics["long_topics"], 6, 18)
    numeric_tokens = len(re.findall(r"\d[\d,]*(?:\.\d+)?", body_text))
    numeric_richness = up(numeric_tokens / max(1, body_cjk) * 1000, 20, 60)
    risk_items = 0
    for p in body:
        if any(k in p for k in ("风险", "風險", "减值", "減值", "舞弊")):
            items = re.findall(r"(?:[（(]\d{1,2}[）)]|\d{1,2}[、.)）]|[①-⑩])", p)
            risk_items += max(1, len(items))
    risk_detail = up(risk_items, 4, 10)
    analysis_paras = [p for p in body if any(k in p for k in ("收入", "利润", "资产", "毛利", "减值", "现金流"))]
    quantified = sum(1 for p in analysis_paras if re.search(r"\d", p)) / len(analysis_paras) if analysis_paras else 0.0
    quantified_score = up(quantified, 0.4, 0.8)

    # 格式
    heads = heading_stats(doc, tpl)
    statics = static_stats(paras, tpl)
    tables = table_stats(doc, tpl)
    layout = layout_stats(doc, tpl)
    hygiene = hygiene_stats(doc, paras, tpl)
    heading_score = clamp(heads["ratio"] - min(0.6, heads["extra"] * 0.03))
    static_score = statics["ratio"]

    # 汇总：只评 docx 自身，不关联填写说明、运行记录或中间产物
    completeness = (
        14 * topics["required_coverage"] +
        9 * topics["critical_coverage"] +
        7 * topics["substantive_rate"] +
        5 * up(body_cjk, 2000, BODY_TARGET)
    )
    quality = (
        14 * fact_score +
        8 * citation_score +
        7 * depth_score +
        6 * pending_policy
    )
    detail = (
        6 * avg_detail +
        5 * long_topics +
        4 * numeric_richness +
        3 * risk_detail +
        2 * quantified_score
    )
    format_score = (
        3 * heading_score +
        2 * static_score +
        2 * tables["score"] +
        1 * layout +
        2 * hygiene["score"]
    )
    total = completeness + quality + detail + format_score

    return {
        "runtime": runtime,
        "company": company,
        "docx": str(docx_path),
        "total": round(total, 2),
        "dimensions": {
            "completeness": round(completeness, 2),
            "quality": round(quality, 2),
            "detail": round(detail, 2),
            "format": round(format_score, 2),
        },
        "metrics": {
            "body_cjk": body_cjk,
            "paragraphs": len(paras),
            "tables": len(doc.tables),
            "citations": citations,
            "numeric_tokens": numeric_tokens,
            "pending": pending_all,
            "pending_reasoned": pending_reasoned,
            "pending_bare": pending_bare,
            "placeholders": hygiene["placeholders"],
            "facts_hit": sum(1 for f in facts if f["hit"]),
            "facts_total": len(facts),
            "required_coverage": round(topics["required_coverage"], 3),
            "critical_coverage": round(topics["critical_coverage"], 3),
            "addressed_rate": round(topics["addressed_rate"], 3),
            "substantive_rate": round(topics["substantive_rate"], 3),
            "avg_topic_detail": round(topics["avg_topic_detail"], 1),
            "long_topics": topics["long_topics"],
            "filled_topics": topics["filled_topics"],
            "partial_topics": topics["partial_topics"],
            "pending_topics": topics["pending_topics"],
            "brief_topics": topics["brief_topics"],
            "missing_topics": topics["missing_topics"],
            "risk_items": risk_items,
            "quantified_ratio": round(quantified, 3),
            "checkbox_questions": hygiene["checkbox_questions"],
            "checkmarks": hygiene["checkmarks"],
            "duplicate_plan": hygiene["duplicate_plan"],
            "repeated": hygiene["repeated"],
            "vague_refs": hygiene["vague_refs"],
            "extra_headings": heads["extra"],
            "static_ratio": round(statics["ratio"], 3),
        },
        "parts": {
            "fact_score": round(fact_score, 3),
            "citation_score": round(citation_score, 3),
            "citation_coverage": round(citation_coverage, 3),
            "fact_citation": round(fact_citation, 3),
            "depth_score": round(depth_score, 3),
            "pending_policy": round(pending_policy, 3),
            "avg_detail": round(avg_detail, 3),
            "long_topics": round(long_topics, 3),
            "numeric_richness": round(numeric_richness, 3),
            "risk_detail": round(risk_detail, 3),
            "quantified": round(quantified_score, 3),
            "heading": round(heading_score, 3),
            "static": round(static_score, 3),
            "table": tables["score"],
            "layout": layout,
            "hygiene": round(hygiene["score"], 3),
        },
        "facts": facts,
        "topics": topics["topics"],
        "heading_detail": heads,
        "static_missing": statics["missing_samples"],
        "table_detail": tables["detail"],
    }


# ---------------------------------------------------------------- 运行分

RUNTIME_STATUS = {"done": 1.0, "needs_fix": 0.6, "paused": 0.5, "cancelled": 0.3, "error": 0.1}


def load_run_records() -> list[dict]:
    """加载审计底稿目录下所有运行 summary；只取元数据，不读中间产物内容。"""
    records: list[dict] = []
    if not AUDIT_ROOT.is_dir():
        return records
    for path in sorted(AUDIT_ROOT.rglob("summary.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 单个损坏记录不影响其余评分
            continue
        if not isinstance(data, dict) or not data.get("runtime") or not data.get("company"):
            continue
        data["_path"] = str(path)
        records.append(data)
    return records


def _has_artifact(record: dict, name: str, size: int | None = None) -> bool:
    for item in record.get("artifacts") or []:
        if not isinstance(item, dict) or str(item.get("name") or "") != name:
            continue
        if size is None:
            return True
        try:
            if int(item.get("size") or 0) == int(size):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _latest(records: list[dict]) -> dict:
    return max(records, key=lambda item: str(item.get("finished_at") or ""))


def select_run_record(records: list[dict], runtime: str, company: str, docx_path: Path) -> tuple[dict | None, str]:
    """给最终 docx 找对应运行记录：优先产物同名且大小一致，其次同名，最后取最近一次有指标的运行。"""
    target = runtime.lower()
    candidates = [
        item for item in records
        if str(item.get("runtime") or "").lower() == target and item.get("company") == company
    ]
    if not candidates:
        return None, "missing"
    size = docx_path.stat().st_size
    with_metrics = [
        item for item in candidates
        if item.get("wall_seconds") is not None and item.get("total_tokens") is not None
    ]
    exact = [item for item in with_metrics if _has_artifact(item, docx_path.name, size)]
    if exact:
        return _latest(exact), "exact"
    named = [item for item in with_metrics if _has_artifact(item, docx_path.name)]
    if named:
        return _latest(named), "name"
    if with_metrics:
        return _latest(with_metrics), "fallback"
    return _latest(candidates), "missing_metrics"


def score_runtime(record: dict | None) -> dict:
    """运行分 100：完成状态 30、工具成功率 30、产物整洁 20、耗时 10、token 效率 10。"""
    if not record:
        return {
            "score": 0.0,
            "dimensions": {"status": 0.0, "speed": 0.0, "tokens": 0.0, "tools": 0.0, "clean": 0.0},
            "metrics": {},
            "record": None,
        }
    kinds = record.get("kinds") if isinstance(record.get("kinds"), dict) else {}
    artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), list) else []
    root_artifacts = [
        item for item in artifacts
        if isinstance(item, dict)
        and "/" not in str(item.get("name") or "")
        and not str(item.get("name") or "").startswith("inbox")
    ]
    status = str(record.get("status") or "error").lower()
    status_score = RUNTIME_STATUS.get(status, 0.2)

    wall = record.get("wall_seconds")
    speed = 0.0 if wall is None else 1.0 - up(float(wall), 900, 5400)
    tokens = record.get("total_tokens")
    token_score = 0.0 if tokens is None else 1.0 - up(float(tokens), 400_000, 6_000_000)

    calls = int(kinds.get("tool_call") or 0)
    results = int(kinds.get("tool_result") or 0)
    errors = int(kinds.get("error") or 0)
    if calls > 0:
        completion = clamp(results / calls)
        error_rate = clamp(errors / calls)
        tool_score = up(completion, 0.75, 0.98) * (1.0 - min(0.4, error_rate * 1.5))
    else:
        tool_score = 0.5

    clean = 1.0 - up(len(root_artifacts), 8, 30)
    score = (
        30 * status_score + 30 * tool_score + 20 * clean
        + 10 * speed + 10 * token_score
    )
    return {
        "score": round(score, 2),
        "dimensions": {
            "status": round(30 * status_score, 2),
            "speed": round(10 * speed, 2),
            "tokens": round(10 * token_score, 2),
            "tools": round(30 * tool_score, 2),
            "clean": round(20 * clean, 2),
        },
        "metrics": {
            "status": status,
            "wall_seconds": wall,
            "total_tokens": tokens,
            "tool_calls": calls,
            "tool_results": results,
            "errors": errors,
            "acceptance_rounds": int(kinds.get("acceptance") or 0),
            "root_artifacts": len(root_artifacts),
        },
        "record": {
            "path": record.get("_path"),
            "run_id": record.get("run_id"),
            "finished_at": record.get("finished_at"),
        },
    }


# ---------------------------------------------------------------- 汇总与报告

def build_report(results: list[dict]) -> str:
    lines = []
    ordered = sorted(results, key=lambda r: r["composite"], reverse=True)
    quality_ordered = sorted(results, key=lambda r: r["quality_score"], reverse=True)
    runtime_ordered = sorted(results, key=lambda r: r["runtime_score"], reverse=True)
    lines.append("# 审计底稿评分报告")
    lines.append("")
    lines.append("评分对象：质量分只读每家公司最终 `审计底稿_*.docx`；运行分只读对应运行记录的状态、耗时、token、工具调用与产物数量，不读中间产物内容。")
    lines.append("评分方式：不重跑任务、不修改交付物、不设门槛。")
    lines.append(
        f"综合分 100 = 质量分 {QUALITY_WEIGHT:.0%} + 运行分 {RUNTIME_WEIGHT:.0%}；"
        "质量分和运行分各自按 100 分计。"
    )
    lines.append(
        "本版为“交付质量优先”口径：运行分中完成状态与工具可靠性合计 60%，"
        "产物整洁 20%，耗时和 token 效率各 10%；完整但耗时较长的交付不会被运行分明显压低。"
    )
    lines.append("")
    lines.append("## 评分维度")
    lines.append("")
    lines.append("| 维度 | 分值 | 说明 |")
    lines.append("|---|---:|---|")
    lines.append("| 完整度与填充量 | 35 | 必填主题覆盖、关键章节实质覆盖、实质已处理率、正文填充量 |")
    lines.append("| 内容质量与准确性 | 35 | 关键财务数字、页码/来源可追溯、分析深度、待补充合规 |")
    lines.append("| 内容详细度 | 20 | 平均字段字数、长字段数量、数字密度、风险条目数、量化分析比例 |")
    lines.append("| 模板保真与格式 | 10 | 标题保留、模板静态段落保留、表格保留、页面设置、排版卫生 |")
    lines.append("")
    lines.append("### 评分项拆分")
    lines.append("")
    lines.append("| 维度 | 子项（分值） |")
    lines.append("|---|---|")
    lines.append(f"| 完整度与填充量 35 | 必填主题加权覆盖 14；关键章节实质覆盖 9（按 filled/partial/pending 加权）；实质已处理率 7；正文填充量 5（2000—{BODY_TARGET} 字满分） |")
    lines.append(f"| 内容质量与准确性 35 | 关键财务数字 14；页码/来源 8（引用覆盖 6，4—{CITATION_TARGET} 处线性满分 + 关键数字可追溯 2）；分析深度 7；待补充合规 6 |")
    lines.append("| 内容详细度 20 | 平均字段字数 6；长字段数 5；数字密度 4；风险条目 3；量化分析 2 |")
    lines.append("| 模板保真与格式 10 | 标题保留 3；静态段落 2；表格 2；页面设置 1；排版卫生 2 |")
    lines.append("")
    lines.append("### 运行分拆分")
    lines.append("")
    lines.append("| 维度 | 分值 | 说明 |")
    lines.append("|---|---:|---|")
    lines.append("| 完成状态 | 30 | done=1.0，needs_fix=0.6，paused=0.5，cancelled=0.3，error=0.1 |")
    lines.append("| 工具成功率 | 30 | tool_result/tool_call 完成率，并扣工具错误率 |")
    lines.append("| 产物整洁 | 20 | 根目录产物 ≤8 个满分，≥30 个 0 分 |")
    lines.append("| 耗时 | 10 | ≤900 秒满分，≥5400 秒 0 分，中间线性 |")
    lines.append("| token 效率 | 10 | ≤40 万 token 满分，≥600 万 0 分，中间线性 |")
    lines.append("")
    lines.append("## 综合分排名")
    lines.append("")
    lines.append("| 排名 | 框架 | 公司 | 综合分 | 质量分 | 运行分 | 耗时s | token | 工具调用 | 错误 |")
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for i, r in enumerate(ordered, 1):
        m = r["runtime_metrics"]
        lines.append(
            f"| {i} | {r['runtime']} | {r['company']} | **{r['composite']:.1f}** | "
            f"{r['quality_score']:.1f} | {r['runtime_score']:.1f} | "
            f"{_fmt_num(m.get('wall_seconds'))} | {_fmt_tokens(m.get('total_tokens'))} | "
            f"{m.get('tool_calls', 0)} | {m.get('errors', 0)} |"
        )
    lines.append("")
    lines.append("## 质量分排名")
    lines.append("")
    lines.append("| 排名 | 框架 | 公司 | 质量分 | 完整度 | 质量 | 详细度 | 格式 | 已填主题 | 待补充主题 | 正文字数 | 关键数字 | 页码引用 |")
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for i, r in enumerate(quality_ordered, 1):
        d = r["dimensions"]
        m = r["metrics"]
        lines.append(
            f"| {i} | {r['runtime']} | {r['company']} | **{r['quality_score']:.1f}** | {d['completeness']:.1f} | "
            f"{d['quality']:.1f} | {d['detail']:.1f} | {d['format']:.1f} | "
            f"{m['filled_topics']} | {m['pending_topics']} | {m['body_cjk']} | {m['facts_hit']}/{m['facts_total']} | {m['citations']} |"
        )
    lines.append("")
    lines.append("## 运行分排名")
    lines.append("")
    lines.append("| 排名 | 框架 | 公司 | 运行分 | 状态 | 耗时s | token | 工具成功率 | 根目录产物 | 记录匹配 |")
    lines.append("|---:|---|---|---:|---|---:|---:|---:|---:|---|")
    for i, r in enumerate(runtime_ordered, 1):
        m = r["runtime_metrics"]
        calls = int(m.get("tool_calls") or 0)
        results_n = int(m.get("tool_results") or 0)
        rate = (results_n / calls) if calls else 0.0
        lines.append(
            f"| {i} | {r['runtime']} | {r['company']} | **{r['runtime_score']:.1f}** | {m.get('status', '-')} | "
            f"{_fmt_num(m.get('wall_seconds'))} | {_fmt_tokens(m.get('total_tokens'))} | {rate:.0%} | "
            f"{m.get('root_artifacts', 0)} | {r['runtime_record']['match']} |"
        )
    lines.append("")
    lines.append("## 框架维度均分")
    lines.append("")
    lines.append("| 框架 | 综合均分 | 质量均分 | 运行均分 | 完整度 | 内容质量 | 详细度 | 格式 | 耗时均值 | token均值 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for rt in RUNTIMES:
        subset = [r for r in results if r["runtime"] == rt]
        if not subset:
            continue
        dims = {k: statistics.fmean(r["dimensions"][k] for r in subset) for k in ("completeness", "quality", "detail", "format")}
        lines.append(
            f"| {rt} | **{statistics.fmean(r['composite'] for r in subset):.1f}** | "
            f"{statistics.fmean(r['quality_score'] for r in subset):.1f} | "
            f"{statistics.fmean(r['runtime_score'] for r in subset):.1f} | {dims['completeness']:.1f} | "
            f"{dims['quality']:.1f} | {dims['detail']:.1f} | {dims['format']:.1f} | "
            f"{_fmt_num(statistics.fmean(r['runtime_metrics'].get('wall_seconds') or 0 for r in subset))} | "
            f"{_fmt_tokens(statistics.fmean(r['runtime_metrics'].get('total_tokens') or 0 for r in subset))} |"
        )
    lines.append("")
    lines.append("## 各公司对比")
    lines.append("")
    header = " | ".join(f"{rt} 综合（质量/运行）" for rt in RUNTIMES)
    lines.append(f"| 公司 | {header} | 最高 |")
    lines.append("|" + "---|" * (len(RUNTIMES) + 2))
    for co in COMPANIES:
        row = {r["runtime"]: r for r in results if r["company"] == co}
        vals = {
            rt: (row[rt]["composite"], row[rt]["quality_score"], row[rt]["runtime_score"])
            for rt in RUNTIMES if rt in row
        }
        best = max(vals, key=lambda rt: vals[rt][0]) if vals else "-"
        cells = [
            f"{vals[rt][0]:.1f}（{vals[rt][1]:.1f}/{vals[rt][2]:.1f}）" if rt in vals else "-"
            for rt in RUNTIMES
        ]
        lines.append(f"| {co} | {' | '.join(cells)} | {best} |")
    lines.append("")
    lines.append("## 评分项明细（0-1）")
    lines.append("")
    lines.append("| 框架 | 公司 | 关键数字 | 页码来源 | 分析深度 | 待补充合规 | 平均详细 | 长字段 | 数字密度 | 风险条目 | 量化分析 | 标题 | 静态段落 | 表格 | 卫生 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in quality_ordered:
        p = r["parts"]
        lines.append(
            f"| {r['runtime']} | {r['company']} | {p['fact_score']:.2f} | {p['citation_score']:.2f} | "
            f"{p['depth_score']:.2f} | {p['pending_policy']:.2f} | "
            f"{p['avg_detail']:.2f} | {p['long_topics']:.2f} | {p['numeric_richness']:.2f} | "
            f"{p['risk_detail']:.2f} | {p['quantified']:.2f} | {p['heading']:.2f} | "
            f"{p['static']:.2f} | {p['table']:.2f} | {p['hygiene']:.2f} |"
        )
    lines.append("")
    lines.append("## 关键发现")
    lines.append("")
    best = ordered[0]
    worst = ordered[-1]
    qbest = quality_ordered[0]
    rbest = runtime_ordered[0]
    lines.append(f"- 综合最高：**{best['runtime']} / {best['company']}**，综合 {best['composite']:.1f}（质量 {best['quality_score']:.1f} / 运行 {best['runtime_score']:.1f}）。")
    lines.append(f"- 综合最低：**{worst['runtime']} / {worst['company']}**，综合 {worst['composite']:.1f}（质量 {worst['quality_score']:.1f} / 运行 {worst['runtime_score']:.1f}）。")
    lines.append(f"- 质量最高：**{qbest['runtime']} / {qbest['company']}**，{qbest['quality_score']:.1f} 分；运行最高：**{rbest['runtime']} / {rbest['company']}**，{rbest['runtime_score']:.1f} 分。")
    fastest = min((r for r in results if r["runtime_metrics"].get("wall_seconds")), key=lambda r: r["runtime_metrics"]["wall_seconds"])
    cheapest = min((r for r in results if r["runtime_metrics"].get("total_tokens")), key=lambda r: r["runtime_metrics"]["total_tokens"])
    lines.append(f"- 最快：{fastest['runtime']}/{fastest['company']}（{_fmt_num(fastest['runtime_metrics']['wall_seconds'])} 秒）；token 最省：{cheapest['runtime']}/{cheapest['company']}（{_fmt_tokens(cheapest['runtime_metrics']['total_tokens'])}）。")
    low_detail = sorted(results, key=lambda r: r["metrics"]["body_cjk"])[:2]
    lines.append("- 正文偏少：" + "、".join(f"{r['runtime']}/{r['company']}（{r['metrics']['body_cjk']} 字）" for r in low_detail) + "。")
    low_facts = sorted(results, key=lambda r: r["metrics"]["facts_hit"])[:2]
    lines.append("- 关键财务数字缺失较多：" + "、".join(f"{r['runtime']}/{r['company']}（{r['metrics']['facts_hit']}/6）" for r in low_facts) + "。")
    low_cite = sorted(results, key=lambda r: r["metrics"]["citations"])[:2]
    lines.append("- 页码/来源引用偏少：" + "、".join(f"{r['runtime']}/{r['company']}（{r['metrics']['citations']} 处）" for r in low_cite) + "。")
    extra = [r for r in results if r["metrics"]["extra_headings"] >= 5]
    if extra:
        lines.append("- 标题结构异常：" + "、".join(f"{r['runtime']}/{r['company']}（多出 {r['metrics']['extra_headings']} 个标题）" for r in extra) + "。")
    vague = [r for r in results if r["metrics"].get("vague_refs")]
    if vague:
        lines.append("- 模糊引用：" + "、".join(f"{r['runtime']}/{r['company']}（{r['metrics']['vague_refs']} 处“已在上文填写/见上文”）" for r in vague) + "。")
    pending_high = sorted(results, key=lambda r: -r["metrics"]["pending"])[:2]
    lines.append("- 待补充最多：" + "、".join(f"{r['runtime']}/{r['company']}（{r['metrics']['pending']} 处，其中有原因 {r['metrics']['pending_reasoned']} 处）" for r in pending_high) + "。")
    fallback = [r for r in results if r["runtime_record"].get("match") not in ("exact", "name")]
    if fallback:
        lines.append("- 运行记录匹配：" + "、".join(
            f"{r['runtime']}/{r['company']}（{r['runtime_record'].get('match')}）" for r in fallback
        ) + "；这些条目按同名/最近有指标记录取运行分。")
    lines.append("")
    lines.append("## 评分口径说明")
    lines.append("")
    lines.append("- 质量分只评每家公司最终交付的 `审计底稿_*.docx`；填写说明、中间 JSON、事件日志内容均不参与质量分。")
    lines.append("- 运行分只读对应运行 summary 的元数据：状态、耗时、token、事件类型计数、产物数量；不读取中间产物内容。")
    lines.append("- 运行记录匹配：优先产物同名且大小一致，其次同名，最后取最近一次有指标的运行；报告会标注匹配方式。")
    lines.append("- 主题状态：filled=有实质内容；partial=有待补充但仍有内容；pending=仅标注待补充；brief=极简回答（如“无”）；missing=缺失。")
    lines.append("- 必填主题不含模板标注“计划9月份上线”的计划功能；计划功能填写了不额外扣分。")
    lines.append("- 关键财务数字取 2025 年报/2026 三季报的核心科目，按科目设置 ±0.1%~1% 容差（小金额四舍五入）；亏损类允许绝对值匹配。")
    lines.append("- 金额单位兼容简体/繁体与港元写法（亿/億、万/萬、百万/百萬、千港元），并支持全角逗号与千分位。")
    lines.append(f"- 页码引用统计“第N页 / pN / 頁N”等形式；页码/来源 8 分 = 引用覆盖 6 分（4—{CITATION_TARGET} 处线性满分）+ 关键财务数字附近有页码/来源 2 分。")
    lines.append("- 模板静态提示文字不算正文；质量分不设门槛或封顶，分数完全由 docx 自身内容决定。")
    lines.append("- 本报告只做离线评分，不重测任务、不修改交付物。")
    return "\n".join(lines)


def _fmt_num(value: float | int | None) -> str:
    if value is None:
        return "-"
    return f"{float(value):.0f}"


def _fmt_tokens(value: float | int | None) -> str:
    if value is None:
        return "-"
    number = float(value)
    if number >= 1_000_000:
        return f"{number / 1_000_000:.2f}M"
    return f"{number / 1_000:.0f}k"


def main() -> int:
    tpl = load_template()
    records = load_run_records()
    results = []
    for rt in RUNTIMES:
        for co in COMPANIES:
            company_dir = FINAL / rt / co
            docs = sorted(company_dir.glob("审计底稿_*.docx"))
            if not docs:
                print(f"缺少交付物：{rt}/{co}")
                continue
            result = score_doc(rt, co, docs[0], tpl)
            record, match = select_run_record(records, rt, co, docs[0])
            runtime = score_runtime(record)
            quality = float(result["total"])
            result["quality_score"] = round(quality, 2)
            result["runtime_score"] = runtime["score"]
            result["runtime_dimensions"] = runtime["dimensions"]
            result["runtime_metrics"] = runtime["metrics"]
            result["runtime_record"] = {**(runtime["record"] or {}), "match": match}
            result["composite"] = round(
                QUALITY_WEIGHT * quality + RUNTIME_WEIGHT * runtime["score"], 2,
            )
            results.append(result)

    # 聚合
    aggregates = {}
    for rt in RUNTIMES:
        subset = [r for r in results if r["runtime"] == rt]
        if not subset:
            continue
        aggregates[rt] = {
            "n": len(subset),
            "quality": round(statistics.fmean(r["quality_score"] for r in subset), 2),
            "runtime": round(statistics.fmean(r["runtime_score"] for r in subset), 2),
            "composite": round(statistics.fmean(r["composite"] for r in subset), 2),
            "dimensions": {k: round(statistics.fmean(r["dimensions"][k] for r in subset), 2)
                           for k in ("completeness", "quality", "detail", "format")},
            "runtime_dimensions": {
                k: round(statistics.fmean(r["runtime_dimensions"][k] for r in subset), 2)
                for k in ("status", "speed", "tokens", "tools", "clean")
            },
            "body_cjk": round(statistics.fmean(r["metrics"]["body_cjk"] for r in subset), 0),
            "facts_hit": round(statistics.fmean(r["metrics"]["facts_hit"] for r in subset), 2),
            "citations": round(statistics.fmean(r["metrics"]["citations"] for r in subset), 1),
            "pending": round(statistics.fmean(r["metrics"]["pending"] for r in subset), 1),
            "wall_seconds": round(statistics.fmean(
                r["runtime_metrics"].get("wall_seconds") or 0 for r in subset), 1),
            "total_tokens": round(statistics.fmean(
                r["runtime_metrics"].get("total_tokens") or 0 for r in subset), 0),
        }
    ranking = sorted(aggregates, key=lambda rt: aggregates[rt]["composite"], reverse=True)
    quality_ranking = sorted(aggregates, key=lambda rt: aggregates[rt]["quality"], reverse=True)
    runtime_ranking = sorted(aggregates, key=lambda rt: aggregates[rt]["runtime"], reverse=True)
    per_company = {}
    for co in COMPANIES:
        subset = [r for r in results if r["company"] == co]
        scores = {
            r["runtime"]: {
                "quality": r["quality_score"],
                "runtime": r["runtime_score"],
                "composite": r["composite"],
            }
            for r in subset
        }
        per_company[co] = {
            "scores": scores,
            "best": max(((rt, item["composite"]) for rt, item in scores.items()), key=lambda x: x[1])[0]
            if scores else "-",
        }

    payload = {
        "version": "audit-quality-runtime-v4",
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "scoring": {
            "total": 100,
            "weights": {"quality": QUALITY_WEIGHT, "runtime": RUNTIME_WEIGHT},
            "scope": "质量分只评最终 docx；运行分只读对应运行记录元数据（状态/耗时/token/工具调用/产物数量），不读中间产物内容",
            "run_record_matching": "产物同名且大小一致 > 同名 > 最近一次有指标记录",
            "quality_dimensions": {
                "completeness": {"max": 35, "content": f"必填主题覆盖 14 + 关键章节实质覆盖 9 + 实质已处理率 7 + 正文量 5（2000—{BODY_TARGET} 字线性满分）"},
                "quality": {"max": 35, "content": f"关键财务数字 14 + 页码来源 8（引用覆盖 6，4—{CITATION_TARGET} 处线性满分 + 关键数字可追溯 2）+ 分析深度 7 + 待补充合规 6"},
                "detail": {"max": 20, "content": "平均字段字数 6 + 长字段 5 + 数字密度 4 + 风险条目 3 + 量化分析 2"},
                "format": {"max": 10, "content": "标题 3 + 静态段落 2 + 表格 2 + 页面设置 1 + 排版卫生 2"},
            },
            "runtime_dimensions": {
                "status": {"max": 30, "content": "done=1.0, needs_fix=0.6, paused=0.5, cancelled=0.3, error=0.1"},
                "tools": {"max": 30, "content": "tool_result/tool_call 完成率，并扣工具错误率"},
                "clean": {"max": 20, "content": "根目录产物 ≤8 个满分，≥30 个 0 分"},
                "speed": {"max": 10, "content": "≤900 秒满分，≥5400 秒 0 分，中间线性"},
                "tokens": {"max": 10, "content": "≤40 万 token 满分，≥600 万 0 分，中间线性"},
            },
            "topic_status": "filled=1.0, partial=0.7, pending=0.45, brief=0.4, missing=0",
        },
        "runs": results,
        "aggregates": aggregates,
        "ranking": ranking,
        "quality_ranking": quality_ranking,
        "runtime_ranking": runtime_ranking,
        "per_company": per_company,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_MD.write_text(build_report(results), encoding="utf-8")

    print("== 综合分排名 ==")
    for r in sorted(results, key=lambda x: x["composite"], reverse=True):
        print(f"  {r['runtime']:10s} {r['company']:6s} 综合={r['composite']:6.2f}  "
              f"质量={r['quality_score']:6.2f} 运行={r['runtime_score']:6.2f}  "
              f"耗时={r['runtime_metrics'].get('wall_seconds')} token={r['runtime_metrics'].get('total_tokens')}")
    print("== 框架均分 ==")
    for rt in ranking:
        print(f"  {rt}: {aggregates[rt]}")
    print("saved", OUT_JSON)
    print("saved", OUT_MD)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
