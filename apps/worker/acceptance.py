"""运行结束后的产物验收：按工作区里的输入/输出类型做只读检查。

验收结果只描述“交付是否满足规格”，不修改任何产物。运行器可以据此决定
是否给 Agent 下发修复指令再跑一轮；同一工作区在文件未变化时复用上一次结果。
"""

from __future__ import annotations

import hashlib
import re
import sys
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from agentplatform import quality

_CACHE: dict[str, tuple[str, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 16


def _office_tools():
    try:
        import office_tools as OT  # type: ignore
    except ImportError:  # 单测/独立调用时补上 arena 路径
        arena = Path(__file__).resolve().parents[2] / "agent-arena"
        if str(arena) not in sys.path:
            sys.path.insert(0, str(arena))
        import office_tools as OT  # type: ignore
    return OT


def _workspace_digest(ws: Path) -> str:
    """工作区指纹：文件路径 + mtime + 大小；.agent 不进指纹，避免技能/临时文件干扰缓存。"""
    entries: list[str] = []
    for path in ws.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ws)
        if rel.parts and rel.parts[0] in (".agent", ".git"):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append(f"{rel.as_posix()}:{stat.st_mtime_ns}:{stat.st_size}")
    return hashlib.sha1("\n".join(sorted(entries)).encode("utf-8")).hexdigest()


def _find(root: Path, *patterns: str, exclude: tuple[str, ...] = ()) -> Path | None:
    for path in sorted(root.glob("*.docx")):
        name = path.name
        if any(bad in name for bad in exclude):
            continue
        if any(re.search(pattern, name, re.IGNORECASE) for pattern in patterns):
            return path
    return None


def _find_inbox(ws: Path, *patterns: str) -> Path | None:
    inbox = ws / "inbox"
    if not inbox.is_dir():
        return None
    for path in sorted(inbox.glob("*.docx")):
        if any(re.search(pattern, path.name, re.IGNORECASE) for pattern in patterns):
            return path
    return None


_HINTS: dict[str, tuple[tuple[str, str], ...]] = {
    "cleaning": (
        ("原始 sheet", "恢复原 sheet，清洗结果只写入新增「清洗后明细」"),
        ("缺少必要列", "补齐订单号、客户名称、区域、销售额等必要列"),
        ("空值", "补全关键列空值；无依据写“待补充”"),
        ("重复订单", "按规则去重，并在「清洗规则说明」记录处理条数"),
        ("日期", "统一日期格式，并在规则说明中写明统一规则"),
        ("没有数据行", "保留清洗后的完整明细，不要只留表头"),
        ("缺少清洗后明细", "新增「清洗后明细」sheet 并放入完整数据"),
        ("图表", "补足任务要求的图表页/图表对象"),
        ("结论", "补约 250—350 字中文结论，覆盖数据质量、发现与建议"),
    ),
    "pptx": (
        ("页数", "补足任务要求的页数（季度汇报为 12 页）"),
        ("图表页", "增加图表页，数据来自清洗后的销售明细"),
        ("缺少备注", "为每一页补演讲备注，不超过 50 个汉字"),
        ("备注超过", "把备注压缩到 50 个汉字以内"),
        ("空白占位符", "删除空白占位符或填入正式内容"),
        ("新增字体", "只使用模板已有字体"),
        ("页面尺寸", "保持模板页面尺寸不变"),
        ("母版/版式", "保持模板母版与版式结构不变"),
    ),
    "tender": (
        ("内容表保留率", "保留模板原有表格，不要重建文档"),
        ("标题覆盖率", "保留模板章节标题与编号"),
        ("标签后空白", "补全标签后的内容；无依据写“待补充”"),
        ("表格空单元格", "按模板要求补全表格，保持行列与合并单元格不变"),
        ("方括号占位符", "把占位符替换为内容或“待补充”"),
        ("填充说明", "生成 招标书_填充说明.md"),
        ("待补充", "保留必要的“待补充”标注，不要编造"),
    ),
    "kyc": (
        ("内容表保留率", "保留模板原有表格，不要重建文档"),
        ("标题覆盖率", "保留模板中英文标题与章节"),
        ("标签后空白", "补全标签后的内容；无依据写“待补充”"),
        ("表格空单元格", "按三态填写：有来源/无来源待补充/模板空白"),
        ("方括号占位符", "把占位符替换为内容或“待补充”"),
        ("填充说明", "生成 KYC_填充说明.md"),
        ("待补充", "保留必要的“待补充”标注，不要编造"),
    ),
    "audit_sheet": (
        ("内容表保留率", "保留模板原有表格，不要重建文档"),
        ("标题覆盖率", "保留模板章节标题与编号"),
        ("模板静态段落保留率", "保留模板说明文字、标签和段落，不要删除或合并"),
        ("额外标题", "正文不要套用 Heading 样式，不要追加重复标题或大纲"),
        ("标签后空白", "补全标签后的内容；无依据写“待补充”"),
        ("方括号占位符", "把【...】占位符全部替换为内容或“待补充”"),
        ("页码/来源引用", "补充年报/季报页码或来源；主要章节至少 1 处，全文至少 6 处"),
        ("无原因“待补充”", "每条“待补充”写明原因（天罡未返回/年报未披露/计划上线/无法获取）"),
        ("正文汉字数", "补充与模板字段对应的实质分析，不要只写标签或空话"),
        ("已在上文填写", "不要用“已在上文填写/见上文/同上”代替内容，写实际分析"),
        ("填写说明", "生成 <公司>_填写说明.md，文件名必须含“说明”，并列出来源和待补充原因"),
        ("需用年报/季报/联网结果补齐", "逐条用年报/季报/联网结果补齐；确实查不到的写明已查来源，数量压到上限以内"),
        ("待补充", "只保留确实查不到来源的少量“待补充”并写明已查来源；有数据的必须填写，不要编造"),
    ),
    "annual_report": (
        ("趋势表", "补三年营收/利润/毛利率趋势表，使用 Word 真表格"),
        ("页码引用", "每个关键数字标注 PDF 打印页码，至少 6 处"),
        ("结论", "补结论段落，并标注关键数字页码"),
        ("风险", "补 2 个可定位的风险点，并标注页码"),
    ),
}


def _hint(check_id: str, message: str) -> str:
    for key, hint in _HINTS.get(check_id, ()):
        if key in message:
            return hint
    if "找不到" in message or "无法核对" in message:
        return "向用户说明缺少的素材/模板，不要猜测或重建"
    if "缺少" in message:
        return "生成缺失的交付物后重新验收"
    return "按失败项修复后重新验收；已通过的检查不要重做"


def _error_result(exc: Exception) -> dict[str, Any]:
    return {
        "ok": False,
        "error": f"{type(exc).__name__}: {exc}",
        "failures": [f"检查失败：{type(exc).__name__}: {str(exc)[:300]}"],
    }


def _error_category(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}".lower()
    if any(word in text for word in ("no module named", "permission", "access denied", "找不到模板")):
        return "needs_input"
    return "auto_fixable"


def _annual_check(ws: Path, check: dict[str, Any]) -> None:
    from docx import Document

    failures: list[str] = []
    for path in sorted(ws.glob("年报摘要_*.docx")):
        try:
            doc = Document(str(path))
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{path.name} 无法解析：{exc}")
            continue
        text = "\n".join(p.text for p in doc.paragraphs)
        table_text = "\n".join(cell.text for table in doc.tables for row in table.rows for cell in row.cells)
        all_text = text + "\n" + table_text
        citations = len(re.findall(r"第\s*\d+\s*页", all_text))
        if len(doc.tables) < 1:
            failures.append(f"{path.name} 缺少趋势表")
        if citations < 6:
            failures.append(f"{path.name} 页码引用仅 {citations} 处")
        if not any(word in all_text for word in ("结论", "风险")):
            failures.append(f"{path.name} 缺少结论/风险段落")
    check["ok"] = not failures
    check["failures"] = failures
    check["detail"] = f"{len(list(ws.glob('年报摘要_*.docx')))} 份摘要"


def _check_workspace(ws: Path, meta: dict[str, Any] | None, *, profile: str = "audit_sheet",
                     stage_index: int = 0, use_target: bool = False) -> dict[str, Any]:
    del meta  # 目前按工作区内容判断；保留参数供后续按场景收窄
    OT = _office_tools()
    stages = quality.profile(profile).get("stages") or [{}]
    stage = stages[-1] if use_target else quality.stage(profile, stage_index)
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    items: list[dict[str, Any]] = []

    def add(check_id: str, name: str, result: dict[str, Any], *, category: str = "auto_fixable") -> None:
        item = {
            "id": check_id,
            "name": name,
            "ok": bool(result.get("ok")),
            "detail": result,
            "failures": list(result.get("failures") or []),
        }
        checks.append(item)
        if item["ok"]:
            return
        for raw in item["failures"] or ["未通过"]:
            message = str(raw)
            failures.append(f"{name}：{message}")
            items.append({
                "check_id": check_id,
                "check": name,
                "message": message,
                "category": category,
                "hint": _hint(check_id, message),
            })

    def run(check_id: str, name: str, fn, **kwargs: Any) -> None:  # noqa: ANN001
        try:
            add(check_id, name, fn(**kwargs))
        except Exception as exc:  # noqa: BLE001 - 单个检查失败不应打断整轮验收
            add(check_id, name, _error_result(exc), category=_error_category(exc))

    original_xlsx = ws / "inbox" / "销售明细.xlsx"
    cleaned_xlsx = ws / "销售明细_清洗结果.xlsx"
    if original_xlsx.is_file():
        if cleaned_xlsx.is_file():
            run("cleaning", "销售明细清洗", OT.verify_cleaning,
                before=str(original_xlsx), after=str(cleaned_xlsx))
        else:
            add("cleaning", "销售明细清洗", {"ok": False, "failures": ["缺少 销售明细_清洗结果.xlsx"]})
    elif cleaned_xlsx.is_file():
        add("cleaning", "销售明细清洗",
            {"ok": False, "failures": ["找不到 inbox/销售明细.xlsx，无法核对清洗前后的数据"]},
            category="needs_input")

    pptx_template = ws / "inbox" / "汇报模板.pptx"
    pptx_output = ws / "季度经营汇报.pptx"
    if pptx_template.is_file():
        if pptx_output.is_file():
            run("pptx", "季度经营汇报 PPT", OT.verify_pptx,
                template=str(pptx_template), output=str(pptx_output),
                min_slides=12, min_chart_pages=2, max_notes_cjk=50)
        else:
            add("pptx", "季度经营汇报 PPT", {"ok": False, "failures": ["缺少 季度经营汇报.pptx"]})
    elif pptx_output.is_file():
        # 模板缺失时仍然检查产物自身的页数、图表页、备注与占位符
        run("pptx", "季度经营汇报 PPT", OT.verify_pptx,
            template="", output=str(pptx_output),
            min_slides=12, min_chart_pages=2, max_notes_cjk=50)

    tender_template = _find_inbox(ws, r"Template\s*A", r"Tender", r"招标")
    tender_output = _find(ws, r"招标书", exclude=("Template", "instruction"))
    if tender_output is not None:
        if tender_template is not None:
            run("tender", "招标书填充", OT.verify_docx,
                template=str(tender_template), output=str(tender_output), min_content_ratio=0.7,
                max_blanks=30, max_placeholders=0,
                require_notes=True, notes_keyword="招标", require_pending=True)
        else:
            add("tender", "招标书填充",
                {"ok": False, "failures": ["inbox 中找不到招标书模板，无法核对结构"]},
                category="needs_input")
    elif tender_template is not None:
        add("tender", "招标书填充", {"ok": False, "failures": ["缺少 招标书_填充版.docx"]})

    kyc_template = _find_inbox(ws, r"亚腾", r"空白模版", r"KYC")
    kyc_output = _find(ws, r"KYC", exclude=("模版", "模板"))
    if kyc_output is not None:
        if kyc_template is not None:
            run("kyc", "KYC 背景调查", OT.verify_docx,
                template=str(kyc_template), output=str(kyc_output), max_blanks=10, max_blank_cells=4,
                max_placeholders=0, require_notes=True, notes_keyword="KYC",
                require_pending=True)
        else:
            add("kyc", "KYC 背景调查",
                {"ok": False, "failures": ["inbox 中找不到 KYC 空白模版，无法核对结构"]},
                category="needs_input")
    elif kyc_template is not None:
        add("kyc", "KYC 背景调查", {"ok": False, "failures": ["缺少 KYC背景调查报告_*.docx"]})

    audit_template = _find_inbox(ws, r"Template\.v3", r"Template")
    # 优先工作区根目录的最终产物；inbox 里的同名文件可能只是上传的待修版；
    # 多份审计底稿（多公司/多分册）需要逐份验收，不能只看第一份。
    root_outputs = sorted(ws.glob("审计底稿_*.docx"))
    if not root_outputs:
        fallback = next((path for path in sorted(ws.rglob("审计底稿_*.docx")) if "inbox" not in path.parts), None)
        root_outputs = [fallback] if fallback else []
    audit_task = audit_template is not None or bool(root_outputs)
    if audit_task:
        if not root_outputs:
            add("audit_sheet", "审计底稿填充", {"ok": False, "failures": ["缺少 审计底稿_*.docx"]})
        elif audit_template is None:
            add("audit_sheet", "审计底稿填充", {"ok": False, "failures": ["inbox 中找不到审计模板"]},
                category="needs_input")
        else:
            # 模板本身有大量“xxx：”式小标题，标签空白不作为审计底稿的否决项；
            # 审计专项：保留模板静态段落/标题，限制额外标题、页码引用、待补充原因和正文量。
            # 阈值来自 config/quality_profiles.json，按阶段逐步提高，不写死在验收代码里。
            for audit_output in root_outputs:
                label = "审计底稿填充" if len(root_outputs) == 1 else f"审计底稿填充（{audit_output.name}）"
                run("audit_sheet", label, OT.verify_docx,
                    template=str(audit_template), output=str(audit_output), min_content_ratio=0.7,
                    min_heading_coverage=0.85, max_blanks=200, max_placeholders=0,
                    require_notes=True, notes_root=str(ws),
                    min_static_ratio=float(stage.get("min_static_ratio", 0.0)),
                    max_extra_headings=int(stage.get("max_extra_headings", -1)),
                    min_citations=int(stage.get("min_citations", -1)),
                    max_bare_pending_ratio=float(stage.get("max_bare_pending_ratio", -1.0)),
                    min_body_cjk=int(stage.get("min_body_cjk", -1)),
                    min_notes_cjk=int(stage.get("min_notes_cjk", -1)),
                    notes_required=("来源", "待补充"),
                    min_notes_citations=int(stage.get("min_notes_citations", -1)),
                    max_vague_refs=int(stage.get("max_vague_refs", -1)),
                    max_pending=int(stage.get("max_pending", -1)))

    annual_outputs = list(ws.glob("年报摘要_*.docx"))
    annual_inputs = [path for path in (ws / "inbox").glob("*.pdf")
                     if re.search(r"年报|季报", path.name)] if (ws / "inbox").is_dir() else []
    if annual_outputs and not audit_task:
        check: dict[str, Any] = {"ok": False, "failures": []}
        try:
            _annual_check(ws, check)
            add("annual_report", "年报摘要", check)
        except Exception as exc:  # noqa: BLE001
            add("annual_report", "年报摘要", _error_result(exc), category=_error_category(exc))
    elif annual_inputs and not audit_task:
        add("annual_report", "年报摘要", {"ok": False, "failures": ["缺少 年报摘要_*.docx"]})

    receipt_files = [path for path in ws.rglob("*.receipt.json")
                     if not any(part.startswith(".") for part in path.relative_to(ws).parts)]
    if receipt_files:
        def _receipt_check() -> dict[str, Any]:
            result = OT.verify_receipts(str(ws))
            messages = [f"{entry.get('file') or entry.get('receipt')}：{entry.get('reason')}"
                        for entry in result.get("failures") or []]
            return {"ok": bool(result.get("ok")), "failures": messages,
                    "checked": result.get("checked"), "receipts": result.get("receipts")}
        run("apply_receipts", "产物变更回执", _receipt_check)

    deliverable_docs = [path for path in sorted(ws.glob("*.docx")) if not path.name.startswith("~$")]
    if deliverable_docs:
        def _revision_check() -> dict[str, Any]:
            problems: list[str] = []
            checked = 0
            for path in deliverable_docs:
                try:
                    info = OT.inspect_revisions(str(path))
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"{path.name} 修订信息无法读取：{exc}")
                    continue
                checked += 1
                if info.get("has_tracked_changes"):
                    problems.append(
                        f"{path.name} 仍有未处理的修订痕迹（插入 {info.get('tracked_insertions', 0)} / "
                        f"删除 {info.get('tracked_deletions', 0)}），请定稿前接受或拒绝修订")
            return {"ok": not problems, "failures": problems, "checked": checked}
        run("tracked_changes", "修订痕迹清理", _revision_check)

    fingerprint: set[str] = set()
    for item in items:
        normalized = re.sub(r"\s+", " ", str(item["message"])).strip()
        fingerprint.add(f"{item['check_id']}::{normalized}")

    return {
        "ok": not failures,
        "checks": checks,
        "failures": failures,
        "items": items,
        "passed": [item["name"] for item in checks if item["ok"]],
        "fingerprint": sorted(fingerprint),
        "actionable": any(item["category"] == "auto_fixable" for item in items),
        "skipped": not checks,
    }


def check_workspace(ws: Path, meta: dict[str, Any] | None = None, *, profile: str = "audit_sheet",
                    stage_index: int = 0, use_target: bool = False) -> dict[str, Any]:
    """检查工作区里的办公交付件，返回 ``{ok, checks, failures, items, ...}``。

    阈值来自 config/quality_profiles.json。结果按“工作区指纹 + 质量阶段”缓存：
    Agent 中途自检、critic、平台验收门复核同一份产物时只解析一次。
    """
    ws = Path(ws)
    digest = _workspace_digest(ws)
    stage_key = f"{profile}:{'target' if use_target else stage_index}"
    key = f"{ws.resolve()}::{stage_key}"
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached[0] == digest:
            return deepcopy(cached[1])
    report = _check_workspace(ws, meta, profile=profile, stage_index=stage_index, use_target=use_target)
    report["digest"] = digest
    report["quality_profile"] = profile
    report["quality_stage"] = "target" if use_target else stage_key.split(":")[-1]
    with _CACHE_LOCK:
        _CACHE[key] = (digest, deepcopy(report))
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
    return report


_PROGRESS_FIELDS = (
    ("min_body_cjk", "body_cjk", "正文", "字", "目标"),
    ("min_citations", "citations", "页码/来源", "处", "目标"),
    ("max_extra_headings", "extra_headings", "额外标题", "", "上限"),
    ("min_static_ratio", "static_ratio", "静态段落", "", "目标"),
    ("min_notes_cjk", "notes_cjk", "备注", "字", "目标"),
)


def _progress_parts(metrics: dict[str, Any], target: dict[str, Any]) -> list[str]:
    """按档案实际配置的目标生成快照，档案里没有的指标不展示。"""
    parts = [
        f"{label} {metrics[metric]}{unit}/{bound} {target[key]}{unit}"
        for key, metric, label, unit, bound in _PROGRESS_FIELDS
        if key in target and metric in metrics
    ]
    if "placeholders" in metrics:
        parts.append(f"占位符 {metrics['placeholders']}")
    return parts


def progress_check(ws: Path | str, meta: dict[str, Any] | None = None, *,
                   profile: str = "audit_sheet") -> dict[str, Any]:
    """关键节点的一次轻量质量检查：返回目标差距和可直接回灌给 Agent 的提示。"""
    report = check_workspace(Path(ws), meta, profile=profile, use_target=True)
    metrics = quality_metrics(report)
    parts = _progress_parts(metrics, quality.target(profile))
    failures = list(report.get("failures") or [])
    snapshot = ("【质量快照】" + "；".join(parts) + "。") if parts else ""
    if report.get("ok"):
        # 通过之后给出质量快照；同时明确“达标就交付”，避免为了润色反复改稿。
        feedback = (
            (snapshot + "\n" if snapshot else "")
            + "验收已通过；如果关键数字页码、填写说明和主要章节分析已齐全，停止修改并交付；"
              "只有明显缺口才继续补，不要为了润色反复改稿。"
        )
    else:
        feedback = (
            (snapshot + "\n" if snapshot else "")
            + "只修下列问题，已通过项不要重做：\n"
            + "\n".join(f"- {item}" for item in failures[:5])
            + "\n修完后再调用 finish；页码/来源写在对应分析句或关键数字附近，不要只在文末列来源。"
        )
    return {
        "ok": bool(report.get("ok")),
        "metrics": metrics,
        "failures": failures[:5],
        "feedback": feedback,
        "digest": report.get("digest"),
    }


def quality_metrics(report: dict[str, Any]) -> dict[str, Any]:
    """从验收报告提取可审计的质量快照，供 quality_check 事件使用。"""
    result: dict[str, Any] = {"ok": bool(report.get("ok")), "failures": len(report.get("failures") or [])}
    for item in report.get("checks") or []:
        detail = item.get("detail")
        if not isinstance(detail, dict):
            continue
        for key in ("body_cjk", "citations", "static_ratio", "extra_headings",
                    "notes_citations", "checkbox_questions", "checkmarks"):
            if key in detail:
                result[key] = detail[key]
        if isinstance(detail.get("placeholders"), list):
            result["placeholders"] = len(detail["placeholders"])
    return result


def format_feedback(report: dict[str, Any], *, max_items: int = 12, compact: bool = False) -> str:
    """把验收失败报告变成下一轮给 Agent 的修复指令。

    ``compact=True`` 只保留失败项和一句收尾要求，用于 critic/进度检查这类高频回灌，
    避免把“已通过列表”和完整验收说明反复塞进上下文。
    """
    round_no = report.get("round")
    header = "上一轮交付未通过自动验收。"
    if isinstance(round_no, int) and round_no > 0:
        header = f"上一轮交付未通过自动验收（第 {round_no} 轮）。"
    items = report.get("items") or []
    if not items:
        lines = [header]
        lines.append("只修下列问题，已通过项不要重做：" if compact else "请只修复下列问题，不要重做已通过的部分；")
        for failure in (report.get("failures") or [])[:max_items]:
            lines.append(f"- {failure}")
        lines.append(
            "修完只做一次最终验收；缺失内容写“待补充”，不要编造。"
            if compact else
            "修复后重新运行对应的 office_verify_* 工具，并调用统一验收 office_acceptance_check"
            "（mcp__office__acceptance_check）复核，全部通过后再结束。"
        )
        return "\n".join(lines)

    passed = [str(name) for name in report.get("passed") or []]
    fixable = [item for item in items if item.get("category") == "auto_fixable"]
    blocked = [item for item in items if item.get("category") != "auto_fixable"]

    if compact:
        lines = [header, "只修下列问题，已通过项不要重做："]
        for item in (fixable + blocked)[:max_items]:
            hint = str(item.get("hint") or "").strip()
            suffix = f"（{hint}）" if hint else ""
            lines.append(f"- {item.get('check')}：{item.get('message')}{suffix}")
        lines.append("修完重新运行对应 office_verify_* 工具，只做一次最终验收。")
        return "\n".join(lines)

    lines = [header, "请只修复下列问题，不要重做已通过的部分；", ""]
    if passed:
        lines.append("已通过（不要重做）：")
        lines.extend(f"- {name}" for name in passed[:max_items])
        lines.append("")
    if fixable:
        lines.append("需要修复：")
        for item in fixable[:max_items]:
            hint = str(item.get("hint") or "").strip()
            suffix = f"（{hint}）" if hint else ""
            lines.append(f"- {item.get('check')}：{item.get('message')}{suffix}")
        lines.append("")
    if blocked:
        lines.append("无法自动修复（不要猜测，直接向用户说明）：")
        for item in blocked[:max_items]:
            hint = str(item.get("hint") or "").strip()
            suffix = f"（{hint}）" if hint else ""
            lines.append(f"- {item.get('check')}：{item.get('message')}{suffix}")
        lines.append("")
    lines.append(
        "修复后重新运行对应的 office_verify_* 工具，并调用统一验收 office_acceptance_check"
        "（mcp__office__acceptance_check）复核，全部通过后再结束。"
    )
    return "\n".join(lines)


def is_fake_done(status: str, entries: list[Any] | None, output_dir: str | None) -> bool:
    """运行声称完成、指定了产物目录，却没有任何新增/修改产物。"""
    return status == "done" and bool(str(output_dir or "").strip()) and not (entries or [])
